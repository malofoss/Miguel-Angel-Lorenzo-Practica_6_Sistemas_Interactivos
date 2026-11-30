import sys
from pathlib import Path

TITULO = {"type": "string", "description": "Título de la nota, normalmente una o dos palabras; por ejemplo, compra."}

HERRAMIENTAS = [
    {"name": "listar_notas", "description": "Lista los títulos de todas las notas guardadas.",
     "parameters": {"type": "object", "properties": {}, "required": []}},
    {"name": "leer_nota", "description": "Devuelve el contenido de una nota.",
     "parameters": {"type": "object", "properties": {"titulo": TITULO}, "required": ["titulo"]}},
    {"name": "crear_nota", "description": "Crea una nota o reemplaza por completo el contenido de una existente.",
     "parameters": {"type": "object",
                    "properties": {"titulo": TITULO,
                                   "texto": {"type": "string", "description": "Contenido completo de la nota."}},
                    "required": ["titulo", "texto"]}},
    {"name": "borrar_nota", "description": "Borra una nota.",
     "parameters": {"type": "object", "properties": {"titulo": TITULO}, "required": ["titulo"]}},
]


class Notas:
    def __init__(self, carpeta):
        self.carpeta = Path(carpeta)
        self.carpeta.mkdir(parents=True, exist_ok=True)

    def _ruta(self, titulo):
        t = titulo.strip().lower()
        if not t or any(c in t for c in '/\\:') or t.startswith('.'):
            raise ValueError(f"título inválido: \"{titulo}\". Un título no puede estar vacío, llevar \"/\", \"\\\" "
                             f"ni \":\", ni empezar por punto")
        return self.carpeta / f"{t}.txt"

    def existe(self, titulo):
        return self._ruta(titulo).exists()

    def listar_notas(self):
        titulos = sorted(p.stem for p in self.carpeta.glob("*.txt"))
        return ", ".join(titulos) if titulos else "No hay notas."

    def leer_nota(self, titulo):
        ruta = self._ruta(titulo)
        if not ruta.exists():
            raise ValueError(f"no existe la nota \"{titulo}\"")
        return ruta.read_text(encoding="utf-8")

    def crear_nota(self, titulo, texto):
        ruta = self._ruta(titulo)
        existia = ruta.exists()
        ruta.write_text(texto, encoding="utf-8")
        return f"Nota \"{ruta.stem}\" {'reemplazada' if existia else 'creada'}."

    def borrar_nota(self, titulo):
        ruta = self._ruta(titulo)
        if not ruta.exists():
            raise ValueError(f"no existe la nota \"{titulo}\"")
        ruta.unlink()
        return f"Nota \"{ruta.stem}\" borrada."


if __name__ == "__main__":

    notas, orden, args = Notas(sys.argv[1]), sys.argv[2], sys.argv[3:]

    metodo = {"listar": notas.listar_notas, "leer": notas.leer_nota,
              "crear": notas.crear_nota, "borrar": notas.borrar_nota}[orden]

    try:
        print(metodo(*args))
    except ValueError as e:
        print("Error:", e)
