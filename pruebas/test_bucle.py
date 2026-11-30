"""Pruebas del bucle con un modelo simulado: el modelo real casi nunca falla de estas formas, asi que se
sustituye completar() por respuestas guionizadas para forzar cada caso y comprobar que el harness lo contiene.

    python pruebas/test_bucle.py
"""
import shutil
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "src"))

import agente as modulo  # noqa: E402
from agente import MAX_PASOS, Agente  # noqa: E402

CARPETA = RAIZ / "pruebas" / "notas_simuladas"


def llamada(funcion, **args):
    params = "".join(f"<parameter={k}>\n{v}\n</parameter>\n" for k, v in args.items())
    return f"<tool_call>\n<function={funcion}>\n{params}</function>\n"


def preparar(salidas, confirmaciones=()):
    if CARPETA.exists():
        shutil.rmtree(CARPETA)
    CARPETA.mkdir(parents=True)
    (CARPETA / "compra.txt").write_text("leche\nhuevos", encoding="utf-8")

    cola, prompts, avisos, resp = list(salidas), [], [], list(confirmaciones)

    def falso_completar(prompt, stop=(), **k):
        prompts.append(prompt)
        texto = cola.pop(0) if cola else "Fin."
        return {"texto": texto, "motivo": "parada" if "<tool_call>" in texto else "fin", "parada": "",
                "tokens": 0, "ms": 0}

    modulo.completar = falso_completar
    a = Agente(CARPETA, lambda p: resp.pop(0) if resp else False, avisos.append)
    return a, prompts, avisos


def caso(titulo):
    print(f"  OK {titulo}")


def test_herramienta_inexistente():
    a, prompts, avisos = preparar([llamada("editar_nota", titulo="compra"), "No puedo editar."])
    r, traza = a.turno("edita compra")
    assert "no existe" in traza[0]["validacion"]
    assert "<tool_response>\nError: la herramienta \"editar_nota\" no existe" in prompts[1]
    caso("herramienta inexistente -> no se ejecuta, el error vuelve al modelo")


def test_argumentos_mal():
    a, prompts, _ = preparar([llamada("leer_nota", nombre="compra"), "?"])
    _, traza = a.turno("lee compra")
    assert "faltan" in traza[0]["validacion"] and "no admite" in traza[0]["validacion"]
    caso("argumento equivocado -> validar() lo rechaza y el error vuelve al modelo")


def test_mal_formada():
    a, prompts, _ = preparar(["<tool_call>\nleer compra por favor\n", "Vale."])
    _, traza = a.turno("lee compra")
    assert traza[0]["tipo"] == "mal_formada"
    assert "Error: llamada mal escrita" in prompts[1]
    caso("llamada mal escrita -> no se ejecuta, el error vuelve al modelo")


def test_repeticion():
    a, _, avisos = preparar([llamada("leer_nota", titulo="compra")] * 5)
    r, traza = a.turno("lee compra")
    assert len(traza) == 2 and traza[1]["resultado"] == "cortado por repetición"
    assert "repetido" in r and any("repetición" in x for x in avisos)
    caso("misma llamada sin cambios -> se corta en el 2º intento y se avisa")


def test_repeticion_con_cambio_permitida():
    # leer, anadir (cambia la nota), volver a leer: la segunda lectura NO es repeticion
    a, _, _ = preparar([llamada("leer_nota", titulo="compra"), llamada("anadir_a_nota", titulo="compra", texto="pan"),
                        llamada("leer_nota", titulo="compra"), "Ahora tiene leche, huevos y pan."])
    r, traza = a.turno("añade pan y enséñamela")
    assert traza[2]["resultado"] == "leche\nhuevos\npan" and r.startswith("Ahora")
    caso("repetir una lectura después de modificar la nota sí se permite")


def test_limite_pasos():
    salidas = [llamada("leer_nota", titulo=f"n{i}") for i in range(20)]
    a, _, avisos = preparar(salidas)
    r, traza = a.turno("busca algo")
    assert len(traza) == MAX_PASOS and "pasos" in r
    caso(f"el modelo no para -> se corta a los {MAX_PASOS} pasos y se avisa")


def test_denegada():
    a, prompts, _ = preparar([llamada("borrar_nota", titulo="compra"), "No la he borrado."], [False])
    r, traza = a.turno("borra compra")
    assert (CARPETA / "compra.txt").exists() and traza[0]["confirmado"] is False
    assert "DENEGADO" in prompts[1]
    caso("confirmación denegada -> la nota sigue existiendo y el modelo lo sabe")


def test_sin_confirmacion_si_no_existe():
    preguntas = []
    a, _, _ = preparar([llamada("borrar_nota", titulo="huevos"), "No existe."])
    a.confirmar = lambda p: preguntas.append(p) or True
    a.turno("borra huevos")
    assert not preguntas
    caso("borrar una nota que no existe -> no se pregunta, la aplicación da el error")


def test_memoria_entre_peticiones():
    a, prompts, _ = preparar(["Hola.", "Te llamas Ana."])
    a.turno("me llamo Ana")
    a.turno("¿cómo me llamo?")
    assert "me llamo Ana" in prompts[1] and "Hola." in prompts[1]
    caso("la segunda petición incluye la conversación anterior")


if __name__ == "__main__":
    for nombre, f in list(globals().items()):
        if nombre.startswith("test_"):
            f()
    shutil.rmtree(CARPETA, ignore_errors=True)
    print("Todas las pruebas del bucle pasan.")
