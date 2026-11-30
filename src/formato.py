"""Traductor y lector de llamadas para Qwen3.5 (formato de su chat_template.jinja).

La conversacion se guarda como una lista de mensajes con esta forma:

    {"role": "system",    "content": "instrucciones"}
    {"role": "user",      "content": "peticion del usuario"}
    {"role": "assistant", "content": "texto", "tool_calls": [{"name": "leer_nota", "arguments": {"titulo": "x"}}]}
    {"role": "tool",      "content": "resultado de la herramienta"}

construir_prompt() la convierte en el texto exacto que la plantilla generaria con
add_generation_prompt=True y enable_thinking=False. No se usa jinja ni el endpoint de chat:
cada regla de la plantilla esta reescrita a mano en Python.
"""

import json
import re

# Fin de turno del modelo. Se para en </tool_call> para ejecutar la llamada en cuanto la termina
# (llama.cpp no incluye la palabra de parada en el texto devuelto).
STOP = ["</tool_call>", "<|im_end|>", "<|im_start|>"]

INSTRUCCIONES_LLAMADA = (
    "\n\nIf you choose to call a function ONLY reply in the following format with NO suffix:\n\n"
    "<tool_call>\n<function=example_function_name>\n<parameter=example_parameter_1>\nvalue_1\n</parameter>\n"
    "<parameter=example_parameter_2>\nThis is the value for the second parameter\nthat can span\nmultiple lines\n"
    "</parameter>\n</function>\n</tool_call>\n\n<IMPORTANT>\nReminder:\n"
    "- Function calls MUST follow the specified format: an inner <function=...></function> block must be nested "
    "within <tool_call></tool_call> XML tags\n"
    "- Required parameters MUST be specified\n"
    "- You may provide optional reasoning for your function call in natural language BEFORE the function call, "
    "but NOT after\n"
    "- If there is no function call available, answer the question like normal with your current knowledge and do "
    "not tell the user about function calls\n</IMPORTANT>"
)


def _tojson(obj):
    # El filtro tojson de la plantilla equivale a json.dumps sin escapar acentos y con ", " / ": "
    return json.dumps(obj, ensure_ascii=False)


def _valor(v):
    # Plantilla: los dict/list van en JSON, el resto con |string
    if isinstance(v, (dict, list)):
        return _tojson(v)
    if isinstance(v, bool):
        return "True" if v else "False"   # |string de jinja sobre un booleano de Python
    return str(v)


def _render_llamada(llamada):
    texto = f"<tool_call>\n<function={llamada['name']}>\n"
    for clave, valor in llamada.get("arguments", {}).items():
        texto += f"<parameter={clave}>\n{_valor(valor)}\n</parameter>\n"
    return texto + "</function>\n</tool_call>"


def _separar_think(content):
    # Si el contenido trae un bloque <think>...</think>, la plantilla lo separa del resto
    if "</think>" in content:
        razonamiento = content.split("</think>")[0].rstrip("\n").split("<think>")[-1].lstrip("\n")
        return razonamiento.strip(), content.split("</think>")[-1].lstrip("\n")
    return "", content


def construir_prompt(mensajes, herramientas, generar=True):
    """Convierte la conversacion en el texto que espera Qwen3.5.

    herramientas: lista con el formato de notas.HERRAMIENTAS ({"name", "description", "parameters"}).
    generar: si es True, abre el turno del asistente con el bloque <think> vacio (sin razonar).
    """
    if not mensajes:
        raise ValueError("No hay mensajes")

    partes = []
    sistema = mensajes[0]["content"].strip() if mensajes[0]["role"] == "system" else ""

    # 1. Turno de sistema: herramientas + instrucciones de la plantilla + instrucciones propias
    if herramientas:
        partes.append("<|im_start|>system\n# Tools\n\nYou have access to the following functions:\n\n<tools>")
        for h in herramientas:
            partes.append("\n" + _tojson({"type": "function", "function": h}))
        partes.append("\n</tools>")
        partes.append(INSTRUCCIONES_LLAMADA)
        if sistema:
            partes.append("\n\n" + sistema)
        partes.append("<|im_end|>\n")
    elif mensajes[0]["role"] == "system":
        partes.append(f"<|im_start|>system\n{sistema}<|im_end|>\n")

    # 2. Indice de la ultima peticion real del usuario: los turnos del asistente posteriores llevan
    #    bloque <think> (aunque este vacio); los de peticiones anteriores se renderizan sin el.
    ultima_peticion = None
    for i in range(len(mensajes) - 1, -1, -1):
        m = mensajes[i]
        if m["role"] == "user":
            c = m["content"].strip()
            if not (c.startswith("<tool_response>") and c.endswith("</tool_response>")):
                ultima_peticion = i
                break
    if ultima_peticion is None:
        raise ValueError("No hay ninguna peticion del usuario")

    # 3. Resto de mensajes
    for i, m in enumerate(mensajes):
        rol = m["role"]
        content = (m.get("content") or "").strip()

        if rol == "system":
            if i != 0:
                raise ValueError("El mensaje de sistema debe ir el primero")

        elif rol == "user":
            partes.append(f"<|im_start|>user\n{content}<|im_end|>\n")

        elif rol == "assistant":
            razonamiento, content = _separar_think(content)
            if i > ultima_peticion:
                partes.append(f"<|im_start|>assistant\n<think>\n{razonamiento}\n</think>\n\n{content}")
            else:
                partes.append(f"<|im_start|>assistant\n{content}")
            for n, llamada in enumerate(m.get("tool_calls") or []):
                if n == 0:
                    partes.append("\n\n" if content.strip() else "")
                else:
                    partes.append("\n")
                partes.append(_render_llamada(llamada))
            partes.append("<|im_end|>\n")

        elif rol == "tool":
            # Los resultados seguidos van juntos en un unico turno de usuario
            anterior = mensajes[i - 1]["role"] if i > 0 else None
            siguiente = mensajes[i + 1]["role"] if i + 1 < len(mensajes) else None
            if anterior != "tool":
                partes.append("<|im_start|>user")
            partes.append(f"\n<tool_response>\n{content}\n</tool_response>")
            if siguiente != "tool":
                partes.append("<|im_end|>\n")

        else:
            raise ValueError(f"Rol desconocido: {rol}")

    if generar:
        partes.append("<|im_start|>assistant\n<think>\n\n</think>\n\n")

    return "".join(partes)


# ---------------------------------------------------------------------------------------------
# Lectura de lo que escribe el modelo
# ---------------------------------------------------------------------------------------------

_RE_FUNCION = re.compile(r"<function=([^>\n]*)>")
_RE_PARAM = re.compile(r"<parameter=([^>\n]*)>\n?(.*?)(?:\n?</parameter>|(?=<parameter=)|(?=</function>)|$)", re.S)


def _convertir(valor, tipo):
    """El modelo escribe todos los valores como texto. Si el esquema pide otro tipo, se intenta
    interpretar como JSON; si no se puede, se deja como texto y validar() dara el error."""
    if tipo in (None, "string"):
        return valor
    try:
        return json.loads(valor)
    except (json.JSONDecodeError, ValueError):
        return valor


def leer_salida(texto, herramientas):
    """Decide si la salida del modelo es una respuesta final o una llamada.

    Devuelve un dict:
      {"tipo": "respuesta", "texto": ...}
      {"tipo": "llamada", "texto": razonamiento_previo, "nombre": ..., "args": {...}}
      {"tipo": "mal_formada", "texto": ..., "error": ...}   -> se le devuelve el error al modelo
    """
    # Por si el modelo abre su propio bloque de razonamiento
    _, texto = _separar_think(texto)

    inicio = texto.find("<tool_call>")
    if inicio == -1:
        inicio = texto.find("<function=")   # a veces se olvida de <tool_call>
    if inicio == -1:
        # Etiquetas sueltas que no forman una llamada: tampoco es una respuesta valida
        if "</function>" in texto or "<parameter=" in texto:
            return {"tipo": "mal_formada", "texto": texto.strip(),
                    "error": "la llamada no tiene el formato <tool_call><function=...>...</function></tool_call>"}
        return {"tipo": "respuesta", "texto": texto.strip()}

    previo, llamada = texto[:inicio].strip(), texto[inicio:]

    m = _RE_FUNCION.search(llamada)
    if not m:
        # Formato alternativo que a veces usan los modelos pequenos: JSON dentro de <tool_call>
        cuerpo = llamada.replace("<tool_call>", "").strip()
        try:
            d = json.loads(cuerpo)
            nombre = d["name"]
            args = d.get("arguments", {})
            if isinstance(args, str):
                args = json.loads(args)
            if not isinstance(args, dict):
                raise ValueError
            return {"tipo": "llamada", "texto": previo, "nombre": nombre, "args": args}
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            return {"tipo": "mal_formada", "texto": previo,
                    "error": "falta <function=nombre> dentro de <tool_call>"}

    nombre = m.group(1).strip()
    if not nombre:
        return {"tipo": "mal_formada", "texto": previo, "error": "la etiqueta <function=> no tiene nombre"}

    esquema = next((h["parameters"]["properties"] for h in herramientas if h["name"] == nombre), {})

    args = {}
    for clave, valor in _RE_PARAM.findall(llamada[m.end():]):
        clave = clave.strip()
        args[clave] = _convertir(valor.strip("\n"), esquema.get(clave, {}).get("type"))

    return {"tipo": "llamada", "texto": previo, "nombre": nombre, "args": args}
