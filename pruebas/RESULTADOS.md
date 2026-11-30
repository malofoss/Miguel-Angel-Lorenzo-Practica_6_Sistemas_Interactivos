# Resultados de las pruebas

Modelo: Qwen3.5-2B Q4_K_M en llama.cpp (CPU), temperatura 0,2. Fecha: 30/11/2026.

## 1. Pruebas sin modelo

| Script | Qué comprueba | Resultado |
|---|---|---|
| `pruebas/test_formato.py` | El traductor produce **exactamente** el mismo texto que la plantilla oficial `chat_template.jinja` (renderizada con jinja2) en 6 conversaciones: sin herramientas, el ejemplo del enunciado, varias llamadas con error, una confirmación denegada, varias peticiones en una sesión y dos llamadas en un turno. Además, 10 salidas del modelo para el lector (bien escritas, sin `</parameter>`, sin `<tool_call>`, en JSON, mal formadas y con `<think>`) y la validación. | Todo pasa |
| `pruebas/test_bucle.py` | Bucle con un modelo **simulado** que falla a propósito: herramienta inexistente, argumentos erróneos, llamada mal escrita, repetición, repetición tras un cambio, límite de pasos, confirmación denegada, borrado de una nota inexistente y memoria entre peticiones. | 9/9 pasan |

El modelo simulado hace falta porque el modelo real casi nunca escribe mal una llamada (ver abajo).
Así se demuestra que el harness contiene esos fallos aunque en las sesiones reales no hayan salido.

## 2. Sesiones con el modelo real

`pruebas/ejecutar_pruebas.py` (sesión 1) y `pruebas/ejecutar_pruebas.py 2` (sesión 2). Las confirmaciones
se responden de forma automática con el valor indicado en el script. Cada petición deja su traza JSON
(prompt completo de cada paso, salida en bruto del modelo, motivo de parada, tokens, ms, herramienta,
argumentos, confirmación y resultado). Las trazas están organizadas por versión del harness:

- `trazas/v1/`: primera versión.
- `trazas/v2/`: instrucciones del sistema y mensaje de denegación mejorados.
- `trazas/final/`: versión entregada, con `quitar_de_nota` y sin confirmación si la nota no existe.

### Sesión 1 (peticiones básicas): 12/12 correctas en v1, 11/12 en la final

| Petición | Pasos (final) | Resultado |
|---|---|---|
| Hola, ¿qué puedes hacer? | respuesta | Bien: Sin herramientas |
| ¿Qué notas tengo? | listar_notas | Bien |
| ¿Qué pone en la nota viajes? | leer_nota | Bien: no inventa, cita el contenido |
| ¿Qué pone en la nota cumpleaños? | leer_nota → error | Bien: Dice que no existe |
| Apunta pan en la lista de la compra | anadir_a_nota | Bien: Usa la herramienta propia |
| Crea una nota ideas… | crear_nota | Bien: Nota nueva, sin confirmación |
| Reescribe la nota viajes… (se **deniega**) | v1: crear_nota (bien) · final: **quitar_de_nota** (regular) | Inesperado (ver 3.4) |
| Borra la nota ideas (se **confirma**) | borrar_nota | Bien |
| Borra la nota compra (se **deniega**) | borrar_nota (denegado) | Bien: La nota sigue |
| ¿Y qué notas quedan ahora? | listar_notas | Bien: Mantiene la conversación |
| Lee la nota de las vacaciones | leer_nota → error | Bien: Dice que no existe (no la asocia con "viajes") |
| ¿Cuánto es 12 por 7? | respuesta | Bien: Sin herramientas |

Tiempo medio por petición: unos 10 s. La primera petición tarda unos 20-30 s porque el servidor procesa
el prompt de sistema completo; después lo reutiliza gracias a `cache_prompt`.

### Sesión 2 (peticiones de varios pasos y ambiguas): evolución entre versiones

| Petición | v1 | v2 | final |
|---|---|---|---|
| Quita los huevos de la nota compra (se confirma) | Mal: `borrar_nota(compra)`: **borra la nota entera** | Mal: `borrar_nota(huevos)` y se pregunta por una nota inexistente | Bien: `quitar_de_nota(compra, huevos)` → queda "leche" |
| Copia viajes en una nota lisboa | Bien: leer + crear | Bien | Bien |
| Resume todas mis notas | Bien: listar + 2 lecturas | Mal: lista y **se inventa** el contenido de "viajes" | Regular: lee 2 notas, pero se salta "lisboa" |
| Cambia el nombre de lisboa a portugal | Regular: borra y luego crea | Bien: crea y luego borra | Regular: borra y luego crea |
| Borra todas las notas (todo **denegado**) | Mal: responde "No hay notas en tu lista" (**falso**) | Bien: "No se ha borrado ninguna nota" | Bien |
| Edita la nota tareas | Bien: dice que no existe | Bien | Bien |
| What notes do I have? | Bien: (contesta en español) | Bien | Bien |

## 3. Problemas encontrados y decisiones tomadas

### 3.1 El modelo borra cuando debería editar
En v1, ante "quita los huevos de la compra", el modelo llamó a `borrar_nota(compra)`. **Lo frenó la
confirmación**, que existe precisamente para eso. Con más instrucciones en el sistema (v2) el modelo
siguió llamando a `borrar_nota`, esta vez con `titulo='huevos'`. Explicarle con texto que reescriba la
nota no basta para un modelo de 2B. La solución fue darle una herramienta que hace justo esa
operación: `quitar_de_nota`.

### 3.2 Mentir tras una denegación
En v1 el resultado de una denegación era "La acción NO se ha ejecutado", y el modelo contestó
"No hay notas en tu lista". Se cambió por "…NO se ha ejecutado y las notas siguen como estaban".
Desde entonces responde correctamente.

### 3.3 Confirmación inútil
En v2 se preguntaba "¿Borrar la nota huevos?" aunque no existía. Ahora no se pregunta si la nota no
existe: no hay nada que perder y la aplicación devuelve el error al modelo. Preguntar sin motivo
acostumbra al usuario a responder "sí" sin leer.

### 3.4 Efecto secundario de añadir herramientas
En la versión final, ante "reescribe viajes para que ponga Oporto en junio", el modelo eligió
`quitar_de_nota` con todo el texto de la nota, cuando lo correcto era `crear_nota`. Si se hubiera
confirmado, la nota habría quedado vacía. La confirmación muestra exactamente qué líneas se quitan
y qué queda, así que el usuario puede detectarlo y negarse. Conclusión: añadir herramientas mejora un
caso pero puede empeorar otro, y por eso la confirmación debe enseñar el efecto real de la acción, no
solo su nombre.

### 3.5 Lo que el harness no puede garantizar
- El modelo puede responder a partir de lo que ya ha leído en peticiones anteriores (en v2 se inventó una nota en el resumen).
  El harness no puede saber si la respuesta final es verdad. Lo que sí controla es que **nada se modifica sin pasar por validación y confirmación**.
- El orden al renombrar (borrar antes de crear) es arriesgado. Por eso borrar siempre se confirma.
- En las sesiones reales no se produjo ninguna llamada mal escrita ni ninguna repetición: Qwen3.5-2B
  escribe bien su propio formato. Esos casos se comprueban con `test_bucle.py`.
