# Práctica 6 · Harness mínimo para un agente de notas

Asistente de notas para el terminal. Un LLM local (llama.cpp en Docker) decide qué herramientas usar
y el *harness* (este programa) construye el texto que recibe el modelo, lee sus llamadas, las valida,
pide confirmación, las ejecuta y repite hasta que el modelo contesta.

## Modelo empleado

**Qwen3.5-2B, cuantización Q4_K_M** (`unsloth/Qwen3.5-2B-GGUF:Q4_K_M`, opción A del `.env`).
Se usa en modo de completar texto, a través del endpoint `/completion` (`src/completar.py`). No se
usan el endpoint de chat, las gramáticas, `json_schema` ni frameworks de agentes.

## Cómo se lanza

```
docker compose up -d                 # arranca llama.cpp (la primera vez descarga imagen y modelo)
docker compose logs -f               # progreso de la descarga (Ctrl+C no para el servidor)
python src/prueba_modelo.py          # comprueba que el servidor responde
python src/agente.py mis_notas       # lanza el asistente sobre la carpeta mis_notas
python pruebas/test_formato.py       # traductor vs plantilla oficial + lector (sin modelo; pip install jinja2)
python pruebas/test_bucle.py         # bucle con un modelo simulado que falla a proposito
python pruebas/ejecutar_pruebas.py   # sesion 1 con el modelo real (añadir "2" para la sesion 2)
docker compose down                  # para el servidor
```

Una línea vacía sale del asistente. Cada petición deja su traza en `trazas/AAAAMMDD-HHMMSS-*.json`.

## Estructura

| Archivo | Contenido |
|---|---|
| `src/formato.py` | **Traductor** (`construir_prompt`) y **lector de llamadas** (`leer_salida`). Código propio. |
| `src/agente.py` | **Bucle** (`Agente.turno`), confirmaciones, detección de repeticiones, herramientas extra `anadir_a_nota` y `quitar_de_nota`. |
| `src/notas.py`, `src/validar.py`, `src/completar.py`, `src/prueba_modelo.py` | Material proporcionado, sin cambios. |
| `pruebas/test_formato.py` | Pruebas del traductor contra la plantilla oficial, del lector y de la validación. |
| `pruebas/test_bucle.py` | Pruebas del bucle con un modelo simulado (errores, repeticiones, límite, denegaciones). |
| `pruebas/ejecutar_pruebas.py` | Sesiones de prueba con el modelo real; generan las trazas. |
| `pruebas/RESULTADOS.md` | Resultados, fallos encontrados y cambios hechos por ello. |
| `pruebas/chat_template_qwen3.5-2b.jinja` | Plantilla oficial descargada de Hugging Face (solo como referencia). |
| `trazas/v1`, `trazas/v2`, `trazas/final` | Trazas JSON y salida de terminal de cada versión del harness. |

## Diseño

### Traductor (`construir_prompt`)
La conversación se guarda como una lista de mensajes `system / user / assistant (+tool_calls) / tool`.
La función reescribe en Python cada regla de `chat_template.jinja`:

- El turno `system` lleva el bloque `# Tools` con cada herramienta en JSON
  (`{"type": "function", "function": {...}}`), las instrucciones de la plantilla para llamar
  y, al final, las instrucciones propias del asistente.
- Los turnos del asistente posteriores a la **última petición real** del usuario llevan
  `<think>\n\n</think>\n\n`. Los de peticiones anteriores se renderizan sin él, igual que hace la plantilla.
- Las llamadas se escriben como `<tool_call>\n<function=…>\n<parameter=…>\nvalor\n</parameter>\n</function>\n</tool_call>`.
  Si el modelo escribió texto antes de la llamada, se separa con `\n\n`.
- Los resultados van en `<tool_response>` dentro de un turno `user`. Si hay varios seguidos, se agrupan en el mismo turno.
- Se termina abriendo `<|im_start|>assistant\n<think>\n\n</think>\n\n` para que conteste sin razonar.

**Comprobación:** `pruebas/test_formato.py` renderiza seis conversaciones con la plantilla oficial
(jinja2, solo en la prueba) y comprueba que el texto sea **idéntico carácter a carácter**. Las
conversaciones son: una pregunta sin herramientas, el ejemplo del enunciado, varias llamadas seguidas
con un error devuelto, una confirmación denegada, varias peticiones en una sesión y dos llamadas en un
mismo turno.

**Formato de llamada elegido: el nativo de Qwen.** El modelo está entrenado con él, así que es el que
mejor escribe. Un formato propio obligaría a explicárselo en el prompt y a pelear contra su costumbre.

### Lector de llamadas (`leer_salida`)
La generación se para en `</tool_call>`, `<|im_end|>` o `<|im_start|>`. Si en la salida no hay
`<tool_call>` ni `<function=`, es la respuesta final. Si los hay, se extraen el nombre y los parámetros.
El lector tolera fallos típicos de un modelo pequeño:

- Falta `</parameter>` o falta `<tool_call>`: se lee igual.
- La llamada viene en JSON (`{"name":…, "arguments":…}`): también se acepta.
- Los valores se convierten al tipo que pide el esquema (el modelo lo escribe todo como texto).

Si la llamada no se entiende, es `mal_formada`: no se ejecuta y el error vuelve al modelo en un
`<tool_response>`. Toda llamada bien leída pasa por `validar()`. Si no es válida, tampoco se ejecuta
y el error vuelve al modelo.

### Bucle (`Agente.turno`)
- **Límite de pasos:** 6 llamadas al modelo por petición. Si se agotan, se avisa al usuario.
- **Repeticiones:** cada llamada se identifica con su nombre, sus argumentos y una huella SHA-1 de la
  carpeta de notas. Si se repite la misma llamada con la carpeta igual, se corta la petición y se avisa.
  Si las notas han cambiado, repetir la llamada sí está permitido (por ejemplo, volver a leer una nota tras editarla).
- **Confirmación.** Criterio: se confirma toda acción que **destruye contenido que ya existe**, porque
  no hay papelera ni historial para recuperarlo.
  - `borrar_nota` sobre una nota existente. Se muestra su contenido.
  - `crear_nota` sobre una nota **que ya existe**: la reemplaza entera. Se muestran el texto actual y el nuevo.
  - `quitar_de_nota`. Se muestran las líneas que se quitan y lo que queda.
  - No se confirman `listar_notas` ni `leer_nota` (solo leen), `crear_nota` de una nota nueva
    (se deshace borrándola), `anadir_a_nota` (no destruye nada) ni ninguna acción sobre una nota que
    no existe (no hay nada que perder y la aplicación da el error).
  - Si el usuario dice que no, la acción no se ejecuta y el modelo recibe "El usuario ha DENEGADO…" para que lo explique.
- **Avisos en el terminal:** `[pensando]`, `[usando leer_nota(titulo='compra')]`, `[esperando confirmación …]`,
  `[llamada inválida …]`, `[repetición detectada …]`, y el texto que el modelo escribe antes de una llamada.
- **Memoria entre peticiones:** `self.mensajes` se conserva entre llamadas a `turno`. Si el prompt supera
  unos 18 000 caracteres (aprox. 6 000 tokens de los 8 192 de contexto), se olvidan las peticiones
  más antiguas completas.

### Extra: herramientas propias
- `anadir_a_nota(titulo, texto)`: añade texto al final de una nota sin tocar lo que ya tiene. La
  petición más habitual ("apunta pan en la compra") obligaba al modelo a leer la nota y reescribirla
  entera con `crear_nota`, con riesgo de perder líneas. Con esta herramienta basta una llamada.
- `quitar_de_nota(titulo, texto)`: quita las líneas que contienen un texto. Se añadió **por lo que se
  vio en las trazas**: ante "quita los huevos de la compra", el modelo llamaba a `borrar_nota` y
  borraba la nota entera (ver `pruebas/RESULTADOS.md`).

## Pruebas realizadas

Resumen completo en **`pruebas/RESULTADOS.md`**.

- **Sin modelo:** el traductor coincide carácter a carácter con la plantilla oficial en 6 conversaciones.
  El lector acepta 10 variantes de salida. El bucle contiene los 9 tipos de fallo forzados con un modelo simulado.
- **Con el modelo:** 2 sesiones (19 peticiones) con 3 versiones del harness. Los fallos reales encontrados
  (borrar en vez de editar, mentir tras una denegación, confirmaciones inútiles) llevaron a los cambios
  de la versión final. Las trazas de cada versión están en `trazas/`.
