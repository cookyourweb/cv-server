# Diseño: migrar ofertas y candidaturas de Notion a Neon, ya multiusuaria (`migracion-notion-neon`)

> Nota de tamaño: el orquestador pidió seis bloques obligatorios: DDL, puertos, n8n, copia y corte, enlaces viejos y tests por PR. Por eso este diseño supera las 800 palabras del skill. Casi todo va en tablas para que se lea rápido.

## Cambios en esta revisión (23-dic)

| # | Cambio | Por qué |
|---|---|---|
| C1 | **n8n se repunta a cv-server ANTES del corte** (Fase A, con `FUENTE_DATOS=notion`). El día del corte no se importa ningún workflow, y la vuelta atrás es cambiar una variable (D13) | Si n8n sigue leyendo Notion tras el corte, trabaja con datos viejos. Así el cambio de fuente ocurre en UN sitio: cv-server (Strangler Fig, decisión del 18-dic) |
| C2 | Mapa real de los **16 nodos de Notion** del workflow publicado (no 12 ni 15) y las rutas `/maquina/...` que los sustituyen | El 15 de PR #18 no contaba «Revertir Enviado Mandar» (PR #20). «Notion - Crear Oferta» está huérfano |
| C3 | **Transiciones de estado atómicas** con acciones con nombre (D14) y **cerrojo de envío** con `intento_envio` (D15) | Hoy son «leer Estado → decidir → PATCH», con carrera entre el cron de 15 min y el botón Aprobar, y entre dos clics de Mandar |
| C4 | **Inventario de secretos + checklist de rotación** (D16). `DATABASE_URL` solo en cv-server | 17-dic: se rotó el token de Notion en Render pero no en n8n, y los flujos estuvieron 5 días rotos sin que nadie lo viera |
| C5 | **Errores visibles sin silenciar alertas** (D17) | Lección de PR #19/#21: página genérica para la usuaria y, además, la ejecución falla y avisa |
| C6 | Estado `Enviado a empresa` y columna `intento_envio` en el DDL | Es el estado que escribe Mandar en producción. Sin él, D8 pararía la copia en cada candidatura enviada |
| C7 | La búsqueda diaria ya vive en cv-server (`/buscar-para-usuaria`, desde noviembre). **No deduplica entre días** (D18) | Verificado en el código: solo deduplica dentro de una ejecución (`real_jobs.deduplicar`). El nodo de n8n «Ofertas existentes» ya no existe |
| C8 | La generación de CV y carta pasa a ir por `oferta_id`, sin email de reserva (D19) | Hoy n8n usa `hello.cookyourweb@…` si falta `Email Enviado` y `guardar_link_cv` busca la ficha por empresa + puesto: con dos usuarias, eso cruza inquilinas |
| C9 | **El cron de 15 min «Revisar Aprobadas» solo existe en Fase A** y se BORRA en F1-11 (D20). Con él se van `GET /maquina/ofertas?estado=`, la excepción de R21 y el índice parcial `WHERE estado = 'Aprobado'` | El cron solo existía porque Notion no avisa cuando alguien pone Aprobado a mano. En Postgres aprobar es siempre una acción con nombre (correo o panel) y cv-server/n8n dispara CV + carta justo tras el 200 de `acciones/aprobar` |
| C10 | Estado final explícito: tras F1-11 **Notion no se usa para nada**; todas las ofertas y candidaturas viven solo en Neon (ver «Estado final») | Pedido de Vero (23-dic) |

## Enfoque técnico

La propuesta (`sdd/migracion-notion-neon/proposal`) plantea ensayo + corte único, sin doble escritura (ADR-005). En cv-server eso son tres capas:

- **Esquema `0011`**, aditivo: un catálogo global y una capa por usuaria. No toca ninguna tabla existente.
- **Repositorios**: el catálogo no tiene dueña. La capa personal se ata a una `usuario_id` en el constructor, como `RepositorioDeUsuaria` (`repositorio.py:3-6`).
- **Un puerto con dos adaptadores** (Notion y Postgres), elegido con `FUENTE_DATOS`, que se lee **en cada llamada**, como `base_de_datos.configurada()` (`base_de_datos.py:52-54`). `fuente_datos.py` **todavía no existe** (solo `fuente_master.py`): se crea en F1-5a.

**Nadie más que cv-server toca un almacén.** n8n y el panel hablan con cv-server por HTTP: n8n con la clave de máquina (`api.py:157-161`, credencial «cv-server clave de maquina») y el panel con el JWT de Google (`api.py:179-199`). Las rutas nuevas van solo en FastAPI (`Procfile:1`).

Siglas: **RLS** (Row-Level Security, filtros por fila que aplica Postgres). **FK** (foreign key, clave ajena). **DDL** (Data Definition Language, sentencias que crean tablas). **HNSW** (índice de vecinos cercanos de pgvector).

## Hechos del sistema real que condicionan el diseño

| Hecho | Dónde | Consecuencia |
|---|---|---|
| La búsqueda de las 9:00 ya llama a `POST /buscar-para-usuaria`, que crea las fichas en Notion él mismo (`crear_oferta_en_notion`) y devuelve `notion_page_ids` | `api.py:376-447`; workflow nodo «CV Server - Buscar para usuaria» | La escritura de ofertas ya está detrás de cv-server. Solo falta el puerto |
| Sin deduplicación entre días: `real_jobs.deduplicar` compara empresa + puesto dentro de una ejecución y nadie consulta lo que ya existe | `real_jobs.py:487-488,793` | Probables fichas repetidas en Notion. En Postgres lo resuelve `UNIQUE` (D18) |
| n8n aún tiene 16 nodos que hablan con Notion, todos con la credencial «Notion account 5» | `workflow.json` publicado (ver «Mapa n8n») | Tienen que pasar a cv-server antes del corte (D13) |
| Los enlaces de los correos solo llevan `?id=<pageId>`, sin el email de la destinataria | `code-preparar-email-notificacion.js:40-42`, `code-preparar-email-carta-cv.js:48`, `code-extraer-id.js:1-3` | El destinatario no llega en la petición: tabla de mapeo (D9) |
| Las URLs de los webhooks de n8n no cambian | workflow | Los correos viejos siguen llegando a n8n, que pregunta a cv-server con el id. cv-server lo resuelve con `ofertas_notion` |
| Mandar escribe `Estado = «Enviado a empresa»` y `Fecha Envio Empresa`, y si Brevo falla vuelve a «En proceso» | nodos «Marcar Enviado a empresa» y «Revertir Enviado Mandar» | Estado en el `CHECK`; cerrojo atómico (D15) |
| Las páginas POST deciden por estado: Aprobar y Descartar solo desde `Pendiente`; Mandar solo si está `En proceso`, con un «Email empresa» válido, carta y enlace del CV | `code-decidir-{aprobacion,descarte,envio-mandar}.js` | Son las precondiciones de las acciones de D14 |
| n8n menciona también el estado `Oferta recibida` | `code-decidir-aprobacion.js:12` | No está en el `CHECK`: si aparece en Notion, el simulacro lo detecta (D8) |
| Generar CV/Carta: n8n manda email, empresa, puesto y descripción; si falta email, usa la cuenta de Vero. `guardar_link_cv` busca la ficha por empresa + puesto | nodo «CV Server - Generar CV»; `notion.py:385-411` | Cruce de inquilinas con 2+ usuarias (D19) |
| Hoy cada ficha se crea con una sola usuaria en la relación | `notion.py:602-603` | Varias usuarias en una ficha = edición a mano; se esperan ~0 casos |
| Texto embebido = puesto + empresa + descripción | `encaje_semantico.py:147-149` | Un vector por oferta y modelo, en el catálogo |
| `puntuacion.py` embebe perfil y ofertas en un lote; `mas_parecida` compara dentro de la usuaria | `puntuacion.py:76-85`, `vectores.py:48-56` | Se separan; JOIN a las filas personales |
| `embeddings_oferta` tiene la clave `(usuario_id, notion_page_id)` | `0010_embeddings_clave_usuaria.py:21` | La copia pasa los vectores vía `ofertas_notion`; la tabla se borra en F1-11 |
| Campos que edita el panel | `puente.py:52-81` | Mapa para la copia y el `PATCH` |
| Aislamiento en la app, vigilado por un test textual y otro sembrado | `tests/test_sql_con_dueno.py:15-40`, `tests/test_aislamiento_usuarias.py:32-92` | Se amplían |
| MCP y CV/carta buscan la usuaria en Notion | `mcp_remoto/herramientas.py:91,137-139`, `server.py:942-944,1332-1334` | F1-5a, detrás del puerto |
| Pool de Neon: 2 conexiones, PgBouncer | `base_de_datos.py:42-49` | En contra de RLS (D2) y de que n8n conecte a la base (D4) |

## Decisiones de arquitectura

| # | Decisión | Elegido | Rechazado (motivo) |
|---|---|---|---|
| D1 | Puerto y adaptadores | `fuente_datos.py` con `FuenteUsuarias` y `FuenteOfertas` (`Protocol`) y `fuente()`, que lee `FUENTE_DATOS` en cada llamada; un valor desconocido lanza excepción. Adaptadores `fuente_notion.py` (envoltorio de `notion.py`) y `fuente_postgres.py` (repositorios). Los llamadores, **incluidas las rutas `/maquina`**, solo ven el puerto | `if FUENTE_DATOS` repartido por cada ruta; leerlo al importar |
| D2 | Aislamiento | En la app: repositorio atado a la dueña, FK compuestas y tests de guardia con mutación. **Sin RLS en Fase 1** (PgBouncer en modo transacción, un solo rol, rutas de máquina que cruzan inquilinas). Se revisa antes de pasar de 5 invitadas | RLS ahora |
| D3 | Repositorios | `CatalogoOfertas(conexion)` sin listados; `RepositorioCandidaturas(conexion, usuario_id)`. Toda lectura personal pasa por `ou.usuario_id = :u` | Un repositorio con `usuario_id` opcional |
| D4 | n8n frente a los datos | **Solo HTTP a cv-server con la clave de máquina.** n8n nunca recibe `DATABASE_URL` ni token de Notion | Nodo Postgres de n8n (vería a todas las usuarias, SQL sin tests, gasta el pool) |
| D5 | URL normalizada | `normalizar_url` en Python (minúsculas, sin `www.`, sin fragmento ni rastreo, query ordenada, sin barra final; sin URL → `sin-url:` + sha256). `UNIQUE` | Función SQL |
| D6 | Correcciones de la usuaria | `ofertas_usuaria.correcciones jsonb` con lista blanca, superpuestas al leer | Editar el catálogo |
| D7 | Embeddings | `ofertas_embeddings (oferta_id, modelo)` con `huella` | Un vector por usuaria |
| D8 | Estado desconocido o usuaria sin cuenta en la copia | El simulacro se detiene y da la lista | Mapear a `Pendiente` |
| D9 | Enlaces viejos | `ofertas_notion` → la fila personal que recibió el correo | Pedir el email en el enlace |
| D10 | Rutas nuevas | `rutas_maquina.py` y `rutas_ofertas.py` (APIRouter), solo FastAPI | Duplicar en Flask |
| D11 | `actualizado_en` | Trigger | Ponerlo a mano en cada `UPDATE` |
| D12 | Corte visible | `/health` añade `fuente_datos` | Fiarse del panel de Render |
| **D13** | **Orden: n8n antes que los datos** | **Fase A**: F1-6 despliega las rutas `/maquina` con los dos adaptadores y F1-7 repunta n8n, todo con `FUENTE_DATOS=notion`. Corre ≥3 días en producción y después se borra «Notion account 5» de n8n. **Fase B** (corte): solo copia + variable. Vuelta atrás: variable + `exportar_a_notion.py`, sin tocar n8n | Repuntar n8n el día del corte (dos cambios a la vez, vuelta atrás con reimportación del workflow y una ventana con nodos de Notion leyendo datos viejos). Doble escritura (ADR-005) |
| **D14** | **Transiciones de estado** | Acciones con nombre y una tabla de transiciones **en el servidor**: n8n nunca envía un estado libre. En Postgres: `UPDATE … WHERE id AND usuario_id AND estado = ANY(:desde) RETURNING`. Responde 200 si cambió y 409 con `estado_actual` si no (es idempotencia, no un error) | `PATCH estado` libre (n8n podría escribir cualquier cosa). Leer y luego escribir (carrera) |
| **D15** | **Cerrojo de Mandar** | `bloquear-envio` pasa a `Enviado a empresa` y guarda `intento_envio = gen_random_uuid()` en la misma sentencia; las precondiciones se comprueban con `SELECT … FOR UPDATE` en la misma transacción. `revertir-envio {intento}` solo revierte si el `intento` coincide | Un booleano «enviando» (no distingue qué intento revierte). Marcar después de enviar (doble envío con dos clics) |
| **D16** | **Secretos** | Inventario versionado (sin valores) con TODOS los consumidores de cada secreto + checklist de rotación + `GET /maquina/salud` que toca el almacén activo. `DATABASE_URL` solo en Render cv-server | Inventario solo de n8n (lo que falló el 17-dic fue justamente el segundo consumidor) |
| **D17** | **Errores en los botones** | 409 → página normal con el motivo. 404/5xx/timeout → «Pagina Error Botones» genérica (sin texto crudo) **y luego Stop and Error**, que dispara el Error Trigger → correo al admin. cv-server responde `detail` genérico | `continueOnFail` sin Stop (silencia la alerta). Mostrar el error de Notion o Postgres |
| **D18** | **Dedup entre días** | `crear_para_usuaria` devuelve `(id, nueva)`; `/buscar-para-usuaria` devuelve `ofertas_nuevas[]` solo con las nuevas y los datos del correo. En Fase A con el adaptador de Notion se acepta el comportamiento actual (no se invierte en Notion) | Consultar Notion por URL antes de crear (más código que se borra en F1-11) |
| **D20** | **El cron «Revisar Aprobadas» muere con Notion** | Fase A: se mantiene (Notion no avisa de un Aprobado a mano). Fase B: tras el corte sigue publicado pero ocioso durante los 7 días de vuelta atrás (en Postgres el listado sale vacío y «n8n no se toca» sigue siendo verdad: si hay vuelta atrás, Aprobado a mano vuelve a ser posible y el cron lo cubre). **Se borra en F1-11b**, junto con `GET /maquina/ofertas?estado=`, `FuenteOfertas.por_estado` y la excepción de R21. Tras el corte, `acciones/aprobar` 200 → generar CV/carta en la misma ejecución | Borrarlo en F1-10 (rompe la vuelta atrás: aprobar a mano en Notion dejaría de generar CV). Mantenerlo para siempre (listado cruzando inquilinas sin motivo, 96 llamadas/día de salud + consulta) |
| **D19** | **Generación por oferta** | `/generar-cv` y `/generar-carta` aceptan `oferta_id`: cv-server lee la oferta y la dueña del almacén e ignora email/empresa/puesto del cuerpo. Sin `oferta_id` y con 2+ usuarias → 422. `guardar_link_cv` escribe por id, nunca por empresa + puesto | Seguir pasando el email desde n8n con la cuenta de Vero de reserva |
| **D21** | **Fila personal borrada: el mapeo queda como lápida** (24-dic, migración `0012`) | Borrar una fila de `ofertas_usuaria` (panel o baja de la cuenta) conserva la fila de `ofertas_notion` con `usuario_id` y `oferta_usuaria_id` a NULL y `ambigua = false`. Tres estados: enlazada, ambigua (NULL + `ambigua`) y borrada (NULL sin `ambigua`). El enlace viejo responde el mismo 404 que un id desconocido (R22); la copia sabe que esa página ya se trató y no recrea la fila. No queda ningún identificador de la usuaria. El `downgrade` de `0012` se niega si hay lápidas | `ON DELETE CASCADE` (pierde la trazabilidad de R13 y una repetición de la copia trataría la página como nueva). Marcarla `ambigua` (daría 409 y aviso al admin por algo que la usuaria borró). Quitar la FK para guardar el id borrado (se pierde la garantía de dueña). `0011` tal cual: su `CHECK` rechazaba el borrado |
| **D22** | **El panel lee de la API antes del corte** (F1-8a, 25-dic) | Fuera de desarrollo y con sesión, el panel usa `RepositorioApi` (JWT de Google, token solo en memoria); la demo queda solo para el caso sin sesión. La API devuelve el formato `RegistroLocal` que el panel ya traduce (`desde-notion.ts` se renombra o borra en F1-8b). Solo lectura: en producción no hay edición hasta F1-8b. No se copiaron `tags`, el cuerpo de la página ni el enlace a Notion | Esperar al corte (el panel seguiría en demo). **Riesgo aceptado**: hasta el corte manda Notion, así que el panel muestra la foto copiada el 25-dic |

## Esquema `0011_catalogo_y_capa_usuaria`

Con `op.execute` y SQL a mano, como de la 0001 a la 0010.

```sql
CREATE TABLE ofertas (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  url_normalizada text NOT NULL UNIQUE, url text,
  empresa text NOT NULL, puesto text NOT NULL, descripcion text NOT NULL DEFAULT '',
  ubicacion text, modalidad text CHECK (modalidad IN ('Remoto','Hibrido','Presencial')),
  salario_publicado text, tipo_contrato text, idioma text CHECK (idioma IN ('es','en')),
  fuente text, fecha_publicacion date,
  contacto_nombre text, contacto_email text, contacto_telefono text,
  creado_en timestamptz NOT NULL DEFAULT now());

CREATE TABLE ofertas_embeddings (
  oferta_id uuid NOT NULL REFERENCES ofertas ON DELETE CASCADE, modelo text NOT NULL,
  huella text NOT NULL, vector vector(768) NOT NULL, creado_en timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (oferta_id, modelo));
CREATE INDEX ofertas_embeddings_hnsw ON ofertas_embeddings USING hnsw (vector vector_cosine_ops);

CREATE TABLE ofertas_usuaria (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  usuario_id uuid NOT NULL REFERENCES usuarios ON DELETE CASCADE,
  oferta_id uuid NOT NULL REFERENCES ofertas ON DELETE RESTRICT,
  estado text NOT NULL DEFAULT 'Pendiente' CHECK (estado IN ('Pendiente','Aprobado','En proceso',
    'Enviado','Enviado a empresa','Entrevista','Rechazado','Descartado','Caducada','Contactada directamente')),
  intento_envio uuid,                                  -- cerrojo de Mandar (D15)
  CHECK ((intento_envio IS NULL) OR estado = 'Enviado a empresa'),
  encaje integer, avisos text[] NOT NULL DEFAULT '{}', correcciones jsonb NOT NULL DEFAULT '{}',
  notas text, fase text, seguimiento date, fecha_entrevista date, formato_tecnico text,
  palabras_clave text, verificada boolean NOT NULL DEFAULT false, link_prep text,
  creado_en timestamptz NOT NULL DEFAULT now(), actualizado_en timestamptz NOT NULL DEFAULT now(),
  UNIQUE (usuario_id, oferta_id),
  UNIQUE (id, usuario_id));                          -- destino de las FK compuestas
CREATE INDEX ON ofertas_usuaria (usuario_id, estado, creado_en DESC);
CREATE INDEX ON ofertas_usuaria (oferta_id);
-- Sin índice parcial por estado 'Aprobado' (C9/D20): el cron de 15 min no existe en Postgres.
-- El listado transversal solo se necesitaba en Fase A, con el adaptador de Notion.

CREATE TABLE candidaturas (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  usuario_id uuid NOT NULL, oferta_usuaria_id uuid NOT NULL UNIQUE,
  via_envio text, modo_contratacion text, fecha_envio date, email_enviado text,
  creado_en timestamptz NOT NULL DEFAULT now(), actualizado_en timestamptz NOT NULL DEFAULT now(),
  UNIQUE (id, usuario_id),
  FOREIGN KEY (oferta_usuaria_id, usuario_id) REFERENCES ofertas_usuaria (id, usuario_id) ON DELETE CASCADE);

CREATE TABLE documentos (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), usuario_id uuid NOT NULL, candidatura_id uuid NOT NULL,
  tipo text NOT NULL CHECK (tipo IN ('cv','carta')), link_drive text, nombre text, texto text,
  aviso_autonoma boolean NOT NULL DEFAULT false, creado_en timestamptz NOT NULL DEFAULT now(),
  UNIQUE (candidatura_id, tipo),
  FOREIGN KEY (candidatura_id, usuario_id) REFERENCES candidaturas (id, usuario_id) ON DELETE CASCADE);

CREATE TABLE eventos (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), usuario_id uuid NOT NULL, candidatura_id uuid NOT NULL,
  tipo text NOT NULL, fecha date NOT NULL, detalle text, creado_en timestamptz NOT NULL DEFAULT now(),
  UNIQUE (candidatura_id, tipo, fecha),
  FOREIGN KEY (candidatura_id, usuario_id) REFERENCES candidaturas (id, usuario_id) ON DELETE CASCADE);

CREATE TABLE huellas_eliminadas (
  usuario_id uuid NOT NULL REFERENCES usuarios ON DELETE CASCADE,
  url_normalizada text NOT NULL, copia jsonb NOT NULL, eliminada_en timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (usuario_id, url_normalizada));

CREATE TABLE ofertas_notion (
  notion_page_id text PRIMARY KEY CHECK (notion_page_id ~ '^[0-9a-f]{32}$'),  -- notion.normalizar_id
  usuario_id uuid, oferta_usuaria_id uuid, ambigua boolean NOT NULL DEFAULT false,
  CHECK ((oferta_usuaria_id IS NULL) = ambigua),
  FOREIGN KEY (oferta_usuaria_id, usuario_id) REFERENCES ofertas_usuaria (id, usuario_id) ON DELETE SET NULL);
```

- **`0012_ofertas_notion_lapida`** (D21) sustituye el `CHECK` de `ofertas_notion` por `CHECK (NOT ambigua OR oferta_usuaria_id IS NULL)`. El DDL de arriba es el de `0011`, ya aplicado en producción.
| **D23** | **Puerto de usuarias** (25-dic, F1-5a) | `FUENTE_DATOS` vacía o sin definir = `notion` (Render no cambia); un valor desconocido detiene el arranque de `api.py`. `fuente()` devuelve `Fuente(usuarias)`, con `ofertas` por añadir en F1-5b. En Postgres una usuaria es una cuenta (cualquiera de sus buzones), «activa» = toda cuenta con buzón principal (no hay columna), `/registro` de un buzón desconocido responde 409 sin escribir nada (el alta es con invitación y sesión de Google) y `/usuarios?formato=notion` responde 501 | Valor por defecto `postgres`. Crear invitaciones desde `/registro` (abriría el acceso; R31). Inventar páginas con forma de Notion |
| **D24** | **Generación por oferta y búsqueda** (25-dic, F1-5b) | (a) El 422 de «sin `oferta_id` y 2+ usuarias» (R42) solo rige con `postgres` y solo en `/generar-cv` y `/generar-carta` de FastAPI; con `notion` n8n sigue mandando email + empresa + puesto y el enlace del CV se anota por nombre hasta F1-7. El MCP no lleva `oferta_id` y no se le exige. (b) En Notion, una página sin exactamente una dueña no genera nada (422 sin dueña, 409 con varias): no hay buzón de reserva (D19). (c) Con `postgres` y sin CV maestro legible en Neon (con consentimiento) se responde 409 antes de la puerta BYOK: no se genera desde un perfil vacío. (d) `crear_para_usuaria` recibe `{user_id, notion_id}` y devuelve `(None, False)` si la usuaria había eliminado la oferta. (e) El vector se calcula sobre el texto del catálogo (gana el primero que escribió), es de mejor esfuerzo y no bloquea el alta de la oferta. La carta no se guarda todavía (F1-6b, `PUT documentos`) | Exigir `oferta_id` ya en Fase A (rompe el n8n publicado). Cuenta de Vero de reserva. Generar solo con rol y stack |
| **D25** | **Puntuación, encaje y resumen por el puerto** (25-dic, F1-5c) | (a) El núcleo de puntuación y las dos rutas de encaje solo ven `fuente_datos`. (b) En Postgres el perfil se embebe aparte y el vector de la oferta se reutiliza del catálogo; se calcula sobre el texto del catálogo, nunca sobre las correcciones de una usuaria (las reglas de salario y ubicación y el encaje sí las usan). (c) `posible_duplicada` se compara solo con ofertas suyas ya puntuadas o sobre las que actuó (la marcada es la posterior) y los avisos se SUMAN a los de la búsqueda. (d) El resumen en Postgres es de una sola usuaria (`email`; sin él, solo si hay una cuenta, si no 422): la clave de máquina no lista entre usuarias (R21). (e) Sin texto de perfil ni `Evitar` en Neon | Sobrescribir los avisos. Resumen de todas las usuarias como en Notion. Vector por usuaria con sus correcciones |
| **D26** | **Acciones `/maquina` mientras Notion es la fuente** (25-dic, F1-6b; módulo `notion_acciones.py`) | (a) `intento_envio` NO se guarda en ningún sitio nuevo: es `uuid5(id de página, Fecha Envio Empresa)`, la fecha y hora que escribe el propio cerrojo, releída tal como la guardó Notion. Revertir la borra, así que el mismo intento no revierte dos veces. No hay propiedad nueva en Notion, ni migración, ni escrituras en Neon. (b) «Leer y luego PATCH» bajo un cerrojo en el proceso: dos clics a la vez no pasan los dos (una edición a mano en Notion sí puede cruzarse, como hoy). (c) Varias dueñas → 409 `ambigua`; sin dueña se actúa igual (los botones de hoy funcionan con esas fichas; generar sigue exigiendo dueña, D24) | Propiedad nueva en Notion (la tiene que crear Vero; un PATCH a una propiedad inexistente falla). Tabla en Neon (migración y escritura en la copia cuando manda Notion; `0013` es de F1-11a). Intento solo en memoria (se pierde al reiniciar Render). **Riesgo aceptado**: si Notion redondea la hora al minuto, dos cerrojos de la misma ficha en el mismo minuto comparten intento |
| **D27** | **Rutas restantes** (25-dic, F1-6b) | (a) `PUT documentos`: una parte vacía o ausente nunca borra lo guardado, `link_cv` solo `https://`, y `fecha_envio` conserva la primera fecha (hoy n8n la reescribe cada vez y pone el enlace a null si falta). La carta se guarda SOLO por esta ruta; `/generar-carta` no cambia. (b) El listado transversal solo admite `estado=Aprobado` y `limite` 1-100. (c) `/crear-oferta` pasa por el puerto: con `notion` responde igual; con `postgres` exige una usuaria con cuenta (422) y no recrea una oferta eliminada (409). Las rutas Flask `crear-oferta` de `server.py` (no desplegadas) siguen en Notion | Borrar con `null`. Listar cualquier estado (abriría un volcado de todas las usuarias). Cuenta de reserva sin email |
| **D28** | **A qué correo contesta la empresa** (25-dic, F1-7) | `GET /maquina/ofertas/{id}` añade `email_usuaria` (buzón principal de la DUEÑA de esa oferta, `null` sin dueña), fuera de `oferta`. n8n usa `email_usuaria`; solo si es `null` usa `emailEnviado` de la ficha; sin ninguno de los dos no bloquea ni envía. El destinatario es `oferta.emailEmpresa` de la respuesta del cerrojo. El correo «CV y carta listos» va al `email` que devuelve `/generar-cv` (la dueña), nunca a un buzón fijo | Buzón de Verónica de reserva (mandaría lo de una usuaria a otra) |
| **D29** | **Descripción en Fase A** (25-dic, F1-7) | Con `notion`, generar por `oferta_id` usa «Descripción» y, si está vacía, «Notas», como hacía n8n | Perder el material de las fichas antiguas |
| **D30** | **Guardar documentos desde n8n** (25-dic, F1-7) | Se mantiene D27(a): n8n ya NO pone a `null` el enlace del CV ni reescribe `Fecha envio`, ni reescribe «Nombre Contacto» y «Teléfono Contacto» con lo que acababa de leer. `cv_usado` sigue siendo la URL del master | Ampliar el `PUT` para borrar |
| **D31** | **Errores y reintentos en n8n** (25-dic, F1-7) | Las llamadas de botón reciben estado y cuerpo (`neverError` + `fullResponse`) y un IF separa 200/409 (página normal) del resto (página genérica → Stop); timeouts por la salida de error. Las acciones POST no se reintentan (un reintento recibiría 409 y perdería la primera respuesta); las lecturas y el revert sí. El cerrojo se pide ANTES de responder al navegador, y si falla el armado del correo también se revierte. Sin `intento` no se envía. Si no se sabe si una escritura llegó, la página no afirma «no se ha hecho nada» | Error output para el 409 (el cuerpo no llega fiable) |
| **D32** | **Casos límite de la Fase A** (25-dic, F1-7, riesgos aceptados) | Ficha sin dueña: los botones actúan (D26) pero generar da 422 (D24) y llega el correo de error; antes se generaba para el buzón por defecto. Ficha ambigua en «Aprobado»: el cron recibe 409 en cada pasada, avisa y, como toma una por pasada, puede frenar a las siguientes hasta que se corrija la relación en Notion | Generar con un buzón de reserva |
| **D33** | **Estado a mano y deshacer** (27-dic, F1-8c; decisión de Vero: «sí, tiene que poder hacerse a mano también») | (a) `PATCH` con `estado`: si una acción del panel (`aprobar`, `descartar`) lleva allí, es la acción; si no, es un cambio a mano a `transiciones.ESTADOS_MANUALES` (todos menos `Aprobado`: el cron de D20 le generaría un CV). Solo anota: sin `intento_envio`, sin correo, sin generar. (b) Rellena la fecha que falte (`Enviado` → `fecha_envio`; `Enviado a empresa` → evento `enviado_empresa`; `Entrevista` → `fecha_entrevista`, hoy) y conserva la que haya. (c) Lo que llegó a la empresa no vuelve a `Pendiente` ni `En proceso` (tampoco al deshacer): se podría enviar dos veces. (d) Cada cambio del panel se anota en `correcciones._historial_estado`; `POST /candidaturas/{id}/deshacer-estado` vuelve un paso, quita solo las fechas que puso ese cambio (una `fecha_entrevista` que ella escriba, en el mismo `PATCH` o después, pasa a ser suya aunque coincida con la de hoy: el deshacer no la borra) y da 409 si el estado ya no es el que dejó. **Riesgo aceptado**: un cambio a mano mientras n8n envía borra el intento y un fallo de Brevo ya no revierte | Ampliar la tabla de acciones (mezcla lo que hace la máquina con lo que anota ella). Tabla nueva de auditoría (migración). `eventos` (exige candidatura y solo admite uno por tipo y día). Deshacer como otro cambio a mano (no sabe qué fechas quitar) |
| **D34** | **Edición manual de campos automáticos** (27-dic, F1-8c; regla de Vero: lo que el sistema rellena solo, ella puede editarlo o anotarlo) | (a) `PATCH` admite además `fechaEnvio`, `encaje`, `avisos`, `idioma` y `fuente`. `idioma` y `fuente` van a `correcciones` (D6); `encaje` y `avisos` a su fila; `fechaEnvio` a `candidaturas.fecha_envio`. (b) La fecha de envío que escribe se guarda también en `correcciones._fecha_envio` y es la que se MUESTRA, por delante del evento `enviado_empresa`, que no se toca. `null` la borra y vuelve a la automática (evento, o nada). (c) Lo que ella escribe no lo deshace `deshacer-estado` (`_hacer_suya`); el evento que añadió el cambio de estado sí se quita. (d) `encaje: null` vuelve a puntuarse en la siguiente pasada si está `Pendiente`; con un número, no se pisa. (e) Solo del sistema: `id`, dueña, oferta enlazada, `creada`/`actualizado_en` (orden y exportación), `intento_envio` (cerrojo), eventos e historial (auditoría), `url_normalizada` (deduplicado y huellas) y vectores. **Solo Postgres**: la API del panel escribe en Neon; nada de esto llega a Notion, y `fuente` no tiene propiedad allí. La exportación de vuelta (F1-9) debe aplicar `correcciones` | Reescribir el evento de envío (se pierde la auditoría). Guardar `""` como «ocultar» (taparía la fecha que rellene un cambio posterior) |
| **D35** | **Perfil de las usuarias en Neon** (27-dic, bloqueo de F1-10; migración `0013_ficha_usuaria`) | (a) Tabla `ficha_usuaria`, una fila por cuenta (`usuario_id` PK, cascada): `nombre_cv`, `email_cv`, `telefono`, `linkedin`, `perfil_texto`, `cv_master_url`, `cv_master_url_es`, `cv_master_file_id`, `activo`. Texto opcional con tope; el formato se valida al escribir en la API. (b) `Evitar` NO se duplica: es `perfil.evitar` (`0005`), texto libre que la API muestra tal cual (enmendado por D36). (c) La copia (`migrar_notion.py`, también `--solo-perfiles`) lee la página con el mismo parser que el adaptador. La ficha es espejo de Notion; en `perfil` un valor vacío de Notion no borra nada. Solo escribe lo que cambia y el informe nombra campos, nunca valores. (d) `UsuariasPostgres` devuelve las mismas claves que Notion (modalidad con sus mayúsculas) y una usuaria inactiva no se encuentra. (e) Editable a mano: `GET`/`PATCH /cuenta/ficha`, solo la dueña. Un enlace a Drive (`cv_master_url*`) solo lo puede poner una cuenta exenta (`CUOTA_EXENTAS`): el servidor lee ese fichero con las credenciales de la propietaria; las invitadas suben su CV (`POST /cv`); `PUT /perfil` ya no borra `evitar` si no lo manda. **Enmienda (28-dic, pantalla «Mi perfil»)**: en `PUT /perfil`, omitir `regiones_remoto`, `ciudades_hibrido`, `tarifa_dia_min` o `evitar` conserva lo guardado (`null` o `[]` borra); `stack` se guarda como ella lo escribe (una lista no se parte; un texto se parte solo por comas y saltos de línea; sin repetidos ignorando mayúsculas) y la búsqueda pasa a minúsculas al comparar; sin base o sin cuenta resuelta, las rutas de perfil y cuenta responden 503; `GET /cuenta/ficha` añade `puede_enlazar_drive`, y vaciar un enlace lo puede hacer cualquiera. (f) `/yo` sigue diciendo `origen_master: drive` aunque ya exista `perfil`. **F1-11a pasa a usar `0014`** | Columnas en `perfil` (guardar un teléfono crearía un perfil de búsqueda y `/yo` la daría por registrada). `jsonb` (sin topes ni tipos). `evitar` como `text[]` nuevo (dos fuentes para lo mismo y el anti-perfil cambiaría). `CHECK` de URL en la base (rechazaría valores que Notion sí tiene) |
| **D36** | **«Evitar» solo puntúa** (27-dic, decisión de Vero) | (a) La búsqueda ya no descarta por `evitar`: se quita `aplicar_evitar`, que lo partía por comas y tiraba toda oferta que contuviera un trozo como subcadena. El `Evitar` real es prosa: «PyTorch» suelto habría eliminado ofertas buenas en cuanto la copia lo llevara a Neon. (b) Puntúa como anti-perfil (`puntuacion.py`): `encaje = (coseno(perfil, oferta) - coseno(evitar, oferta)) * 1000`. Sin umbral ni descarte, y solo para cuentas exentas (ADR-010). (c) El prompt del ranking de Groq recibe el texto como guía, con la orden de no descartar por él. (d) `/cuenta/ficha`: `evitar` pasa de lista a texto (o `null`), con comas y hasta 4000 caracteres, los mismos que recorta la copia: el texto de Notion va y vuelve igual. Ningún cliente usaba la lista (9b.5 pendiente). **Fuera de este repositorio**: verificado el 28-dic, el workflow de n8n publicado (`buscartrabajo`) no descarta por `evitar`; esa instrucción solo está en exports viejos de noviembre | Filtrar por palabra entera (la prosa sigue sin ser una lista de palabras). Un campo aparte de exclusiones duras (no lo pide) |
| **D37** | **`POST /extraccion` sin CV subido lee su master de Drive** (28-dic) | Orden: interruptor, consentimiento `enviar_cv_a_ia`, último CV subido; si no hay, master de Drive propio (inglés y luego español) solo si la cuenta puede enlazar Drive (`cuota.es_exenta`, como `puede_enlazar_drive`); si no, 404. El perfil se busca por el email del token (y en Neon tiene que ser la misma cuenta) y se lee con `server._resolver_master` sin buzón, para que no consulte masters de Neon por email (`cv_de_drive.py`, común a FastAPI y Flask). Drive se lee antes de reservar: un fallo responde `manual`/`cv_no_disponible` sin escribir en el libro. Reserva, tope y un intento por usuaria igual, también para las exentas. El texto se recorta a lo que va al modelo y las citas se comprueban contra eso. La respuesta `propuesta` añade `fuente` (`subido` o `drive`). `drive.py` deja de registrar el id del fichero y el texto del error | Copiar el master a `cv_master` (guardar un CV que no ha subido). Leer Drive para invitadas (se usan las credenciales de la propietaria) |
| **D38** | **Cada usuaria paga su extracción** (28-dic, decisión de Vero) | (a) Con clave propia guardada (`byok.resolver_clave_propia`, la misma mitad de la puerta de generación; la guardada más reciente) la extracción va con SU clave y su proveedor: repetible, fuera del tope de 5 €, sin consumir pruebas de generación y sin fallback a las claves de la propietaria. Límite de 10 por hora y usuaria, contado en el libro (incluye fallidas), además del límite por IP. (b) Sin clave: un uso de bienvenida que paga la propietaria; `ya_usada` y `tope` responden `puede_con_su_clave: true`. (c) Propietarias, igual que en generación: `BYOK_PROPIETARIAS` usa siempre la clave del servidor; `CUOTA_EXENTAS` (cualquier buzón suyo) usa la suya si la guardó y, si no, la del servidor; en los dos casos sin límites ni tope. (d) `extracciones.origen` = `bienvenida`/`propia`/`exenta` (0014); el índice de un intento y la suma del tope miran solo `bienvenida`. (e) Fallos de su clave: `clave_invalida`, `limite_de_tu_clave` o `proveedor`. (f) Consentimiento: BYOK solo admite Anthropic y Groq, los dos que nombra la v2, así que no cambia la versión; queda pendiente en el panel quitar el «se envía una vez». (g) La ruta de Flask delega en `alta_core` | Fallback a la clave de la propietaria si la suya falla (gasta sin permiso). Contar sus lecturas contra el tope común. OpenAI (no está en el consentimiento) |
| **D39** | **Consentimiento v3** (28-dic, decisión de Vero) | (a) `VERSION_DE_CONSENTIMIENTO = "v3"` para los dos tipos: con su propia clave (D38) el CV puede enviarse a la IA más de una vez y bajo su propia cuenta de Anthropic o Groq; el texto v2 decía «una vez». (b) Todas las usuarias aceptan de nuevo. Hasta entonces: `POST /cv` y `POST /extraccion` responden 403 y el CV subido no se usa (generación, encaje y RAG). Con `FUENTE_DATOS=notion` la generación no falla: lee el master de Drive y, si no hay, sale solo del perfil de Notion **sin aviso**; con `postgres` y sin Drive responde 409 (D24). (c) Se fusiona y se despliega **a la vez** que el cambio v3 del panel: un panel que mande `v2` recibe 422. |
- **`ON DELETE RESTRICT` en `oferta_id`**: borrar del catálogo nunca se lleva la fila personal de nadie.
- **Eliminar desde el panel** borra la fila personal y escribe `huellas_eliminadas`; restaurar la recrea.
- **`downgrade`**: `DROP` en orden inverso; se niega si `ofertas_usuaria` tiene filas de más de una usuaria (como `0010`).
- **Guardias**: `TABLAS_SEMBRADAS` suma `ofertas_usuaria`, `candidaturas`, `documentos`, `eventos` y `huellas_eliminadas`. `ofertas_notion` va a `FUERA_DE_ALCANCE` con su test propio.

## Interfaces / contratos

```python
# fuente_datos.py
class FuenteUsuarias(Protocol):
    def perfil_por_email(self, email: str) -> dict | None: ...
    def activas(self) -> list[dict]: ...
class FuenteOfertas(Protocol):
    def crear_para_usuaria(self, usuario_id, oferta: dict, idioma: str) -> tuple[str, bool]: ...  # (id opaco, nueva)
    def leer_por_id(self, id_opaco: str) -> tuple[str, dict] | None: ...      # (dueña, oferta); ambigua → ErrorAmbigua
    def aplicar_accion(self, id_opaco: str, accion: str, **args) -> Resultado: ...  # D14/D15
    def guardar_documentos(self, id_opaco: str, carta: str | None, link_cv: str | None, cv_usado: str | None) -> None: ...
    def por_estado(self, estado: str, limite: int) -> list[dict]: ...      # cron; cada fila lleva su dueña
    def por_puntuar(self, usuario_id, limite: int) -> list[dict]: ...
    def escribir_encaje(self, usuario_id, id_oferta: str, encaje: int, avisos: list[str]) -> None: ...
    def leer_de_usuaria(self, usuario_id, ids: list[str]) -> dict: ...
def fuente() -> tuple[FuenteUsuarias, FuenteOfertas]   # lee FUENTE_DATOS en cada llamada
```

`RepositorioCandidaturas(conexion, usuario_id)`: `crear_fila`, `leer`, `listar`, `transicion(id, desde, a, **extra) -> fila | None`, `editar`, `eliminar`, `restaurar`, `registrar_candidatura`. Sin ningún método que acepte otra usuaria.

### Acciones de estado (D14/D15)

| Acción | Desde | A | Precondiciones / efecto extra | La usa |
|---|---|---|---|---|
| `aprobar` | `Pendiente`, `Aprobado` | `En proceso` | — | Aprobar POST y el panel; **en Fase A también el cron de 15 min** (misma acción: si botón y cron llegan a la vez, solo uno gana). Tras el cron (F1-11b) solo botón y panel |
| `descartar` | `Pendiente` | `Descartado` | — | Descartar POST |
| `bloquear-envio` | `En proceso` | `Enviado a empresa` | Email de empresa válido (con `correcciones` superpuestas), carta con texto y CV con `https://`. Guarda `intento_envio` y el evento `enviado_empresa` (= `Fecha Envio Empresa`) | Mandar POST |
| `revertir-envio` | `Enviado a empresa` | `En proceso` | Solo si `intento_envio = :intento`; lo pone a NULL y borra el evento | Rama de error de Brevo |

```sql
-- bloquear-envio, dentro de una transacción, tras el SELECT … FOR UPDATE de las precondiciones
UPDATE ofertas_usuaria SET estado = 'Enviado a empresa', intento_envio = gen_random_uuid()
 WHERE id = :id AND usuario_id = :u AND estado = 'En proceso'
RETURNING intento_envio;          -- 0 filas → 409 {estado_actual, motivo}
```

Con el adaptador de Notion (solo en Fase A), la acción es «leer y luego hacer PATCH»: la misma carrera que hoy. Se acepta durante unos días; la atomicidad llega con el corte.

### Rutas para n8n (F1-6)

Todas bajo `/maquina`, con un `APIRouter(dependencies=[requiere_clave_maquina])`. Sin clave → 401; un JWT o token MCP no entra. `{id}` acepta un uuid o un id de Notion (32 hex, con o sin guiones). `resolver_id_maquina` devuelve la dueña y luego opera `RepositorioCandidaturas(conexion, dueña)`. Inexistente → el mismo 404 siempre; ficha ambigua → 409 `ambigua` sin escribir.

| Ruta | Respuesta | Sustituye a |
|---|---|---|
| `GET /maquina/salud` | 200 si el almacén activo responde (Notion: consulta de 1; Postgres: `SELECT 1`) y `fuente_datos`; si no, 503 | — (el primer paso del run de las 9:00 y del cron; D16) |
| `GET /maquina/usuarias/activas` | `[{usuario_id, email}]` | Notion — Query usuarios activos |
| `POST /buscar-para-usuaria` (existe) | añade `ofertas_nuevas: [{id, empresa, puesto, link, encaje…}]` | Notion - Obtener Datos Recién Creada |
| `GET /maquina/ofertas/{id}` | oferta + estado + documentos + `puede_enviar` y motivo | Leer Oferta Mandar (GET) |
| `GET /maquina/ofertas?estado=Aprobado&limite=25` | `[{id, usuario_id}]` (cruza inquilinas a propósito; solo ids). **Solo Fase A; se borra en F1-11b (D20)** | Notion - Buscar Aprobadas |
| `POST /maquina/ofertas/{id}/acciones/{accion}` | 200 `{cambiado: true, oferta, intento?}`; 409 `{cambiado: false, estado_actual, motivo}` | Leer Estado(+Descartar), Leer Oferta Mandar, Marcar Aprobado/En Proceso/Descartado/Enviado, Obtener Datos Oferta/Mandar, Revertir |
| `PUT /maquina/ofertas/{id}/documentos` | 204, idempotente (upsert por `(candidatura_id, tipo)`; crea la candidatura con `fecha_envio` como hoy) | Notion - Guardar Link CV |
| `/generar-cv`, `/generar-carta` (existen) | aceptan `oferta_id` (D19) | el cuerpo armado desde «Obtener Datos Oferta» |

`test_sql_con_dueno.EXCEPCIONES` recibe dos entradas justificadas: la resolución de id a dueña y `por_estado` (solo ids). **La segunda es temporal (Fase A): F1-11b la borra con el listado y el test pasa a exigir que `EXCEPCIONES` solo contenga la resolución de id.**

**Rutas del panel** (F1-8, JWT de Google): `GET /candidaturas`, `PATCH /candidaturas/{id}`, `POST /candidaturas/eliminar`, `POST /candidaturas/restaurar`, `GET /candidaturas/eliminadas`, `GET /opciones`. Es el contrato de `puente.py:8-12`. Cambiar el estado desde el panel usa la misma tabla de transiciones.

## Mapa n8n: 16 nodos de Notion → cv-server (F1-7)

| Flujo | Nodos de Notion hoy | Después |
|---|---|---|
| Búsqueda 9:00 | Query usuarios activos; Obtener Datos Recién Creada | `GET /maquina/salud` → `/maquina/usuarias/activas` → `/buscar-para-usuaria` (los datos del correo vienen en `ofertas_nuevas`) |
| (huérfano) | Crear Oferta | Se borra |
| Aprobar POST | Leer Estado; Marcar Aprobado; Marcar En Proceso; Obtener Datos Oferta; Guardar Link CV | `acciones/aprobar` → si 200, `generar-carta`/`generar-cv` con `oferta_id` → `PUT documentos` → Brevo. Es el único disparador permanente de la generación |
| Cron 15 min «Revisar Aprobadas» (**solo Fase A, se borra en F1-11b**) | Buscar Aprobadas | `GET /maquina/salud` → `GET /maquina/ofertas?estado=Aprobado` → misma rama que Aprobar POST. Cubre el Aprobado puesto a mano en Notion |
| Descartar POST | Leer Estado Descartar; Marcar Descartado | `acciones/descartar` |
| Mandar GET | Leer Oferta Mandar (GET) | `GET /maquina/ofertas/{id}` → página de confirmación (no cambia nada) |
| Mandar POST | Leer Oferta Mandar; Marcar Enviado a empresa; Obtener Datos Mandar; Revertir Enviado Mandar | `acciones/bloquear-envio` → Brevo → si falla, `acciones/revertir-envio {intento}` → Stop and Error |

- Los GET siguen sin cambiar nada (resisten el prefetch). Las URLs de los webhooks no cambian.
- Los nodos `code-decidir-*.js` pasan a solo **redactar** la página a partir del 200/409: la decisión vive en cv-server.
- Test estructural (F1-7): 0 nodos de tipo Notion, 0 URLs `api.notion.com`, 0 credenciales `notionApi`, todo HTTP con `f4OvDtVAyru10LAJ`; cada HTTP de un botón tiene rama de error → página → Stop.

## Enlaces viejos

La petición solo trae `id`. Solución:

1. Al copiar, cada página deja una fila en `ofertas_notion`: con una usuaria, su fila; sin relación, la de Verónica; con varias, la cuyo email coincide con `Email Enviado`, o si no con `Email usuario`; si no coincide ninguna o coinciden varias → `ambigua`. Si después se borra la fila personal, el mapeo queda como lápida (D21).
2. n8n pasa el id tal cual a `/maquina/ofertas/{id}`; cv-server lo resuelve. Ambigua → 409, página genérica y aviso al admin.
3. Los correos enviados en Fase A siguen llevando ids de Notion (`ofertas_notion` los cubre); los posteriores al corte, uuid. `ofertas_notion` se conserva hasta H2 + 30 días.

## Secretos (D16)

| Secreto | Consumidores hoy | Tras F1-7 (Fase A) | Tras el corte | Tras F1-11 |
|---|---|---|---|---|
| Token Notion «Buscar Trabajo» (escritura) | Render `NOTION_TOKEN`; n8n «Notion account 5» | Solo Render | Fuera de Render; en el gestor de contraseñas 7 días | Revocado |
| Token Notion de solo lectura | — | — | Local, solo para `migrar_notion.py` | Revocado |
| `DATABASE_URL` Neon | Render cv-server | igual | igual | igual. **Nunca n8n**; las ramas del simulacro se borran después |
| Clave de máquina | Render; n8n «cv-server clave de maquina» | igual | igual | igual |
| Token de webhook de n8n | Render; n8n | igual | igual | igual |
| Brevo | n8n | igual | igual | igual |

- **Inventario** sin valores: `cv-server/docs/SECRETOS.md` (consumidores de cada secreto) + `buscartrabajo/workflows/PROD/credenciales/n8n.json` (ya existe, PR #18). Rotar o crear una credencial = actualizar el inventario en el mismo PR.
- **Checklist de rotación**: (1) leer los consumidores en el inventario; (2) actualizar TODOS; (3) comprobar cada uno: `GET /maquina/salud` desde n8n (ejecución manual) y `/health` en Render; (4) solo entonces revocar el viejo; (5) apuntar la fecha en el inventario.
- **Detección**: el run de las 9:00 (y el cron de 15 min mientras exista, solo Fase A y ventana de vuelta atrás) empiezan por `/maquina/salud`; si falla, Stop and Error → correo. Un secreto roto se ve el mismo día, no a los 5. Tras F1-11b queda solo la ejecución de las 9:00.

## Estado final (tras F1-11)

- **Notion no se usa para nada.** Durante los 7 días tras el corte está en solo lectura (vuelta atrás). En F1-11a: se revocan los tokens (escritura y lectura), se borran `fuente_notion.py`, las escrituras de `notion.py`, `FUENTE_DATOS`, la credencial de Render y el script de copia queda archivado.
- Todas las ofertas, candidaturas, documentos y eventos viven **solo en Neon**. La búsqueda de las 9:00 es el único proceso programado de n8n; todo lo demás se dispara por una acción con nombre.
- Sin cron de 15 min, sin listado transversal, sin excepción en R21 y sin índice parcial por `Aprobado`.

## Script de copia `scripts/migrar_notion.py` (F1-4)

- **Entrada**: `NOTION_TOKEN_LECTURA`, `--destino` (rama de Neon), `--simulacro` (transacción con `ROLLBACK`) o `--aplicar`, `--informe salida.json`, `--veronica-email`.
- **Núcleo puro**: `traducir_ficha(pagina, mapa_usuarias, veronica_id) -> FilasFicha`, probado sin red. Mapa de usuarias: «Usuarios» → `notion.emails_de_usuario` → `usuarias.id_por_emails`.
- **Upserts idempotentes**, en orden:
  1. `ofertas` por `url_normalizada` (en las fusiones gana `last_edited_time`; las diferencias van a `correcciones`);
  2. `ofertas_usuaria`;
  3. `ofertas_notion`;
  4. `candidaturas` si el estado es Enviado, Enviado a empresa, Entrevista, Rechazado o Contactada directamente, o si hay `Fecha envio`, `Via envio` o `Email Enviado`;
  5. `documentos` (`Link CV Drive`/`CV usado` → cv; `Carta Enviada`/`Aviso autónoma` → carta);
  6. `eventos`: uno por fecha (`Fecha Envio Empresa` → `enviado_empresa`);
  7. `huellas_eliminadas` desde `eliminadas.json`.
- **Las filas en `Enviado a empresa` se copian con `intento_envio = NULL`**: un envío que se cortó a medias queda como enviado y no se revierte solo.
- **Vectores**: `INSERT … SELECT` desde `embeddings_oferta` vía `ofertas_notion`, `ON CONFLICT DO NOTHING`.
- **Informe y código de salida**: recuentos por URL, por usuaria y por estado; sin relación, ambiguas, estados desconocidos y vectores. Código distinto de 0 si algo no cuadra o hay un caso D8. **Las fichas repetidas por D18 se fusionan** y se informan.
- **`exportar_a_notion.py`** (F1-9): solo filas de Verónica con `actualizado_en > --corte`; `PATCH` si hay mapeo, crea la página si no, idempotente, con `--simulacro`.

**Repetir la copia tras borrar (D21).** La fila `(usuaria, url)` se omite si tiene huella en `huellas_eliminadas` o si una de sus páginas ya es lápida en `ofertas_notion`, **salvo que la fila exista** (una restaurada conserva la lápida y omitirla descuadraría el recuento). La oferta del catálogo sí se escribe. Una página nueva de una fila borrada entra en `ofertas_notion` como lápida. Las omitidas salen del recuento y el informe las cuenta aparte.

## Despliegue y runbook

**Fase A (sin corte)**, con `FUENTE_DATOS=notion`:

1. F1-6: rutas `/maquina` con los dos adaptadores, desplegadas. Humo: `GET /maquina/salud` responde `fuente_datos: notion`.
2. F1-7: workflow sin Notion publicado (copia previa en `workflows/PROD/backups`). Humo: Aprobar, Descartar, Mandar (GET y POST) y la búsqueda con fichas reales.
3. ≥3 días sin incidencias → borrar «Notion account 5» de n8n y actualizar el inventario.

**Fase B (corte, F1-10)**, un domingo por la tarde. «V» = Verónica, «A» = la agente.

| # | Quién | Paso | Comprobación / abortar |
|---|---|---|---|
| T-7 | V | `pg_dump` + rama `pre-0011`. En producción no se lanza `alembic`: lo aplica el despliegue (Start Command) | `alembic_version` = head de `main` (solo lectura) |
| T-1 | A | Simulacro sobre una rama nueva | Código 0 e informe revisado con V |
| 1 | V | Pausar el workflow de n8n | No hay ejecuciones en curso |
| 2 | V | Rama `pre-corte` + exportación de Notion | — |
| 3 | A | `migrar_notion.py --aplicar` | Código ≠ 0 → `TRUNCATE` de las tablas nuevas, reanudar n8n, fin |
| 4 | A+V | 10 fichas al azar, campo a campo | Si no cuadra → como en el 3 |
| 5 | V | Render: `FUENTE_DATOS=postgres`, quitar `NOTION_TOKEN`, redeploy | `/maquina/salud` → `postgres` |
| 6 | V | Notion: la integración se queda en «Read content» | Un `PATCH` de prueba → 403 |
| 7 | A+V | Humo: enlace viejo de Aprobar (GET sin efecto, POST con efecto); doble POST de Mandar → 1 envío; panel solo con lo suyo | Si falla → vuelta atrás |
| 8 | V | Reanudar n8n | El run de las 9:00 crea filas en Postgres y no repite ofertas |

**Vuelta atrás (7 días)**: `FUENTE_DATOS=notion` + poner el token en Render + `exportar_a_notion.py --corte <hora del paso 5>`. **n8n no se toca.**

## Ficheros

| Fichero | Acción | PR |
|---|---|---|
| `migraciones/versions/0011_catalogo_y_capa_usuaria.py`, `tests/test_migracion_0011.py`, `tests/test_aislamiento_usuarias.py` | Crear / ampliar | F1-2 |
| `migraciones/versions/0012_ofertas_notion_lapida.py`, `tests/test_migracion_0012.py` | Crear | F1-2b |
| `catalogo_ofertas.py`, `repositorio_candidaturas.py` (con `transicion`), `tests/test_repositorio_candidaturas.py`, `tests/test_sql_con_dueno.py` | Crear / ampliar | F1-3 |
| `scripts/migrar_notion.py`, `tests/fixtures/notion/*.json`, `tests/test_migrar_notion.py` | Crear | F1-4 |
| `fuente_datos.py`, `fuente_notion.py`, `fuente_postgres.py` (usuarias), `server.py:553-563,942,1332,1810`, `api.py:290`, `mcp_remoto/*` (`sin_perfil`) | Crear / modificar | F1-5a |
| `fuente_postgres.py` (ofertas), `api.py:376-447` (`ofertas_nuevas`), `notion.py:385` (`guardar_link_cv` por id), `/generar-cv` y `/generar-carta` (`oferta_id`) | Modificar | F1-5b |
| `puntuacion.py`, `vectores.py`, `encaje_core.py`, `rutas_encaje.py`, `notion_resumen.py` | Modificar | F1-5c |
| `rutas_maquina.py`, `transiciones.py` (tabla de acciones), `api.py` (`include_router`, `/health`), `docs/SECRETOS.md`, `tests/test_inventario_secretos.py` | Crear / modificar | F1-6 |
| buscartrabajo `workflows/PROD/workflow.json`, `nodes/*.js`, `credenciales/n8n.json`, test estructural | Modificar | F1-7 |
| `rutas_ofertas.py` (panel), panel-empleo `ofertas/*` (sin `desde-notion.ts`) | Modificar | F1-8a/b |
| `docs/RUNBOOK-corte-notion.md`, `scripts/exportar_a_notion.py` | Crear | F1-9 |
| `fuente_notion.py`, las escrituras de `notion.py`, `embeddings_oferta` (`0014`), `FUENTE_DATOS` | Borrar | F1-11a |
| `GET /maquina/ofertas?estado=`, `por_estado`, excepción en `test_sql_con_dueno`; workflow.json: rama del cron de 15 min | Borrar | F1-11b |

## Estrategia de tests

TDD estricto. Los tests de base de datos usan `docker-compose.pruebas.yml` (pgvector); los destructivos solo corren con `ALLOW_DESTRUCTIVE_DB_TESTS=1`. La suite nunca llama a Notion, Drive ni a un LLM. **Mutación**: se aplica con un script y se mira `git diff` antes de pasar los tests.

| PR | Unitarios (sin red) | Integración (Postgres local) | Mutaciones que tienen que morir |
|---|---|---|---|
| F1-2 | — | Ida y vuelta 0010↔0011; misma URL = 1 oferta; A y B = 1 oferta + 2 filas; FK compuesta; `CHECK` de estado (incluye `Enviado a empresa`); `intento_envio` sin ese estado → violación | Quitar `UNIQUE (id, usuario_id)` o la FK compuesta |
| F1-3 | `normalizar_url` | Aislamiento A/B byte a byte; `crear_fila` respeta huellas; **dos `transicion` concurrentes (dos conexiones) → exactamente una gana** | Quitar `usuario_id = :u`; quitar `estado = ANY(:desde)` |
| F1-4 | `traducir_ficha` con fixtures (incluidos `Enviado a empresa`, `Fecha Envio Empresa` y fichas repetidas) | Dos ejecuciones = mismas filas; el simulacro no deja filas | Recuento sin desglose por usuaria |
| F1-5a | `FUENTE_DATOS=postgres` con un doble de `notion` que explota | Alta sin Notion | Leer `FUENTE_DATOS` al importar |
| F1-5b | URL conocida → `nueva=False` y no sale en `ofertas_nuevas`; `/generar-cv` con `oferta_id` ignora el email del cuerpo | Misma oferta para A y B → 2 filas; generar con un `oferta_id` de B usa el perfil de B | Volver a buscar por empresa + puesto |
| F1-5c | Perfil y ofertas embebidos aparte | Encaje distinto por usuaria | Quitar el JOIN de `mas_parecida` |
| F1-6 | Tabla de transiciones completa con `parametrize` (cada acción × cada estado → 200/409) | Sin clave → 401; JWT → 401; ajeno = inexistente = 404; id de Notion → fila correcta; ambigua → 409 sin escribir; `bloquear-envio` dos veces → 1 éxito + 409; `revertir-envio` con otro `intento` → 409; 5xx sin texto crudo; inventario: cada secreto de `.env.example` está en `SECRETOS.md` | Saltarse `resolver_id_maquina`; revertir sin comprobar `intento` |
| F1-7 | `npm test` de los nodos; test estructural (0 Notion; cada botón con rama de error → página → Stop) | — | Dejar un nodo de Notion; quitar un Stop |
| F1-8a/b | Tests de Angular | La API solo devuelve lo propio | Quitar `usuario_id` en `listar` |
| F1-9 | Exportador con un Notion falso: solo lo posterior al corte, idempotente | — | Exportar filas de otra usuaria |

## Preguntas abiertas

- [x] **Antes de F1-10** (resuelto en D35): el perfil de Neon no tenía `cv_master_url` (Drive), teléfono, LinkedIn, `email_cv` ni texto de perfil. Con `postgres`, la CV sale sin esos datos y, sin master en Neon (con consentimiento), se genera solo con el perfil. Desde F1-5b la generación sin master se bloquea (D24). Queda decidir: subir el master a Neon y añadir los campos.

- [ ] **D18 en Fase A**: ¿se aceptan las fichas repetidas en Notion hasta el corte (recomendado: no invertir en Notion) o se añade dedup al adaptador de Notion ya? Antes de decidir, comprobar en Notion si hay fichas repetidas desde noviembre.
- [ ] ¿Cuántas fichas con varias usuarias o ambiguas hay, y aparece `Oferta recibida`? Lo dirá el primer simulacro.
- [ ] Ruta de `eliminadas.json` en su Mac (solo como argumento).
