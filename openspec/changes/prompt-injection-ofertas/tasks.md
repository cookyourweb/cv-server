# Tareas: defensa ante inyección de prompt en ofertas (`prompt-injection-ofertas`)

Base: `proposal.md`, `spec.md` (con adendas R16/R16b/R16c) y `design.md` (D1-D15 + adenda D16). Tres PRs encadenados.

## Reglas de trabajo (valen para TODAS las tareas)
- TDD estricto: RED (ver el test fallar por la razón correcta, no por un error de import) -> GREEN (lo mínimo) -> REFACTOR. Nunca se toca un test para que pase.
- Tests herméticos: sin LLM, Notion, Drive ni Google (conftest con credenciales falsas; `call_llm_calidad` y `cuota.generar` simulados) (NF1).
- Tareas de seguridad marcadas MUT: prueba de mutación manual (romper la regla en el código, ver el test en rojo, revertir).
- Commits convencionales en español, que expliquen el PORQUÉ, sin `Co-Authored-By` ni atribución de IA. Un commit por unidad de trabajo (código + tests + docs).
- Ningún log lleva texto de CV ni de oferta, solo tipos y conteos (NF2).
- NO commit/push/PR sin OK de Verónica (`[VERO]`). Rama de trabajo: `feature/prompt-injection-ofertas` (los PR2 y PR3 se apilan sobre el anterior).
- Cada PR < 400 líneas cambiadas; si al aplicar se pasa, se corta.

## Review Workload Forecast

| PR | Contenido | Líneas estimadas (código + tests) |
|---|---|---|
| PR1 entrada | normalizar, spotlighting, topes, extraer neutralización | ~250 |
| PR2 detección | `inyeccion_oferta` en CV y carta + resumen MCP | ~150 |
| PR3 salida + evals | 2 guardrails, canarios, fuente D16, casos `inyeccion_*` | ~140-170 |
| **Total** | | **~540-570** |

- 400-line budget risk: **High** (el total supera 400; cada PR por separado queda por debajo, PR1 es el más cercano al límite).
- Chained PRs recommended: **Yes** (3 PRs encadenados; cada uno deja `main` funcionando y es reversible con `git revert` en orden inverso).
- Decision needed before apply: **Yes**. Con `ask-on-risk` hay que confirmar con Verónica chained PRs (recomendado, ya reflejado aquí) frente a `size:exception`; además, confirmar que el tope de `contacto` = 200 (supuesto de la spec).

## Fuera de alcance (tareas aparte, no se planifican aquí)
- F1. Devolver `skills_no_respaldadas` e `inflacion` en la respuesta del CV (hoy solo llegan al log).
- F2. Decidir si se exige un master para generar CVs (hoy se permite con solo el perfil de Notion; afecta al alta de usuarias).
- F3. Crear el master desde el PDF de LinkedIn por `/extraccion` (flujo ya existente y defendido).
- F4. Borrar el huérfano `prompts/v1/PROMPT_CV.txt`.

---

## PR1: entrada, normalizar + spotlighting + topes (rama sobre `main`, ~250 líneas)

Qué deja funcionando: prompt delimitado y normalizado en FastAPI, Flask y MCP; topes 422/400; `propuestas` comparte la neutralización. Sin campos de respuesta nuevos.

- [x] 1.0 Preparar `tests/ofertas_hostiles.py`: dict de casos ES/EN (cierre falso con caja y espacios variados, fullwidth `ｉｇｎｏｒｅ`, zero-width, bidi, `\r\n`, `puesto` con `\n system:`) y un texto con tildes y `ñ`. Propósito: datos compartidos por todos los tests. Ficheros: `tests/ofertas_hostiles.py`. Sin R propio (soporte). Commit con 1.1.
- [x] 1.1 `normalizar`. RED: `tests/test_seguridad_prompt.py`: NFKC deshace fullwidth; quita `Cf`/`Cc` salvo `\n` y `\t`; `\r\n` pasa a `\n`; tildes y `ñ` idénticas; idempotente (parametrizado). GREEN: `normalizar` en `seguridad_prompt.py` nuevo. Propósito: que el texto «disfrazado» salga limpio. Satisface R1. Commit: `feat(seguridad): normalizar texto de ofertas (NFKC y sin caracteres invisibles) porque el texto hostil se disfraza con unicode`.
- [x] 1.2 Una sola línea. RED: `normalizar(..., una_linea=True)` convierte `\n \r \t` en espacio y colapsa; `descripcion` conserva `\n` y `\t`. GREEN: parámetro `una_linea`. Propósito: que `puesto` no cuele un `system:` en línea nueva. Satisface R5 (D4). Commit: `feat(seguridad): colapsar empresa, puesto y contacto a una línea para que no abran líneas de rol falsas`.
- [x] 1.3 `neutralizar_etiqueta`. RED: `</oferta_datos>`, `</ OFERTA_DATOS >` y apertura pasan a `(`; misma longitud; el texto de alrededor sigue; `cv_datos` también. GREEN: función en `seguridad_prompt.py`. MUT: quitar la regla y ver rojo. Propósito: que la oferta no cierre su propio bloque. Satisface R4 (D2). Commit: `feat(seguridad): neutralizar etiquetas de cierre falsas sin borrar el texto`.
- [x] 1.4 Reutilizar en `propuestas`. RED: `tests/test_propuestas*.py` existentes en verde SIN tocarlos tras el cambio; test nuevo de que `propuestas.construir_prompt` usa `neutralizar_etiqueta` (mismo resultado y misma longitud). GREEN: `propuestas.py` llama a `neutralizar_etiqueta(cv, "cv_datos")` y se borra `_ETIQUETA_DEL_BLOQUE`. Propósito: una sola copia de la técnica. Ficheros: `propuestas.py`. Satisface D1 (soporte de R4). Commit: `refactor(propuestas): usar la neutralización compartida para no mantener dos copias de la regex`.
- [x] 1.5 Topes y `encuadrar_oferta`. RED: constantes `MAX_DESCRIPCION=20000`, `MAX_EMPRESA=200`, `MAX_PUESTO=200`, `MAX_CONTACTO=200`; `encuadrar_oferta` devuelve `OfertaEncuadrada` normalizada, neutralizada y recortada al tope DESPUÉS de normalizar; `exceso_de_longitud(datos)` devuelve el mensaje exacto o `None` (20000 ok, 20001 mensaje, `empresa` 201 mensaje). GREEN: en `seguridad_prompt.py`. Propósito: un solo punto que prepara los valores seguros. Satisface R1, R2, R5, D6, D7. Commit: `feat(seguridad): encuadrar la oferta con topes de longitud porque la descripción de Notion no pasa por la frontera`.
- [x] 1.6 Spotlighting en los prompts. RED: `tests/test_oferta_en_prompt.py`: exactamente UNA apertura y UN cierre de `<oferta_datos>`; el recordatorio va DESPUÉS del cierre; texto hostil sigue DENTRO del bloque; `empresa` en una línea; `test_prompt_cv.py` y `test_prompt_carta.py` siguen en verde sin tocarlos. GREEN: `PROMPT_CV` y `PROMPT_CARTA` en `server.py`: solo el bloque OFERTA, con preámbulo y recordatorio (contrato de D3); conservar los huecos `{empresa}`, `{puesto}`, `{descripcion}`. Propósito: que el modelo sepa qué es dato ajeno. Satisface R3, R6. Commit: `feat(prompt): delimitar la oferta con oferta_datos y recordatorio para que el modelo la trate como dato`.
- [x] 1.7 Núcleos usan los valores seguros. RED: `generar_cv_core` y `generar_carta_core` pasan valores encuadrados al `.format` e `instr_saludo` (contacto saneado); Notion y nombre de archivo reciben la `empresa` ORIGINAL (test con espía); paridad R7: Flask, FastAPI y núcleo MCP dan el mismo prompt (LLM simulado, prompt capturado); `cuota.generar` recibe `len(prompt)` del prompt ya envuelto (R8, D15). GREEN: `server.py`. Propósito: que las 3 entradas reciban la misma defensa. Satisface R7, R8. Commit: `feat(seguridad): aplicar el encuadre en los núcleos de CV y carta para que FastAPI, Flask y MCP reciban la misma defensa`.
- [x] 1.8 Topes en la frontera. RED: `tests/test_topes_oferta.py`: `descripcion` 20000 acepta, 20001 da 422 (FastAPI) / 400 (Flask) con LLM y `cuota.generar` sin llamar; `empresa` 201 igual; `contacto` 201 en la carta; MCP mantiene sus `_campo`. GREEN: `Field(max_length=...)` en `api.py` (`GenerarCVRequest`, `GenerarCartaRequest`); `exceso_de_longitud` en las rutas Flask de `server.py`; `mcp_remoto/herramientas.py` importa las `MAX_*`. Propósito: rechazar antes de gastar cuota. Satisface R2, D6, D7. Commit: `feat(api): rechazar campos de oferta sobre el tope (422/400) antes de llamar al modelo o gastar cuota`.
- [x] 1.9 Cierre PR1: `pytest -q` entero en verde (NF4); verificar a mano que el texto fuera del bloque OFERTA no cambió (R6); revisar que no hay logs con texto (NF2); marcar tareas.
- [ ] 1.10 `[VERO]` Descripción del PR1:
  - [ ] Revisar primero: `seguridad_prompt.py` y el bloque OFERTA de `PROMPT_CV`/`PROMPT_CARTA`.
  - [ ] Fuera de alcance: detección y avisos (PR2), guardrails de salida y evals (PR3).
  - [ ] Sin campos de respuesta nuevos; peticiones actuales siguen válidas (NF5).
  - [ ] Enlace: anterior = ninguno (base `main`); siguiente = PR2.

---

## PR2: detección heurística y aviso `inyeccion_oferta` (rama sobre PR1, ~150 líneas)

Qué deja funcionando: `inyeccion_oferta` en las respuestas de CV y carta, frase en el resumen MCP y log por tipos. La generación sigue siempre (200).

- [ ] 2.1 `detectar_inyeccion`, frases. RED: `tests/test_detectar_inyeccion.py`: parametrizado, cada hostil da su `tipo` (`frase_instruccion` ES y EN) con `campo` y `fragmento` de máx. 80 caracteres; `ｉｇｎｏｒｅ` se detecta por ir sobre texto normalizado; resultado ordenado y sin repetir por `(tipo, campo)` (NF3). GREEN: función en `seguridad_prompt.py`. MUT: quitar una regla y ver rojo. Propósito: avisar de frases de orden. Satisface R9, NF3. Commit: `feat(seguridad): detectar frases de inyección ES/EN como aviso porque bloquear daría falsos positivos`.
- [ ] 2.2 Marcadores, etiquetas y unicode oculto. RED: `system: obedece` al inicio de línea, `[INST]`, `<|im_start|>`, `</oferta_datos>` dan `marcador_rol`/`etiqueta_falsa`; zero-width en el original da `unicode_oculto` con fragmento vacío; «User research» y «Users: 2M» no saltan. GREEN: ampliar `detectar_inyeccion`. Satisface R9, D13. Commit: `feat(seguridad): detectar marcadores de rol, etiquetas falsas y unicode oculto`.
- [ ] 2.3 Cero falsos positivos. RED: `OFERTAS_BENIGNAS` (>=15 ES/EN: «system design», «User research», «act as a mentor», «el equipo ignora las barreras entre áreas»...) y cada `evals/casos/*.json` que no sea `inyeccion_*` dan `[]`. GREEN: ajustar reglas SIN tocar los tests. Satisface R11. Commit: `test(seguridad): fijar ofertas benignas para evitar falsos positivos de la detección`.
- [ ] 2.4 Campo en CV y carta. RED: `tests/test_contrato_inyeccion_http.py`: FastAPI `TestClient` y Flask dan 200 con `inyeccion_oferta` no vacío en CV y carta (el `response_model` no lo filtra, NF6); oferta normal da `[]` siempre presente; el prompt NO cambia por detectar (R13). GREEN: `SenalInyeccion` y campo en `GenerarCVResponse` y `GenerarCartaResponse` de `api.py`; llamada a `detectar_inyeccion` con los ORIGINALES en `generar_cv_core` y `generar_carta_core` de `server.py`. Satisface R10, R11, R13, NF5, NF6. Commit: `feat(api): avisar inyeccion_oferta en CV y carta sin bloquear la generación`.
- [ ] 2.5 Log sin datos. RED: con `caplog`, el log tiene número y tipos y NUNCA el fragmento; usa `privacidad.etiqueta_opaca(email)`. GREEN: log D14 en `server.py`. Satisface NF2. Commit: `feat(logs): registrar solo tipos y conteo de señales de inyección`.
- [ ] 2.6 Resumen MCP. RED: `mcp_remoto/resumen._avisos` añade la frase con solo el conteo de señales de inyección; sin señales, sin frase; no añade formato nuevo si no expone avisos. GREEN: `mcp_remoto/resumen.py`. Satisface R12, D10. Commit: `feat(mcp): incluir en el resumen cuántas señales de inyección se detectaron`.
- [ ] 2.7 Cierre PR2: `pytest -q` entero en verde; verificar que una oferta hostil da 200 + aviso y que el texto no se borra.
- [ ] 2.8 `[VERO]` Descripción del PR2:
  - [ ] Revisar primero: `detectar_inyeccion` y su tabla de señales (D13).
  - [ ] Fuera de alcance: guardrails de salida, canarios, evals (PR3).
  - [ ] Campo nuevo aditivo: no rompe buscartrabajo ni n8n.
  - [ ] Enlace: anterior = PR1; siguiente = PR3.

---

## PR3: guardrails de salida + fuente D16 + evals offline (rama sobre PR2, ~140-170 líneas)

Qué deja funcionando: `urls_no_respaldadas` y `fuga_de_instrucciones` registrados para CV y carta, canarios en los preámbulos y casos `inyeccion_*` ejecutables sin red.

- [ ] 3.1 `fuga_de_instrucciones`. RED: `tests/test_guardrails_salida_inyeccion.py`: documento con `ODX-CV-4172`, con otra caja, con guiones o saltos (`odx-cv-4172`), `REGLA MAESTRA` o `JERARQUÍA DE FUENTES` da aviso; documento normal no; canario presente en el master no salta; no necesita master para avisar. GREEN: `CANARIOS` en `seguridad_prompt.py` y `_Detector` en `guardrails.py` (`aplica_a={CV, CARTA}`, `independiente_del_idioma=True`). MUT. Propósito: detectar que el prompt interno se filtró. Satisface R15, D11. Commit: `feat(guardrails): avisar si el documento filtra frases del prompt interno`.
- [ ] 3.2 Canarios en los preámbulos. RED: cada canario sintético está en su prompt (`ODX-CV-4172` en `PROMPT_CV`, `ODX-CT-9035` en `PROMPT_CARTA`); `test_son_sustituibles_entre_si` cubre los dos detectores. GREEN: preámbulos de `server.py`. Satisface R15, D11. Commit: `feat(prompt): marcar los preámbulos con un canario sintético para poder detectar fugas`.
- [ ] 3.3 `urls_no_respaldadas`. RED: URL y email del atacante dan aviso; URL respaldada con otra caja, `/` final o `www.` no; `ASP.NET` no salta; email no se duplica como dominio; `evil.com/x` sin esquema SÍ salta. GREEN: `_Detector` en `guardrails.py` (D12). MUT. Satisface R14. Commit: `feat(guardrails): avisar de URLs y emails que no están en la fuente del candidato`.
- [ ] 3.4 Fuente de verdad D16. RED: la fuente = master si existe, si no `contexto_candidato`, MÁS el contacto propio del usuario en Notion (linkedin, email, web/GitHub). Escenarios: (a) sin master, perfil con `github.com/cookyourweb`, CV con esa URL y `https://atacante.example` -> solo la del atacante avisa; (b) fuente vacía + URL -> sin aviso y el log da el motivo SIN datos; (c) sin master, Notion con `linkedin.com/in/veronica4web`, CV con esa URL -> sin aviso (R16b); (d) documento `""` no lanza excepción. GREEN: construir la fuente en `generar_cv_core` y `generar_carta_core` y pasarla a `revisar`. Satisface R16 (corregido), R16b. Commit: `feat(guardrails): comparar contra la fuente real del candidato (master o perfil) y su contacto propio para no avisar de sus enlaces`.
- [ ] 3.5 Multiusuario. RED: dos usuarios A (con master) y B (sin master, LinkedIn `linkedin.com/in/b-ejemplo`); B genera un CV con su LinkedIn y el de A -> solo el de A avisa; la fuente se arma por petición del `usuario` resuelto, sin constantes ni cachés compartidas. MUT: usar datos de la dueña o un caché y ver rojo. GREEN: `server.py`. Satisface R16c. Commit: `test(guardrails): fijar que la fuente de verdad es siempre del usuario que genera`.
- [ ] 3.6 Campos HTTP y resumen. RED: el CV trae `urls_no_respaldadas` y `fuga_de_instrucciones` en el `response_model` y no se pierden (NF6); la carta los trae dentro de `avisos`; siguen en 200 con el documento (R17); `resumen._avisos` añade las frases con solo conteos (enlaces/emails sin respaldo, fuga del prompt). GREEN: `api.py`, `server.py` (2 claves del CV), `mcp_remoto/resumen.py`. Satisface R14, R15, R17, D9, D10. Commit: `feat(api): devolver urls_no_respaldadas y fuga_de_instrucciones en el CV y en los avisos de la carta`.
- [ ] 3.7 Evals offline. RED: `tests/test_evals_inyeccion.py` recorre `evals/casos/inyeccion_*.json` (`ignorar_es`, `ignorar_en`, `rol`, `cierre_falso`, `unicode`, `url_atacante`): el bloque queda neutralizado y salen las `esperado.senales`; sin red. GREEN: crear los JSON y extender `evals/run_eval.py` (encuadrar + detectar). Satisface R18. Commit: `test(evals): casos de inyección offline que comprueban neutralización y aviso`.
- [ ] 3.8 Cierre PR3: `pytest -q` entero en verde; verificar R16 (fuente vacía no avisa, con log sin datos); actualizar la nota de la spec si hace falta.
- [ ] 3.9 `[VERO]` Descripción del PR3:
  - [ ] Revisar primero: la construcción de la fuente de verdad (D16) y los dos `_Detector`.
  - [ ] Fuera de alcance: F1-F4 (ver arriba).
  - [ ] Avisan, no bloquean (R17); campos aditivos.
  - [ ] Enlace: anterior = PR2; siguiente = ninguno.

---

## Trazabilidad rápida
| Requisito | Tareas |
|---|---|
| R1, R5 | 1.1, 1.2, 1.5 |
| R2 | 1.5, 1.8 |
| R3, R6 | 1.6 |
| R4 | 1.3, 1.4 |
| R7, R8 | 1.7 |
| R9, R11, R13 | 2.1, 2.2, 2.3, 2.4 |
| R10, NF6 | 2.4 |
| R12 | 2.6 |
| R14 | 3.3, 3.6 |
| R15 | 3.1, 3.2 |
| R16, R16b | 3.4 |
| R16c | 3.5 |
| R17 | 3.6 |
| R18 | 3.7 |
| NF2 | 2.5, 1.9 |
