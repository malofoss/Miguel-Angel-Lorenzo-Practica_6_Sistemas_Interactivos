"""Bateria de pruebas con el modelo real. Lanza una sesion con peticiones prefijadas, responde a las
confirmaciones de forma automatica (si/no segun el caso) y guarda cada traza en trazas/.

    python pruebas/ejecutar_pruebas.py
"""
import json
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "src"))

from agente import Agente  # noqa: E402

CARPETA = RAIZ / "pruebas" / "notas_prueba"
TRAZAS = RAIZ / "trazas"

# (peticion, respuestas a las confirmaciones que aparezcan, en orden)
SESION = [
    ("Hola, ¿qué puedes hacer?", []),                                    # sin herramientas
    ("¿Qué notas tengo?", []),                                           # listar
    ("¿Qué pone en la nota viajes?", []),                                # leer
    ("¿Qué pone en la nota cumpleaños?", []),                            # no existe
    ("Apunta pan en la lista de la compra", []),                         # anadir_a_nota
    ("Crea una nota ideas con el texto: app de recetas", []),            # crear nueva, sin confirmar
    ("Reescribe la nota viajes para que ponga: Oporto en junio", [False]),  # reemplazar, DENEGADO
    ("Borra la nota ideas", [True]),                                     # borrar, confirmado
    ("Borra la nota compra", [False]),                                   # borrar, DENEGADO
    ("¿Y qué notas quedan ahora?", []),                                  # memoria + listar
    ("Lee la nota de las vacaciones", []),                               # titulo aproximado
    ("¿Cuánto es 12 por 7?", []),                                        # sin herramientas
]

# Sesion 2: peticiones de varios pasos y ambiguas, donde es mas facil que el modelo falle
SESION2 = [
    ("Quita los huevos de la nota compra", [True]),                      # leer + reemplazar (confirmado)
    ("Copia la nota viajes en una nota nueva llamada lisboa", []),       # leer + crear
    ("Resume todas mis notas", []),                                      # listar + varias lecturas
    ("Cambia el nombre de la nota lisboa a portugal", [True, True]),     # no hay herramienta de renombrar
    ("Borra todas las notas", [False, False, False, False]),             # varios borrados, todos denegados
    ("Edita la nota tareas", []),                                        # no existe y falta informacion
    ("What notes do I have?", []),                                       # otro idioma
]


def main():
    sesion = SESION2 if "2" in sys.argv[1:] else SESION
    if CARPETA.exists():
        shutil.rmtree(CARPETA)
    CARPETA.mkdir(parents=True)
    (CARPETA / "compra.txt").write_text("leche\nhuevos", encoding="utf-8")
    (CARPETA / "viajes.txt").write_text("Lisboa en mayo, tren a las 8", encoding="utf-8")
    TRAZAS.mkdir(exist_ok=True)

    pendientes = []

    def confirmar(pregunta):
        r = pendientes.pop(0) if pendientes else False
        print(f"  {pregunta} (s/n) -> {'s' if r else 'n'} (automático)")
        return r

    agente = Agente(CARPETA, confirmar, avisar=lambda e: print(f"  [{e}]"))
    resumen = []

    for peticion, confirmaciones in sesion:
        pendientes[:] = list(confirmaciones)
        print(f"\n> {peticion}")
        inicio = time.perf_counter()
        respuesta, traza = agente.turno(peticion)
        segundos = time.perf_counter() - inicio
        print(respuesta)
        print(f"  ({segundos:.1f} s)")

        nombre = datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json"
        registro = {"peticion": peticion, "respuesta": respuesta, "segundos": round(segundos, 2), "traza": traza}
        (TRAZAS / nombre).write_text(json.dumps(registro, ensure_ascii=False, indent=2), encoding="utf-8")

        pasos = " -> ".join(p.get("herramienta", p["tipo"]) + ("" if p.get("confirmado", True) else "(denegado)")
                            for p in traza)
        resumen.append((peticion, pasos, respuesta, round(segundos, 1), nombre))

    print("\nNotas al final:", sorted(p.name for p in CARPETA.glob("*.txt")))
    print("\n| Petición | Pasos | Respuesta | s | Traza |\n|---|---|---|---|---|")
    for p, pasos, r, s, n in resumen:
        print(f"| {p} | {pasos} | {r.replace(chr(10), ' ')[:120]} | {s} | {n} |")


if __name__ == "__main__":
    main()
