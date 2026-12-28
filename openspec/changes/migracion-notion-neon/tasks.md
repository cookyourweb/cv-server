# Tareas: migrar ofertas y candidaturas de Notion a Neon, ya multiusuaria (`migracion-notion-neon`)

Base: `spec.md` (R1-R42) y `design.md` (D1-D20, revisión 23-dic). Entrega en cadena de PRs, cada uno ≤400 líneas cambiadas, sin `size:exception`.

## Reglas comunes (TDD estricto, valen para todos los PR)

- Cada tarea que añade comportamiento empieza por el test: **ROJO** (el test falla por la razón correcta) → **VERDE** (código mínimo) → **REFACTOR**. Se anota en el commit del PR.
- **Mutación barata**: tras el verde, aplicar con un script la mutación indicada, mirar `git diff` y comprobar que al menos un test se pone rojo; revertir con `git checkout`. Si ningún test cae, el test no vale: se arregla antes de seguir.
- Suite hermética (R33): sin red, sin `.env.local`, doble de Notion que explota con `FUENTE_DATOS=postgres`. Tests de BD con `docker-compose.pruebas.yml`; los destructivos solo con `ALLOW_DESTRUCTIVE_DB_TESTS=1`.
- `pytest -q` completo en verde antes de cada commit. Commits convencionales, sin atribución de IA. No construir (`build`) tras los cambios.
- Logs y errores sin secretos ni descripciones completas (R34).
- **[VERO]** = necesita a Vero (secretos, variables de Render, publicar en n8n, Notion). La agente se detiene y espera.
- Rutas relativas a `cv-server/` salvo que se diga otra cosa.

## Mapa de PRs

| PR | Título | Depende de | Fase |
|---|---|---|---|
| F1-0 | Copias previas | — | previa |
| F1-1 | Spec + diseño + tareas | — | previa |
| F1-2 | Esquema `0011` | F1-0 | A |
| F1-2b | Esquema `0012` (lápida en `ofertas_notion`) | F1-2 | A |
| F1-3 | Catálogo y repositorios | F1-2 | A |
| F1-4 | Script de copia + simulacro | F1-3 | A |
| F1-5a | Puerto `fuente_datos` + usuarias | F1-3 | A |
| F1-5b | Búsqueda sobre catálogo, dedup, generación por oferta | F1-5a | A |
| F1-5c | Puntuación / encaje / resumen | F1-5b | A |
| F1-6a | Transiciones, resolución de id, acciones, salud | F1-5b | A |
| F1-6b | Rutas `/maquina` restantes + inventario de secretos | F1-6a | A |
| F1-7 | n8n sin Notion (repuntado, ANTES del corte) | F1-6b | A |
| F1-8a | API del panel: lectura | F1-5c, F1-6a | A |
| F1-8b | API del panel: editar, eliminar, restaurar | F1-8a | A |
| F1-9 | Runbook + `exportar_a_notion.py` | F1-4, F1-8b | A |
| F1-10 | Corte (ejecución) | F1-7 + 3 días, F1-9 | B |
| F1-11a | Limpieza tras 7 días | F1-10 + 7 días + OK | B |
| F1-11b | Borrado del cron de 15 min y del listado transversal | F1-11a (mismo plazo) | B |

**Paralelo**: tras F1-3, F1-4 y F1-5a van en paralelo (ficheros distintos). F1-8a puede ir en paralelo con F1-7 una vez fusionado F1-6a. **Secuenciales obligatorios**: F1-2 → F1-3; F1-5a → 5b → 5c; F1-6a → 6b → 7; F1-7 + 3 días antes del corte; F1-10 → 7 días → F1-11a/b.

---

## F1-0 [VERO] Copias previas

**Objetivo**: nada se toca en Neon sin red de seguridad. **Cubre**: R20b.

- [ ] 0.1 [VERO] `pg_dump` de Neon guardado fuera de la nube de Neon.
- [ ] 0.2 [VERO] Crear la rama de Neon `pre-0011`.
- [ ] 0.3 [VERO] Exportar la base de Notion (Ofertas, Usuarios) a un `.zip` local.
- [x] 0.4 La agente anota los recuentos (fichas por estado y por usuaria) en `docs/COPIAS-previas.md` (sin datos personales). Test: un test de documentación comprueba que el fichero existe y tiene la fecha y los tres recuentos (evita avanzar sin copias).
- [ ] 0.5 [VERO] Confirma por escrito «copias hechas». **Sin esto no se aplica `0011` en Neon** (R20b).

**Ficheros**: `docs/COPIAS-previas.md`. **~30 líneas.** **Verificar**: Vero confirma; recuentos anotados. **Vuelta atrás**: nada que revertir.

---

## F1-1 Spec + diseño + tareas

- [ ] 1.1 Fusionar `spec.md`, `design.md`, `tasks.md` (ya escritos) en `openspec/changes/migracion-notion-neon/`. **Sin código.** Verificar: revisión de Vero.

---

## F1-2 Esquema `0011_catalogo_y_capa_usuaria`

**Objetivo**: tablas nuevas, aditivas y reversibles. **Cubre**: R1-R6, R8 (esquema). **Depende de** F1-0 confirmado.

- [x] 2.1 **Test primero** (`tests/test_migracion_0011.py`, Postgres local): ida y vuelta 0010 → 0011 → 0010 deja intactas las tablas previas y borra las nuevas (R6). ROJO: no existe `0011`.
- [x] 2.2 Tests de restricciones, uno por requisito (R1-R5): misma `url_normalizada` → rechazo; `ofertas` sin columna `usuario_id`; `ofertas_usuaria` sin `usuario_id` → falla; par `(usuario, oferta)` repetido → falla; misma oferta para A y B = 1 oferta + 2 filas; candidatura de A con fila de B → rechazo (FK compuesta); estado `Enviado a empresa` aceptado; `intento_envio` con otro estado → violación de `CHECK`; `notion_page_id` repetido → rechazo.
- [x] 2.3 Test: `ofertas_embeddings` con `(oferta_id, modelo)` único y `huella`; mismo modelo + huella → no recalcular (R2).
- [x] 2.4 Test: `downgrade` se niega si `ofertas_usuaria` tiene filas de más de una usuaria.
- [x] 2.5 Escribir `migraciones/versions/0011_catalogo_y_capa_usuaria.py` con el DDL del diseño (sin el índice parcial por `Aprobado`, D20) → VERDE.
- [x] 2.6 Ampliar `tests/test_aislamiento_usuarias.py`: `TABLAS_SEMBRADAS` suma `ofertas_usuaria`, `candidaturas`, `documentos`, `eventos`, `huellas_eliminadas`; `ofertas_notion` a `FUERA_DE_ALCANCE` con test propio.
- [x] 2.7 **Mutación**: quitar `UNIQUE (id, usuario_id)` o la FK compuesta → un test cae.
- [x] 2.8 [VERO] Aplicar `0011` en Neon (tras 0.5) y comprobar `alembic current` = 0011. (Hecho 23-dic: «OK: 0011 aplicada».) ⚠ No repetir así: aplicarla a mano antes de desplegar el código tumbó el arranque; en producción migra el despliegue.

**Ficheros**: `migraciones/versions/0011_*.py`, `tests/test_migracion_0011.py`, `tests/test_aislamiento_usuarias.py`. **~220 líneas.** **Verificar**: `pytest -q`; `alembic upgrade head && alembic downgrade -1` en la base de pruebas. **Vuelta atrás**: `alembic downgrade 0010` (o rama `pre-0011`); es aditiva, nada existente depende de ella.

---

## F1-2b Esquema `0012_ofertas_notion_lapida` (arreglo de `0011`)

**Objetivo**: poder borrar una oferta copiada o su cuenta (D21). **Depende de** F1-2. **Antes de** la copia (F1-4 `--aplicar`) y del borrado desde el panel (F1-8b).

- [x] 2b.1 **Test primero** (`tests/test_migracion_0012.py`): sobre `0011`, borrar la fila personal enlazada o la cuenta falla por `ofertas_notion_check` (ROJO).
- [x] 2b.2 Migración `0012` → VERDE; ida y vuelta, y `downgrade` que se niega si hay lápidas.
- [x] 2b.3 **Mutación**: dejar el `CHECK` antiguo, o quitar la guarda del `downgrade` → tests en rojo.
- [x] 2b.4 [VERO] Aplicar `0012` en Neon y comprobar `alembic current` = 0012.

**Ficheros**: `migraciones/versions/0012_*.py`, `tests/test_migracion_0012.py`. **Vuelta atrás**: `alembic downgrade 0011_catalogo_y_capa_usuaria` (solo sin lápidas).

---

## F1-3 Catálogo y repositorios

**Objetivo**: acceso a datos con dueña obligatoria. **Cubre**: R7, R8, R9, R10 (parte repositorio), R36 (repositorio), D5, D14, D15.

- [x] 3.1 **Test primero** `normalizar_url` (parametrize): minúsculas, sin `www.`, sin fragmento ni parámetros de rastreo, query ordenada, sin barra final; sin URL → `sin-url:` + sha256 (D5). ROJO → VERDE en `catalogo_ofertas.py`.
- [x] 3.2 Test `CatalogoOfertas`: sin ningún método de listado (test de reflexión sobre métodos públicos); `obtener_o_crear(url)` devuelve una sola fila por URL normalizada.
- [x] 3.3 Test `RepositorioCandidaturas(conexion, usuario_id)`: construir sin `usuario_id` → `TypeError` (R7); aislamiento A/B byte a byte para `listar`, `leer`, `editar`, `eliminar`, `restaurar`; id de B desde A → mismo 404 que inexistente (R8); `UPDATE`/`DELETE` de A sobre B → 0 filas.
- [x] 3.4 Test: `eliminar` escribe `huellas_eliminadas`; `crear_fila` respeta huellas (no reimporta); `restaurar` recrea.
- [x] 3.5 Test del aviso `posible_duplicada` (en `avisos`): solo compara dentro de la misma usuaria (R10) — B no ve X de A.
- [x] 3.6 Test de concurrencia (dos conexiones): dos `transicion(id, desde=['En proceso'], a='Enviado a empresa')` simultáneas → **exactamente una gana** (D14/D15); `transicion` desde estado fuera de `desde` → `None` y 0 cambios.
- [x] 3.7 Implementar `repositorio_candidaturas.py` (`crear_fila`, `leer`, `listar`, `transicion`, `editar`, `eliminar`, `restaurar`, `registrar_candidatura`) → VERDE.
- [x] 3.8 Ampliar `tests/test_sql_con_dueno.py`: recorre las consultas SQL del repositorio y falla si una toca tablas personales sin `usuario_id` (R9).
- [x] 3.9 **Mutaciones**: quitar `usuario_id = :u`; quitar `estado = ANY(:desde)`; quitar el JOIN con la capa personal → cada una pone al menos un test en rojo.

**Ficheros**: `catalogo_ofertas.py`, `repositorio_candidaturas.py`, `tests/test_repositorio_candidaturas.py`, `tests/test_sql_con_dueno.py`. **~380 líneas** (en el límite; si pasa de 400, mover 3.4 a F1-8b). **Verificar**: `pytest -q` con Postgres local. **Vuelta atrás**: revertir el PR; nadie lo usa aún.

---

## F1-4 Script de copia `migrar_notion.py` + simulacro

**Objetivo**: copia idempotente de solo lectura. **Cubre**: R11-R16. Paralelo con F1-5a.

- [x] 4.1 Fixtures herméticas `tests/fixtures/notion/*.json`: ficha normal, sin relación, con dos usuarias, misma URL repetida, `Enviado a empresa` con `Fecha Envio Empresa`, estado desconocido (`Oferta recibida`), usuaria sin cuenta.
- [x] 4.2 **Test primero** `traducir_ficha(pagina, mapa_usuarias, veronica_id) -> FilasFicha` (puro, parametrize): 1 `ofertas` por URL; 1 fila personal por usuaria; sin usuaria → Vero; dos usuarias → dos filas con su Estado/notas; cada ficha deja `notion_page_id` (R13); `Enviado a empresa` → `intento_envio = NULL`.
- [x] 4.3 Tests de reglas de parada: usuaria sin cuenta → código ≠ 0 y 0 filas (R14); estado desconocido → parada con la lista (D8); `--simulacro` contra URL de producción → se niega (R12).
- [x] 4.4 Tests de integración: dos ejecuciones = mismas filas (R11); el simulacro no deja filas (ROLLBACK); doble de Notion que explota ante cualquier escritura → termina bien (R11); doble de embeddings que explota → termina bien y los vectores coinciden (R16).
- [x] 4.5 Test del recuento (R15): desfase de una fila → falla indicando estado y usuaria; fichas repetidas se fusionan y se informan (D18).
- [x] 4.6 Implementar `scripts/migrar_notion.py` con los 7 upserts en orden del diseño → VERDE.
- [x] 4.7 Test: fallo en la copia no incluye cadena de conexión ni token (R34).
- [x] 4.8 **Mutación**: recuento sin desglose por usuaria → un test cae.
- [x] 4.10 **Corrección**: una segunda ejecución recreaba la fila eliminada en el panel. Con huella `(usuaria, url)` o lápida de la página (D21) se omiten fila, candidatura, documentos y eventos, no entran en el recuento y el informe los cuenta en `omitidas` («skipped: deleted by the user»). Tests puro y de BD; mutaciones en rojo.
- [x] 4.9 [VERO] Dar el token de **solo lectura** de Notion (local, nunca en el repo) y la ruta de `eliminadas.json`; la agente ejecuta el simulacro sobre una rama nueva de Neon y revisan el informe juntos (cuántas fichas con varias usuarias/ambiguas, si aparece `Oferta recibida`: preguntas abiertas del diseño).

**Bloqueo antes de `--aplicar` (hallado en F1-4)**: en `0011`, el `ON DELETE SET NULL` de `ofertas_notion` viola su propio `CHECK ((oferta_usuaria_id IS NULL) = ambigua)`; borrar una fila personal copiada (o la cuenta) falla. Hay que corregirlo con una migración nueva antes del corte. **Resuelto** con `0012` (F1-2b).

**Ficheros**: `scripts/migrar_notion.py`, `tests/fixtures/notion/*.json`, `tests/test_migrar_notion.py`. **~390 líneas** (fixtures aparte no cuentan como lógica). **Verificar**: `pytest -q`; simulacro con código 0 e informe revisado. **Vuelta atrás**: revertir; solo escribe en ramas de simulacro.

---

## F1-5a Puerto `fuente_datos` + usuarias

**Objetivo**: un solo punto que decide Notion o Postgres. **Cubre**: R17 (usuarias), D1. Paralelo con F1-4.

- [x] 5a.1 **Test primero** `fuente()`: lee `FUENTE_DATOS` en **cada llamada** (cambiar la variable entre dos llamadas cambia el adaptador); valor desconocido → excepción con mensaje claro, sin valor por defecto (R17).
- [x] 5a.2 Test: con `FUENTE_DATOS=postgres` un doble de `notion` que explota nunca se dispara en `perfil_por_email` y `activas`; alta de usuaria sin Notion.
- [x] 5a.3 Test: error `sin_perfil_notion` pasa a `sin_perfil` (MCP, `server.py`).
- [x] 5a.4 Implementar `fuente_datos.py` (Protocols), `fuente_notion.py` (envoltorio de `notion.py`), `fuente_postgres.py` (usuarias); repuntar `server.py:553-563,942,1332,1810`, `api.py:290`, `mcp_remoto/*` → VERDE.
- [x] 5a.5 **Mutación**: leer `FUENTE_DATOS` al importar → un test cae.
- [x] 5a.6 Test: `/health` devuelve `fuente_datos` (D12).

**Ficheros**: ver Ficheros F1-5a del diseño. **~300 líneas.** **Verificar**: `pytest -q`; con `FUENTE_DATOS=notion` el comportamiento actual no cambia (tests existentes verdes). **Vuelta atrás**: revertir; el valor por defecto de Render sigue siendo `notion`.

**Hecho (25-dic)**. Notas (detalle en D23):
- «Sin valor por defecto» vale para un valor **desconocido** (el arranque falla); vacía o sin definir sigue siendo `notion`.
- `fuente()` devuelve `Fuente(usuarias=...)`; `ofertas` se añade en F1-5b.
- `rutas_encaje.py`, `encaje_core.py` y `puntuacion.py` siguen en Notion hasta F1-5c.
- **Resuelto en F1-9b (D35)**: Neon no guardaba `cv_master_url` (Drive), teléfono, LinkedIn, `email_cv` ni el texto de perfil.

---

## F1-5b Búsqueda sobre catálogo, dedup y generación por oferta

**Objetivo**: ofertas en catálogo + capa personal; sin duplicados entre días. **Cubre**: R10, R18, R19 (embedding una vez), R41, R42.

- [x] 5b.1 **Tests primero** (parametrize): URL ya en `ofertas` encontrada por otra usuaria → no se descarga, solo se crea su fila personal (R18); misma URL al día siguiente → 0 filas nuevas y no sale en `ofertas_nuevas` (R41); URL conocida por otra usuaria → «nueva» para esta.
- [x] 5b.2 Tests de embeddings: URL conocida con huella igual → doble de embeddings sin llamadas (R19); mismo oferta para A y B → una sola llamada de embedding y dos filas; descripción cambiada → recalcula solo ese vector.
- [x] 5b.3 Tests `/generar-cv` y `/generar-carta`: con `oferta_id` de B y un cuerpo con otro email → perfil de B; sin `oferta_id` y 2+ usuarias → 422 (R42); `guardar_link_cv` por id, nunca por empresa + puesto.
- [x] 5b.4 Implementar `crear_para_usuaria -> (id, nueva)` en `fuente_postgres.py`; `api.py:376-447` devuelve `ofertas_nuevas[]`; `notion.py:385` por id → VERDE.
- [x] 5b.5 Test: con el adaptador de Notion se acepta el comportamiento actual (D18); documentado en el test.
- [x] 5b.6 **Mutaciones**: volver a buscar por empresa + puesto; quitar el JOIN de `posible_duplicada` → tests en rojo.

**Ficheros**: `fuente_postgres.py` (ofertas), `api.py`, `notion.py`, rutas de generación. **~350 líneas.** **Verificar**: `pytest -q`. **Vuelta atrás**: revertir; con `FUENTE_DATOS=notion` no cambia nada salvo `oferta_id` opcional.

**Hecho (25-dic)**, en tres PR encadenados (búsqueda; oferta por id en los adaptadores; rutas). Notas (detalle en D24):
- 5b.1 «no se descarga» se cumple por construcción: las fuentes devuelven la oferta entera, no hay descarga por oferta. El ranking no excluye las ya conocidas: un día puede traer 0 nuevas.
- 5b.3 el 422 solo rige con `postgres`; con `notion` nada cambia para el n8n publicado.
- El adaptador de Notion de las acciones `/maquina` (6a.6) se hizo en F1-6b (D26).
- Fuera de alcance: `/crear-oferta` y las rutas Flask de `server.py` no pasan por el puerto de ofertas.

---

## F1-5c Puntuación, encaje y resumen

**Cubre**: R19 (puntuación/encaje/resumen).

- [x] 5c.1 **Tests primero**: perfil y ofertas embebidos por separado; coseno con vectores guardados; encaje distinto por usuaria sobre la misma oferta; `mas_parecida` hace JOIN a la capa personal.
- [x] 5c.2 Implementar en `puntuacion.py`, `vectores.py`, `encaje_core.py`, `rutas_encaje.py`, `notion_resumen.py` (detrás del puerto) → VERDE.
- [x] 5c.3 **Mutación**: quitar el JOIN de `mas_parecida` → test rojo.

**Ficheros**: los del diseño (F1-5c). **~250 líneas.** **Verificar**: `pytest -q`. **Vuelta atrás**: revertir.

**Hecho (25-dic)**, en cuatro PR encadenados (puerto y Notion; puntuación en Postgres; encaje; resumen). Notas (detalle en D25):
- `vectores.py` no cambia: sigue siendo el almacén de la vía Notion (`embeddings_oferta`). Postgres usa `ofertas_embeddings`, y el JOIN de 5c.3 está en `RepositorioCandidaturas.mas_parecida`.
- Con `notion` el lote de embeddings (perfil + ofertas en una llamada) no cambia; la separación rige en `postgres`.
- `/resumen-pendientes` gana `email` opcional, obligatorio en `postgres` con 2+ cuentas.
- **Resuelto en F1-9b (D35)**: Neon no guardaba el texto de perfil ni `Evitar`; en `postgres` se puntúa con rol + stack y sin anti-perfil.

---

## F1-6a Transiciones, resolución de id, acciones y salud

**Objetivo**: núcleo atómico de la API de máquina. **Cubre**: R20, R22, R36, R37, R39 (salud), parte de R21/R23.

**Desviación (25-dic)**: se hace antes que F1-5a/b/c, en dos PR encadenados (tabla + acciones Postgres; rutas + salud). Queda pendiente, atado a F1-5a (`TODO(F1-5a)`):
- **Adaptador de Notion de 6a.6 hecho en F1-6b** (D26): las rutas `/maquina` de ofertas funcionan con `notion` y `postgres` a través del puerto, sin 501.
- `fuente_datos.py` es solo `actual()` (vacía = `notion`); puertos, adaptadores y `/health` siguen en F1-5a.
- `/maquina/salud` sí cubre los dos almacenes (Notion: consulta de 1 página).
- Rutas añadidas con `registrar(app, ...)` y la clave en cada ruta, no con `APIRouter` + `include_router` (FastAPI de CI no las lista en `app.routes`; mismo patrón que F1-8a).

- [x] 6a.1 **Test primero** de la tabla de transiciones con `parametrize` (cada acción × cada estado → 200/409): `aprobar` (Pendiente, Aprobado → En proceso), `descartar` (Pendiente), `bloquear-envio`, `revertir-envio` (D14).
- [x] 6a.2 Tests `bloquear-envio`: precondiciones (email de empresa válido con `correcciones`, carta con texto, CV `https://`) → si faltan, 409 con motivo y sin marcar; dos veces → 1 éxito + 409 (R37); `revertir-envio` con `intento` distinto → 409 y sin cambios; con el correcto → `En proceso` e `intento_envio` NULL.
- [x] 6a.3 Tests `resolver_id_maquina`: uuid o id de Notion (32 hex con o sin guiones) → dueña; ajeno = inexistente = el mismo 404 (R22); ficha ambigua → 409 `ambigua` sin escribir (R20); estado libre enviado por la API → rechazado.
- [x] 6a.4 Tests `GET /maquina/salud`: 200 con `fuente_datos`; almacén caído → 503; con Postgres indica `postgres` (R39).
- [x] 6a.5 Test: GET de confirmación (`GET /maquina/ofertas/{id}`) no cambia nada en BD (R20); mismo enlace usado dos veces no duplica efectos.
- [x] 6a.6 Implementar `transiciones.py`, `rutas_maquina.py` (router con `dependencies=[requiere_clave_maquina]`: sin clave → 401, JWT o token MCP → 401), `include_router` en `api.py`; adaptador de Notion con «leer y luego PATCH» solo en Fase A (R36) → VERDE.
- [x] 6a.7 Test: 5xx devuelve `detail` genérico sin texto crudo (D17/R40).
- [x] 6a.8 **Mutaciones**: saltarse `resolver_id_maquina`; revertir sin comprobar `intento`; quitar `estado = ANY(:desde)` → test rojo cada una.

**Ficheros**: `transiciones.py`, `rutas_maquina.py`, `api.py`. **~380 líneas.** **Verificar**: `pytest -q`; humo en Render con `FUENTE_DATOS=notion`: `/maquina/salud` responde `notion`. **Vuelta atrás**: revertir; n8n aún no usa las rutas.

---

## F1-6b Rutas restantes, listado de la Fase A e inventario de secretos

**Cubre**: R21 (rutas), R23, R38, R39.

- [x] 6b.1 **Tests primero**: `GET /maquina/usuarias/activas` → `[{usuario_id, email}]`; `PUT /maquina/ofertas/{id}/documentos` → 204 idempotente (upsert por `(candidatura_id, tipo)`, crea la candidatura con `fecha_envio`); `GET /maquina/ofertas?estado=Aprobado&limite=25` → solo `{id, usuario_id}`.
- [x] 6b.2 Marcar en el código y en `test_sql_con_dueno.EXCEPCIONES` el listado y `por_estado` como **temporales de Fase A (D20)** con un comentario «se borra en F1-11b».
- [x] 6b.3 Test: con `FUENTE_DATOS=postgres`, la API no importa ni llama a `notion.py` para escribir (R23; doble que explota).
- [x] 6b.4 **Test de inventario** (`tests/test_inventario_secretos.py`): cada secreto de `.env.example` aparece en `docs/SECRETOS.md`; `DATABASE_URL` no aparece en la configuración de n8n (R38).
- [x] 6b.5 Escribir `docs/SECRETOS.md` (sin valores: secreto, consumidores, checklist de rotación de 5 pasos) → VERDE.
- [x] 6b.6 **Mutación**: quitar un secreto de `SECRETOS.md` → test rojo.

**Ficheros**: `rutas_maquina.py`, `docs/SECRETOS.md`, `tests/test_inventario_secretos.py`, `tests/test_sql_con_dueno.py`. **~300 líneas.** **Verificar**: `pytest -q`; humo en producción de las rutas con la clave de máquina. **Vuelta atrás**: revertir.

**Hecho (25-dic)**, en cuatro PR encadenados (acciones en Notion; rutas; `/crear-oferta`; inventario). Notas (detalle en D26 y D27):
- **Falta para F1-7**: la respuesta de `/maquina/ofertas/{id}` no trae el email de la usuaria (solo `emailEnviado`), que n8n usa hoy como `replyTo` y destinataria.
- El humo en producción de las rutas con la clave de máquina queda para después del despliegue.

---

## F1-7 n8n sin Notion (Fase A, ANTES del corte)

**Objetivo**: n8n solo habla con cv-server; sigue con `FUENTE_DATOS=notion`. **Cubre**: R24, R40. Parte de `main` con #14-#16 ya fusionados. Repo `buscartrabajo/`.

- [x] 7.1 **Test estructural primero** (`npm test`): 0 nodos de tipo Notion, 0 URLs `api.notion.com`, 0 credenciales `notionApi`, todo HTTP con la credencial «cv-server clave de maquina»; cada HTTP de un botón tiene rama de error → página genérica → Stop and Error; 409 → página normal y sin alerta. ROJO: hay 16 nodos de Notion.
- [x] 7.2 Tests de los nodos `code-decidir-*.js`: pasan a solo redactar la página desde 200/409 (la decisión vive en cv-server).
- [x] 7.3 Repuntar según el mapa del diseño: búsqueda 9:00 (`salud` → `usuarias/activas` → `buscar-para-usuaria`), Aprobar POST, Descartar POST, Mandar GET/POST (`bloquear-envio` → Brevo → `revertir-envio {intento}` → Stop), borrar «Crear Oferta».
- [x] 7.4 **El cron de 15 min «Revisar Aprobadas» se mantiene**: `salud` → `GET /maquina/ofertas?estado=Aprobado` → misma rama que Aprobar POST. Marcado como temporal (D20). Test: el cron empieza por `salud`.
- [x] 7.5 Actualizar `credenciales/n8n.json` y el inventario (`SECRETOS.md`) en este PR (R38).
- [x] 7.6 **Mutaciones**: dejar un nodo de Notion; quitar un Stop → test rojo.
- [ ] 7.7 [VERO] Guardar copia del workflow actual en `workflows/PROD/backups`, publicar el nuevo en n8n.
- [ ] 7.8 [VERO] Humo con fichas reales: Aprobar, Descartar, Mandar (GET y POST), búsqueda de las 9:00 y el cron.
- [ ] 7.9 [VERO] Tras ≥3 días sin incidencias: borrar la credencial «Notion account 5» de n8n y actualizar el inventario.

**Ficheros**: `workflows/PROD/workflow.json`, `nodes/*.js`, `credenciales/n8n.json`, test estructural. **~350 líneas de código** (el JSON generado es mayor; se revisa por nodos). **Verificar**: `npm test`; humo manual. **Vuelta atrás**: reimportar el backup del workflow (el cv-server sigue sirviendo ambas rutas).

**Hecho (25-dic)**: 7.1-7.6 en buscartrabajo (tres PR encadenados sobre `develop`: búsqueda; Aprobar, Descartar y cron; Mandar) y un PR de cv-server (D28, D29) que se fusiona y despliega ANTES de importar. El workflow no se ha importado ni publicado. Notas: D28-D32.

---

## F1-8a API del panel: lectura

**Cubre**: R25 (lectura), R8.

**Desviación (25-dic, aprobada)**: se hace antes que F1-5c y F1-6a. Leer solo necesita el repositorio de F1-3 y el JWT; 5x y 6x siguen pendientes. 2b.4: `0012` aplicada el 24-dic con el despliegue de Render. 4.9: copia aplicada en producción el 25-dic.

- [x] 8a.1 **Tests primero**: `GET /candidaturas`, `GET /candidaturas/eliminadas`, `GET /opciones` con JWT de Google: devuelven solo lo de la usuaria; un JWT de A nunca ve filas de B; sin JWT → 401.
- [x] 8a.2 Implementar `rutas_ofertas.py` (lectura), con el contrato de `puente.py:8-12` → VERDE.
- [x] 8a.3 Panel (`panel-empleo/`): tests de Angular para el servicio que lee por API (sin `desde-notion.ts` para lectura).
- [x] 8a.4 **Mutación**: quitar `usuario_id` en `listar` → test rojo.

**Ficheros**: `rutas_ofertas.py`, `panel-empleo/.../ofertas/*`. **~300 líneas.** **Verificar**: `pytest -q`, tests de Angular, vista del panel con datos de prueba. **Vuelta atrás**: revertir; el panel antiguo sigue.

---

## F1-8b API del panel: editar, eliminar, restaurar

**Cubre**: R25 (escritura), R36 (panel usa la misma tabla de transiciones).

- [x] 8b.1 **Tests primero**: `PATCH /candidaturas/{id}` (lista blanca de campos, `correcciones`); cambiar estado usa la tabla de transiciones; `POST /candidaturas/eliminar` inserta en `huellas_eliminadas`; `restaurar` recrea; id ajeno → mismo 404.
- [x] 8b.2 Implementar → VERDE; panel Angular edita/elimina/restaura por API y se borra `desde-notion.ts`, `puente.py`, `/local/acciones.json`.
- [x] 8b.3 **Mutación**: PATCH sin comprobar dueña → test rojo.

**Ficheros**: `rutas_ofertas.py`, `panel-empleo/.../ofertas/*`. **~300 líneas.** **Verificar**: tests; humo del panel. **Vuelta atrás**: revertir.

**Hecho (27-dic)**, en tres PR: cv-server `PATCH`, cv-server eliminar/restaurar (apilado) y panel-empleo #9 (borrador: se fusiona en el corte, F1-10).
- **No se borra nada**: `desde-notion.ts` lo usa `RepositorioApi`; `puente.py` y `/local/acciones.json` siguen en desarrollo mientras manda Notion. Quitarlos queda para después del corte.
- El panel solo cambia el estado con `aprobar` y `descartar`; cualquier otro cambio (y deshacerlo) → 409. Marcar estados a mano se decidió después: F1-8c.
- Eliminar guarda en la huella la candidatura, documentos, eventos y páginas de Notion; restaurar los recupera. Las huellas importadas de Notion no se pueden restaurar (404).

---

## F1-8c Estado a mano y deshacer

**Cubre**: R43. **Decisión de Vero (27-dic)**: «sí, tiene que poder hacerse a mano también».

- [x] 8c.1 **Tests primero**: cada estado a mano, fechas, deshacer, no reabrir lo enviado, id ajeno → mismo 404.
- [x] 8c.2 Implementar (`ESTADOS_MANUALES`, historial en `correcciones`, `POST /candidaturas/{id}/deshacer-estado`) → VERDE.
- [x] 8c.3 Panel: «Deshacer» llama a `deshacer-estado` en lugar de mandar el estado anterior.
- [x] 8c.4 **Mutaciones**: sin guarda de reenvío, cerrojo tomado a mano, sin filtro de dueña → tests rojos.
- [x] 8c.5 **Tests primero** (D34): `fechaEnvio`, `encaje`, `avisos`, `idioma` y `fuente` editables; lo escrito a mano sobrevive al deshacer y el evento no se toca.
- [x] 8c.6 Implementar → VERDE. **Mutaciones**: evento por delante de su fecha, sin `_hacer_suya`, fecha sin validar, encaje 0, sin filtro de dueña → tests rojos.
- [ ] 8c.7 Panel (panel-empleo #9): editar esos campos.
- [x] 8c.8 F1-9: la exportación a Notion aplica `correcciones` (incluida `_fecha_envio`). Hecho en
  #113, que se fusiona antes del corte; `fuente` no tiene propiedad en Notion y solo se informa.

---

## F1-9 Runbook y exportación de vuelta atrás

**Cubre**: R26, R27, R28.

- [x] 9.1 **Test primero** del exportador con un Notion falso: solo filas de Vero con `actualizado_en > --corte`; `PATCH` si hay mapeo, crea si no; dos ejecuciones no duplican; `--simulacro` no escribe; nunca exporta filas de otra usuaria (R27).
- [x] 9.2 Implementar `scripts/exportar_a_notion.py` → VERDE. **Mutación**: exportar filas de otra usuaria → test rojo.
- [x] 9.3 Test de documentación: el runbook contiene los 8 pasos en orden, cada uno con su comprobación y acción si falla, y **ningún paso importa o edita un workflow de n8n** (R26).
- [x] 9.4 Escribir `docs/RUNBOOK-corte-notion.md` (tabla Fase B del diseño; vuelta atrás: variable + token + exportador, sin tocar n8n; paso 8 incluye «el cron de 15 min queda ocioso hasta F1-11b»).
- [ ] 9.5 [VERO] Ensayo completo del runbook sobre una rama de Neon, incluida la vuelta atrás.

**Ficheros**: `scripts/exportar_a_notion.py`, `docs/RUNBOOK-corte-notion.md`, tests. **~300 líneas.** **Verificar**: `pytest -q`; ensayo. **Vuelta atrás**: revertir.

---

## F1-9b Perfil de las usuarias en Neon (bloqueo de F1-10, D35)

**Bloquea F1-10**: sin esto, con `postgres` los CV salen sin teléfono, LinkedIn, `email_cv` ni
master de Drive, la búsqueda sin `perfil` y el encaje sin anti-perfil.

- [x] 9b.1 Tests primero (CI en rojo): migración, paridad de adaptadores, copia y `/cuenta/ficha`.
- [x] 9b.2 Migración `0013_ficha_usuaria`, adaptador, copia (`--solo-perfiles`) y API; mutaciones.
- [x] 9b.3 [VERO] En una rama de Neon: `0013` y simulacro (`ensayo-perfil.py`, 27-dic). Runbook, «Perfil de las usuarias».
- [x] 9b.4 [VERO] Producción: desplegar `main` (el arranque aplica `0013`; nunca `alembic` a mano) y después `aplicar-perfil.py` (28-dic).
- [ ] 9b.5 panel-empleo: pantalla para `GET`/`PATCH /cuenta/ficha` (sin ella solo se edita por API).
- [x] 9b.6 «Evitar» solo puntúa (D36): fuera el filtro por subcadena, guía en el prompt del ranking y `evitar` como texto en `/cuenta/ficha`. Tests primero; mutaciones.
- [x] 9b.7 `buscartrabajo` (n8n): verificado 28-dic: el workflow publicado no descarta por evitar; la frase solo está en exports viejos de noviembre.
- [x] 9b.8 «Modalidad» con ciudad (28-dic, tras la copia real): «Híbrido Madrid» y «Híbrido BCN» se perdían. Se separan en `modalidad` + `ciudades_hibrido` (BCN → Barcelona) en los dos adaptadores y en la copia; el aviso «ubicacion» acepta un híbrido en esas ciudades; `sin_reconocer` nombra el campo (una ciudad presencial no tiene columna). Tests primero; mutaciones.
- [x] 9b.9 [VERO] Tras 9b.8: repetida la copia del perfil (`aplicar-perfil.py`, 28-dic). Se repite otra vez justo antes del corte y nunca después.
- [x] 9b.10 API de «Mi perfil» (28-dic): `stack` tal como se escribe, opcionales que se conservan al omitirlos, 503 con la base caída y `puede_enlazar_drive`. Tests primero; mutaciones.
- [x] 9b.11 `POST /extraccion` con la clave propia de cada usuaria (D38), migración 0014. Tests primero; mutaciones.
- [x] 9b.10 `POST /extraccion` sin CV subido lee su master de Drive (D37), solo para cuentas que pueden enlazar Drive. Tests primero; mutaciones.
- [x] 9b.12 Consentimiento v3 en el servidor (D39). Tests primero.
- [ ] 9b.13 [VERO] Día del corte: fusionar y desplegar a la vez el v3 del servidor y el del panel; después, aceptar de nuevo los dos consentimientos antes de generar o subir CV.

---

## F1-10 [VERO] Corte (ejecución de la Fase B, un domingo por la tarde)

**Cubre**: R29, R30, R31, R35. Precondiciones: F1-7 ≥3 días sin incidencias, F1-9 fusionado, simulacro limpio en T-1.

- [ ] 10.1 [VERO] T-7: `pg_dump` + rama `pre-0011`; `alembic_version` igual al head de `main` (solo lectura). T-1: simulacro sobre rama nueva, código 0 e informe revisado juntos.
- [ ] 10.2 [VERO] Pausar el workflow de n8n (sin ejecuciones en curso); rama `pre-corte` + exportación de Notion.
- [ ] 10.3 La agente repite la copia de perfiles (`--solo-perfiles`) y ejecuta `migrar_notion.py --aplicar`. Código ≠ 0 → `TRUNCATE` de las tablas nuevas, reanudar n8n, **fin** (R29: `FUENTE_DATOS` no cambia).
- [ ] 10.4 [VERO]+agente: 10 fichas al azar, campo a campo.
- [ ] 10.5 [VERO] Render: `FUENTE_DATOS=postgres`, quitar `NOTION_TOKEN`, redeploy. `/maquina/salud` → `postgres`. Apuntar la hora (corte para el exportador).
- [ ] 10.6 [VERO] Notion: la integración queda en «Read content»; un `PATCH` de prueba → 403 (R30). Token de escritura al gestor de contraseñas 7 días.
- [ ] 10.7 [VERO]+agente: humo (R35): enlace viejo de Aprobar (GET sin efecto, POST con efecto); doble POST de Mandar = 1 envío; panel solo con lo suyo; URL conocida no se vuelve a descargar ni embeber. Cualquier fallo → vuelta atrás.
- [ ] 10.8 [VERO] Reanudar n8n. El run de las 9:00 del día siguiente crea filas en Postgres y no repite ofertas (R41). El cron de 15 min sigue publicado pero ocioso (listado vacío).
- [ ] 10.9 [VERO] Sin altas de invitadas hasta confirmar H2 (R31).

**Ficheros**: ninguno de código. **~0 líneas.** **Vuelta atrás (7 días)**: `FUENTE_DATOS=notion` + token en Render + `exportar_a_notion.py --corte <hora>`. n8n no se toca.

---

## F1-11a Limpieza tras 7 días [VERO: OK]

**Objetivo**: Notion deja de usarse del todo; todo vive solo en Neon. **Cubre**: R32. **No se fusiona antes de 7 días desde F1-10 y sin OK de Vero.**

- [ ] 11a.1 **Tests primero**: ningún módulo contiene escrituras a Notion (test textual); no existe `FUENTE_DATOS` ni `fuente_notion.py`; `0014` borra `embeddings_oferta` (ida y vuelta).
- [ ] 11a.2 Borrar `fuente_notion.py`, escrituras de `notion.py`, `FUENTE_DATOS` (queda solo Postgres), migración `0014` → VERDE; `ofertas_notion` se conserva hasta H2 + 30 días.
- [ ] 11a.3 [VERO] Revocar el token de escritura (gestor) y el de lectura; actualizar `SECRETOS.md` (columna «Tras F1-11»). Verificar `/maquina/salud` y `/health`.

**Ficheros**: ver «Ficheros» del diseño (F1-11a). **~400 líneas, casi todo borrado.** **Verificar**: `pytest -q`; humo completo. **Vuelta atrás**: revertir el PR (tokens revocados no vuelven: por eso va tras los 7 días y con OK).

---

## F1-11b Borrado del cron de 15 min y del listado transversal (D20)

**Objetivo**: tras el corte, aprobar es siempre una acción con nombre y dispara la generación; el cron deja de existir. **Cubre**: R21 (excepción fuera), R32, R36, R39. **Mismo plazo que F1-11a** (después de la ventana de 7 días: antes, la vuelta atrás a Notion necesita el cron para el Aprobado a mano).

- [ ] 11b.1 **Tests primero**: `GET /maquina/ofertas?estado=` → 404; `FuenteOfertas` sin `por_estado`; `test_sql_con_dueno.EXCEPCIONES` contiene solo la resolución de id a dueña; test estructural del workflow: ningún disparador programado salvo el de las 9:00; `aprobar` 200 → rama de generación de CV y carta (sin cron).
- [ ] 11b.2 Borrar la ruta, `por_estado`, la excepción, el índice parcial por `Aprobado` si existiera (la `0011` ya no lo crea) y la rama del cron en `workflow.json` → VERDE.
- [ ] 11b.3 Actualizar `credenciales/n8n.json`/`SECRETOS.md` si el cron usaba algo propio.
- [ ] 11b.4 **Mutación**: re-añadir `por_estado` a la lista de excepciones → test rojo.
- [ ] 11b.5 [VERO] Backup del workflow, publicar el workflow sin cron en n8n; comprobar que la ejecución de las 9:00 sigue y que pulsar Aprobar genera CV y carta.

**Ficheros**: `rutas_maquina.py`, `fuente_datos.py`, `fuente_postgres.py`, `tests/test_sql_con_dueno.py`, `workflows/PROD/workflow.json`. **~150 líneas, casi todo borrado.** **Verificar**: `pytest -q`, `npm test`, humo de Aprobar. **Vuelta atrás**: reimportar el backup del workflow y revertir el PR.

---

## Review Workload Forecast

| PR | Líneas cambiadas estimadas | Notas |
|---|---|---|
| F1-0 | ~30 | docs |
| F1-1 | ~0 (docs ya escritos) | spec + diseño + tareas |
| F1-2 | ~220 | |
| F1-3 | ~380 | en el límite |
| F1-4 | ~390 | en el límite (fixtures aparte) |
| F1-5a | ~300 | |
| F1-5b | ~350 | |
| F1-5c | ~250 | |
| F1-6a | ~380 | en el límite |
| F1-6b | ~300 | |
| F1-7 | ~350 | JSON generado aparte |
| F1-8a | ~300 | |
| F1-8b | ~300 | |
| F1-9 | ~300 | |
| F1-10 | ~0 | ejecución |
| F1-11a | ~400 (borrado) | |
| F1-11b | ~150 (borrado) | |
| **Total** | **~4.400** | repartido en 17 PRs |

- Chained PRs recommended: Yes
- 400-line budget risk: Medium (F1-3, F1-4, F1-6a y F1-11a rozan 400; el total supera de largo 400, por eso la cadena. Si alguno se pasa, partir según las notas de cada PR, nunca `size:exception`)
- Decision needed before apply: Yes (la estrategia de entrega es `ask-on-risk`: confirmar cadena de PRs frente a `size:exception`, y qué rebanada autónoma se implementa primero; recomendada: cadena, empezando por F1-2 tras F1-0 [VERO])
