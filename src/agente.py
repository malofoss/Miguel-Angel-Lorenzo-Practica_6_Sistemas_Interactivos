import json
import sys
import time
from datetime import datetime
from pathlib import Path

import hashlib

from completar import completar
from formato import STOP, construir_prompt, leer_salida
from notas import HERRAMIENTAS, Notas
from validar import validar

MAX_PASOS = 6            # llamadas al modelo por peticion
MAX_TOKENS = 600         # por paso; crear_nota puede llevar un texto largo
MAX_CHARS_PROMPT = 18000  # ~6000 tokens, deja margen dentro de --ctx-size 8192

# Herramienta propia (extra): anadir una linea al final de una nota. Evita que el modelo tenga que
# reescribir la nota entera (y perder contenido) en el caso mas comun: "apunta X en la compra".
ANADIR = {"name": "anadir_a_nota",
          "description": "Añade texto al final de una nota existente sin borrar lo que ya tiene. "
                         "Si la nota no existe, la crea.",
          "parameters": {"type": "object",
                         "properties": {"titulo": HERRAMIENTAS[1]["parameters"]["properties"]["titulo"],
                                        "texto": {"type": "string", "description": "Texto que se añade."}},
                         "required": ["titulo", "texto"]}}

# Herramienta propia (extra): quitar las lineas que contienen un texto. Se anadio tras ver en las trazas
# que, ante "quita los huevos de la compra", el modelo de 2B llamaba a borrar_nota en vez de reescribir la nota.
QUITAR = {"name": "quitar_de_nota",
          "description": "Quita de una nota las líneas que contienen un texto, sin borrar el resto de la nota.",
          "parameters": {"type": "object",
                         "properties": {"titulo": HERRAMIENTAS[1]["parameters"]["properties"]["titulo"],
                                        "texto": {"type": "string",
                                                  "description": "Texto de las líneas que se quitan; por ejemplo, huevos."}},
                         "required": ["titulo", "texto"]}}

TOOLS = HERRAMIENTAS + [ANADIR, QUITAR]

SISTEMA = """Eres un asistente que gestiona las notas del usuario. Las notas son textos guardados con un título.
Reglas:
- Usa las herramientas para consultar o cambiar las notas. Nunca inventes el contenido de una nota: léela.
- Si no sabes cómo se llama una nota, usa listar_notas.
- Si una herramienta devuelve un error o dice que algo no existe, díselo al usuario; no lo inventes.
- Para añadir algo a una nota usa anadir_a_nota. Para quitar algo de una nota usa quitar_de_nota.
- crear_nota reemplaza la nota entera. borrar_nota borra la nota ENTERA, úsala solo si piden borrar la nota.
- Para resumir notas, lee cada una con leer_nota antes de contestar.
- Para renombrar una nota: léela, créala con el título nuevo y después borra la antigua.
- Si el usuario deniega una acción, no la repitas; dile que no se ha hecho y que la nota sigue como estaba.
- Si la petición no necesita las notas, contesta directamente sin herramientas.
- Responde en español, de forma breve."""


class Agente:
    def __init__(self, carpeta, confirmar, avisar):

        self.notas = Notas(carpeta)
        self.confirmar = confirmar  # confirmar(pregunta): True / False
        self.avisar = avisar        # avisar("pensando"), avisar("usando leer_nota(titulo='compra')"), etc
        self.mensajes = [{"role": "system", "content": SISTEMA}]

    # ----------------------------------------------------------------------------------------
    # Aplicacion de notas
    # ----------------------------------------------------------------------------------------

    def _estado(self):
        """Huella de la carpeta de notas: si no cambia, repetir una llamada no aporta nada."""
        h = hashlib.sha1()
        for p in sorted(self.notas.carpeta.glob("*.txt")):
            h.update(p.name.encode())
            h.update(p.read_bytes())
        return h.hexdigest()

    def _ejecutar(self, nombre, args):
        """Ejecuta la herramienta. Los errores de la aplicacion vuelven como texto para el modelo."""
        try:
            if nombre == "anadir_a_nota":
                previo = self.notas.leer_nota(args["titulo"]) if self.notas.existe(args["titulo"]) else ""
                nuevo = (previo.rstrip("\n") + "\n" + args["texto"]) if previo.strip() else args["texto"]
                self.notas.crear_nota(args["titulo"], nuevo)
                return True, f"Texto añadido a la nota \"{args['titulo'].strip().lower()}\"."
            if nombre == "quitar_de_nota":
                lineas = self.notas.leer_nota(args["titulo"]).split("\n")
                quedan, quitadas = self._partir(lineas, args["texto"])
                if not quitadas:
                    return False, f"Error: ninguna línea de la nota \"{args['titulo']}\" contiene \"{args['texto']}\""
                self.notas.crear_nota(args["titulo"], "\n".join(quedan))
                return True, f"Quitadas de \"{args['titulo']}\": {', '.join(quitadas)}. Queda: {' / '.join(quedan) or '(vacía)'}"
            return True, getattr(self.notas, nombre)(**args)
        except ValueError as e:
            return False, f"Error: {e}"

    @staticmethod
    def _partir(lineas, texto):
        quitar = [l for l in lineas if texto.strip().lower() in l.lower()]
        return [l for l in lineas if l not in quitar], quitar

    def _necesita_confirmacion(self, nombre, args):
        """Criterio: se confirma toda acción que destruye contenido que ya existe, porque no se puede
        recuperar (no hay papelera ni historial): borrar una nota, reemplazar una existente o quitar líneas.
        Leer, listar, crear una nota nueva o añadir no destruyen nada y no se confirman. Si la nota no
        existe no se pregunta: no hay nada que perder y la aplicación devolverá el error al modelo."""
        try:
            if nombre in ("borrar_nota", "crear_nota", "quitar_de_nota") and not self.notas.existe(args["titulo"]):
                return None
            actual = self.notas.leer_nota(args["titulo"]) if "titulo" in args else ""
            if nombre == "borrar_nota":
                return f"¿Borrar la nota \"{args['titulo']}\" (contenido: {actual!r})? No se puede deshacer."
            if nombre == "quitar_de_nota":
                quedan, quitadas = self._partir(actual.split("\n"), args["texto"])
                if not quitadas:
                    return None
                return f"¿Quitar de \"{args['titulo']}\" las líneas {quitadas}? Quedará: {quedan}"
            if nombre == "crear_nota":
                return (f"La nota \"{args['titulo']}\" ya existe y se va a REEMPLAZAR.\n"
                        f"    Ahora:  {actual!r}\n    Quedará: {args['texto']!r}\n  ¿Continuar?")
        except ValueError:
            return None   # título inválido: la aplicación dará el error al ejecutar
        return None

    # ----------------------------------------------------------------------------------------
    # Contexto
    # ----------------------------------------------------------------------------------------

    def _recortar_contexto(self):
        """Si la conversación no cabe en el contexto, se olvidan las peticiones más antiguas
        (completas: petición, llamadas, resultados y respuesta), nunca la actual."""
        while len(construir_prompt(self.mensajes, TOOLS)) > MAX_CHARS_PROMPT:
            peticiones = [i for i, m in enumerate(self.mensajes) if m["role"] == "user"]
            if len(peticiones) < 2:
                break
            del self.mensajes[peticiones[0]:peticiones[1]]

    # ----------------------------------------------------------------------------------------
    # El bucle
    # ----------------------------------------------------------------------------------------

    def _terminar(self, respuesta, traza):
        self.mensajes.append({"role": "assistant", "content": respuesta})
        return respuesta, traza

    def turno(self, peticion):

        self.mensajes.append({"role": "user", "content": peticion})
        traza = []
        vistas = set()   # (llamada, estado de las notas) ya hechas en esta petición

        for paso in range(1, MAX_PASOS + 1):

            self._recortar_contexto()
            prompt = construir_prompt(self.mensajes, TOOLS)

            self.avisar("pensando")
            r = completar(prompt, stop=STOP, max_tokens=MAX_TOKENS)
            salida = leer_salida(r["texto"], TOOLS)

            registro = {"paso": paso, "prompt": prompt, "salida_modelo": r["texto"], "motivo": r["motivo"],
                        "tokens": r["tokens"], "ms": round(r["ms"]), "tipo": salida["tipo"]}
            traza.append(registro)

            # --- Respuesta final --------------------------------------------------------------
            if salida["tipo"] == "respuesta":
                texto = salida["texto"]
                if not texto:
                    texto = "(El modelo no ha devuelto ninguna respuesta.)"
                elif r["motivo"] == "limite":
                    texto += " [...] (respuesta cortada por el límite de tokens)"
                return self._terminar(texto, traza)

            if salida["texto"]:
                self.avisar(f"el modelo dice: {salida['texto'][:200]}")

            # --- Llamada mal escrita: no se ejecuta, el error vuelve al modelo ------------------
            if salida["tipo"] == "mal_formada":
                error = f"Error: llamada mal escrita: {salida['error']}"
                self.avisar(f"llamada mal escrita ({salida['error']}), se devuelve el error al modelo")
                registro["resultado"] = error
                self.mensajes.append({"role": "assistant", "content": r["texto"]})
                self.mensajes.append({"role": "tool", "content": error})
                continue

            nombre, args = salida["nombre"], salida["args"]
            llamada = f"{nombre}({', '.join(f'{k}={v!r}' for k, v in args.items())})"
            registro.update({"herramienta": nombre, "argumentos": args})

            self.mensajes.append({"role": "assistant", "content": salida["texto"],
                                  "tool_calls": [{"name": nombre, "arguments": args}]})

            # --- Repeticiones: misma llamada y las notas no han cambiado -> cortar -------------
            firma = (nombre, json.dumps(args, sort_keys=True, ensure_ascii=False), self._estado())
            if firma in vistas:
                aviso = (f"El modelo ha repetido la llamada {llamada} sin que cambie nada. "
                         f"Se corta la petición para no entrar en un bucle.")
                self.avisar("repetición detectada, se corta")
                registro["resultado"] = "cortado por repetición"
                self.mensajes.append({"role": "tool", "content": "Error: llamada repetida, petición cancelada."})
                return self._terminar(aviso, traza)
            vistas.add(firma)

            # --- Validación ---------------------------------------------------------------------
            error = validar(nombre, args, TOOLS)
            if error:
                self.avisar(f"llamada inválida {llamada}: {error}")
                resultado = f"Error: {error}"
                registro.update({"validacion": error, "resultado": resultado})
                self.mensajes.append({"role": "tool", "content": resultado})
                continue

            # --- Confirmación -----------------------------------------------------------------
            pregunta = self._necesita_confirmacion(nombre, args)
            if pregunta:
                self.avisar(f"esperando confirmación para {llamada}")
                confirmado = self.confirmar(pregunta)
                registro["confirmado"] = confirmado
                if not confirmado:
                    resultado = f"El usuario ha DENEGADO {llamada}. La acción NO se ha ejecutado y las notas siguen como estaban."
                    self.avisar("acción denegada, no se ejecuta")
                    registro["resultado"] = resultado
                    self.mensajes.append({"role": "tool", "content": resultado})
                    continue

            # --- Ejecución ----------------------------------------------------------------------
            self.avisar(f"usando {llamada}")
            ok, resultado = self._ejecutar(nombre, args)
            registro["resultado"] = resultado
            self.mensajes.append({"role": "tool", "content": resultado})

        self.avisar(f"límite de {MAX_PASOS} pasos alcanzado")
        return self._terminar(f"No he podido terminar la petición en {MAX_PASOS} pasos. "
                              f"Prueba a pedirlo de otra forma o por partes.", traza)


def main():

    carpeta = sys.argv[1] if len(sys.argv) > 1 else "mis_notas"

    trazas = Path("trazas")

    trazas.mkdir(exist_ok=True)

    def confirmar(pregunta):
        return input(f"  {pregunta} (s/n) ").strip().lower() in ("s", "si", "sí", "y", "yes")

    agente = Agente(carpeta, confirmar, avisar=lambda estado: print(f"  [{estado}]"))

    print(f'Notes assistant on folder "{carpeta}". Empty line to quit.')

    while True:

        try:
            peticion = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            break

        if not peticion:
            break

        inicio = time.perf_counter()

        try:
            respuesta, traza = agente.turno(peticion)

        except (ConnectionError, RuntimeError) as e:

            print(f"  [error] {e}")
            continue

        segundos = time.perf_counter() - inicio

        print(respuesta)

        print(f"  ({segundos:.1f} s)")

        nombre = datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json"
        registro = {"peticion": peticion, "respuesta": respuesta, "segundos": round(segundos, 2), "traza": traza}

        (trazas / nombre).write_text(json.dumps(registro, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
