"""Pruebas del traductor y del lector de llamadas, sin modelo.

El traductor (src/formato.py) se compara caracter a caracter con la plantilla oficial de Qwen3.5-2B
(pruebas/chat_template_qwen3.5-2b.jinja) renderizada con jinja2, igual que hace transformers.
jinja2 solo se usa aqui, como referencia para comprobar; el agente no lo usa.

    pip install jinja2
    python pruebas/test_formato.py
"""
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "src"))

from formato import construir_prompt, leer_salida  # noqa: E402
from agente import SISTEMA, TOOLS  # noqa: E402
from validar import validar  # noqa: E402


def plantilla_oficial(mensajes, herramientas):
    import jinja2

    def raise_exception(msg):
        raise jinja2.exceptions.TemplateError(msg)

    env = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, extensions=["jinja2.ext.loopcontrols"])
    env.filters["tojson"] = lambda x, **k: json.dumps(x, ensure_ascii=False)
    env.globals["raise_exception"] = raise_exception
    t = env.from_string((Path(__file__).parent / "chat_template_qwen3.5-2b.jinja").read_text(encoding="utf-8"))
    tools = [{"type": "function", "function": h} for h in herramientas]
    # La plantilla espera las llamadas con "function": {...}
    msgs = []
    for m in mensajes:
        m = dict(m)
        if m.get("tool_calls"):
            m["tool_calls"] = [{"type": "function", "function": c} for c in m["tool_calls"]]
        msgs.append(m)
    return t.render(messages=msgs, tools=tools, add_generation_prompt=True, enable_thinking=False)


def llamada(nombre, **args):
    return {"role": "assistant", "content": "", "tool_calls": [{"name": nombre, "arguments": args}]}


SYS = {"role": "system", "content": SISTEMA}

CONVERSACIONES = {
    "pregunta sin herramientas": [SYS, {"role": "user", "content": "Hola, ¿qué puedes hacer?"}],

    "ejemplo del enunciado (una llamada)": [
        SYS, {"role": "user", "content": "¿Qué pone en la nota viajes?"},
        llamada("leer_nota", titulo="viajes"),
        {"role": "tool", "content": "Lisboa en mayo, tren a las 8"}],

    "varias llamadas seguidas + error devuelto": [
        SYS, {"role": "user", "content": "Lee la nota de la compra"},
        llamada("leer_nota", titulo="compras"),
        {"role": "tool", "content": "Error: no existe la nota \"compras\""},
        llamada("listar_notas"),
        {"role": "tool", "content": "compra, viajes"},
        llamada("leer_nota", titulo="compra"),
        {"role": "tool", "content": "leche\nhuevos"}],

    "razonamiento antes de la llamada + confirmación denegada": [
        SYS, {"role": "user", "content": "borra viajes"},
        {"role": "assistant", "content": "Voy a borrar la nota.",
         "tool_calls": [{"name": "borrar_nota", "arguments": {"titulo": "viajes"}}]},
        {"role": "tool", "content": "El usuario ha DENEGADO borrar_nota. La acción NO se ha ejecutado."}],

    "varias peticiones en la misma sesión": [
        SYS, {"role": "user", "content": "¿Qué notas tengo?"},
        llamada("listar_notas"),
        {"role": "tool", "content": "compra, viajes"},
        {"role": "assistant", "content": "Tienes dos notas: compra y viajes."},
        {"role": "user", "content": "Crea una nota ideas con: app de recetas\ny otra línea"},
        llamada("crear_nota", titulo="ideas", texto="app de recetas\ny otra línea"),
        {"role": "tool", "content": "Nota \"ideas\" creada."},
        {"role": "assistant", "content": "Hecho, he creado la nota ideas."},
        {"role": "user", "content": "gracias"}],

    "dos llamadas en el mismo turno (la plantilla lo admite)": [
        SYS, {"role": "user", "content": "lee compra y viajes"},
        {"role": "assistant", "content": "",
         "tool_calls": [{"name": "leer_nota", "arguments": {"titulo": "compra"}},
                        {"name": "leer_nota", "arguments": {"titulo": "viajes"}}]},
        {"role": "tool", "content": "leche"}, {"role": "tool", "content": "Lisboa"}],
}


def test_traductor():
    for nombre, conv in CONVERSACIONES.items():
        mio, oficial = construir_prompt(conv, TOOLS), plantilla_oficial(conv, TOOLS)
        assert mio == oficial, f"{nombre}: difiere\n--- mio ---\n{mio}\n--- oficial ---\n{oficial}"
        print(f"  OK traductor == plantilla oficial: {nombre}")


def test_lector():
    casos = [
        # (salida del modelo, tipo esperado, nombre, args)
        ("Tienes 2 notas.", "respuesta", None, None),
        ("<tool_call>\n<function=leer_nota>\n<parameter=titulo>\nviajes\n</parameter>\n</function>\n",
         "llamada", "leer_nota", {"titulo": "viajes"}),
        ("Voy a mirar.\n\n<tool_call>\n<function=listar_notas>\n</function>\n", "llamada", "listar_notas", {}),
        ("<tool_call>\n<function=crear_nota>\n<parameter=titulo>\nideas\n</parameter>\n<parameter=texto>\n"
         "línea 1\nlínea 2\n</parameter>\n</function>\n", "llamada", "crear_nota",
         {"titulo": "ideas", "texto": "línea 1\nlínea 2"}),
        # sin </parameter> de cierre
        ("<tool_call>\n<function=leer_nota>\n<parameter=titulo>\ncompra\n</function>\n",
         "llamada", "leer_nota", {"titulo": "compra"}),
        # sin <tool_call>
        ("<function=borrar_nota>\n<parameter=titulo>\nx\n</parameter>\n</function>", "llamada", "borrar_nota",
         {"titulo": "x"}),
        # JSON dentro de <tool_call> (estilo Hermes)
        ('<tool_call>\n{"name": "leer_nota", "arguments": {"titulo": "compra"}}\n', "llamada", "leer_nota",
         {"titulo": "compra"}),
        ("<tool_call>\nleer la nota\n", "mal_formada", None, None),
        ("<tool_call>\n<function=>\n</function>\n", "mal_formada", None, None),
        ("<think>\nhmm\n</think>\n\nHola", "respuesta", None, None),
    ]
    for texto, tipo, nombre, args in casos:
        s = leer_salida(texto, TOOLS)
        assert s["tipo"] == tipo, (texto, s)
        if tipo == "llamada":
            assert s["nombre"] == nombre and s["args"] == args, (texto, s)
        print(f"  OK lector: {texto[:45]!r} -> {tipo}")


def test_validacion():
    assert validar("leer_nota", {"titulo": "x"}, TOOLS) is None
    assert "no existe" in validar("editar_nota", {"titulo": "x"}, TOOLS)
    assert "faltan" in validar("crear_nota", {"titulo": "x"}, TOOLS)
    assert "no admite" in validar("leer_nota", {"titulo": "x", "nota": "y"}, TOOLS)
    print("  OK validar: herramienta inexistente, faltan y sobran argumentos")


if __name__ == "__main__":
    test_traductor()
    test_lector()
    test_validacion()
    print("Todas las pruebas pasan.")
