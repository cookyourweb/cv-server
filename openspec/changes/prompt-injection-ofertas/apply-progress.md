# apply-progress: prompt-injection-ofertas (PR1, tareas 1.0-1.10)

Estado: 1.0-1.9 hechas; 1.10 `[VERO]` pendiente (descripcion del PR, la redacta la duena). Sin commit, sin push.
Rama: `feature/prompt-injection-ofertas`. Modo: Strict TDD (RED visto antes de cada GREEN; MUT hecha en 1.3).

## Suite completa (`pytest -q`)
2677 passed, 5 skipped, 2 failed (1002 s). Los 2 fallos, `tests/test_yo_modos.py` (2 tests), salen con `OperationalError`
de la BD remota en el log (flakiness conocida). Pasan 19/19 en solitario CON mis cambios y 19/19 con ellos
guardados (stash), asi que no son de este cambio.

## Por tarea: ficheros y commit (un commit por unidad cuando Vero apruebe)
| Tarea | Ficheros / hunks | Commit |
|---|---|---|
| 1.0 + 1.1 | `tests/ofertas_hostiles.py` (nuevo); `seguridad_prompt.py` (nuevo, `normalizar`); `tests/test_seguridad_prompt.py` (seccion 1.1) | `feat(seguridad): normalizar texto de ofertas (NFKC y sin caracteres invisibles) porque el texto hostil se disfraza con unicode` |
| 1.2 | `seguridad_prompt.py` (`una_linea`); tests seccion 1.2 | `feat(seguridad): colapsar empresa, puesto y contacto a una línea para que no abran líneas de rol falsas` |
| 1.3 | `seguridad_prompt.py` (`neutralizar_etiqueta`); tests seccion 1.3 | `feat(seguridad): neutralizar etiquetas de cierre falsas sin borrar el texto` |
| 1.4 | `propuestas.py` (import `seguridad_prompt`, se va `_ETIQUETA_DEL_BLOQUE`, `construir_prompt` llama a `neutralizar_etiqueta`); tests seccion 1.4 | `refactor(propuestas): usar la neutralización compartida para no mantener dos copias de la regex` |
| 1.5 | `seguridad_prompt.py` (`MAX_*`, `OfertaEncuadrada`, `encuadrar_oferta`, `exceso_de_longitud`); tests seccion 1.5 | `feat(seguridad): encuadrar la oferta con topes de longitud porque la descripción de Notion no pasa por la frontera` |
| 1.6 | `server.py` (solo bloque OFERTA de `PROMPT_CV` y `PROMPT_CARTA`); `tests/test_oferta_en_prompt.py` (parte 1.6) | `feat(prompt): delimitar la oferta con oferta_datos y recordatorio para que el modelo la trate como dato` |
| 1.7 | `server.py` (import `encuadrar_oferta`; `generar_cv_core` y `generar_carta_core`: `.format` e `instr_saludo` con valores encuadrados); `tests/test_oferta_en_prompt.py` (parte 1.7) | `feat(seguridad): aplicar el encuadre en los núcleos de CV y carta para que FastAPI, Flask y MCP reciban la misma defensa` |
| 1.8 | `api.py` (`Field(max_length)` en `GenerarCVRequest`/`GenerarCartaRequest`, import de `MAX_*`); `server.py` (`exceso_de_longitud` en `generar_cv` y `generar_carta` Flask); `mcp_remoto/herramientas.py` (importa `MAX_*`, borra las suyas); `tests/test_topes_oferta.py` | `feat(api): rechazar campos de oferta sobre el tope (422/400) antes de llamar al modelo o gastar cuota` |
| 1.9 | verificacion, sin ficheros | (va con 1.8) |

Nota: los hunks de `server.py` de 1.6, 1.7 y 1.8 son tres bloques separados; si se quieren commits separados hay que
usar `git add -p`. Los tests de `test_oferta_en_prompt.py` tambien son dos bloques (1.6 / 1.7).

## Decisiones y desviaciones
- Valores saneados SOLO al prompt: Notion (`buscar_oferta_en_notion`, `guardar_link_cv_en_notion`) y el nombre de archivo
  de Drive reciben los originales (tests con espias).
- Preambulo SIN el canario `[ODX-CV-4172]`/`[ODX-CT-9035]`: es la tarea 3.2 (PR3). Aqui solo "OFERTA TARGET:" / "OFERTA:" + frase DATO.
- `exceso_de_longitud` tambien vigila `nombre_contacto` (alias que acepta la ruta Flask de la carta), con tope 200.
- Flask de la carta: el chequeo de tope va ANTES del de campos requeridos.
- Test de 1.4 usa `patch.object(seguridad_prompt, "neutralizar_etiqueta", wraps=...)`, por eso `propuestas` llama a
  `seguridad_prompt.neutralizar_etiqueta(...)` (modulo) y no a un nombre importado.
- Ningun test existente se toco. `test_prompt_cv.py`, `test_prompt_carta.py` y `test_propuestas.py` siguen en verde.
- R8/D15: el test de cuota ya pasaba en verde al escribirlo (el preambulo vino de 1.6 y `cuota.generar` ya usaba el prompt
  real); queda como test de fijacion.
- NF2: `seguridad_prompt.py` no tiene logs.
- Tamano: ~76 lineas de modulo + ~45 de cambios en codigo + ~490 de tests. Con tests supera 400 en este PR (riesgo
  anotado en tasks.md); el codigo de produccion queda en ~120.
