# Diseño: migrar ofertas y candidaturas de Notion a Neon, ya multiusuaria (`migracion-notion-neon`)

> Nota de tamaño: el orquestador pidió seis bloques obligatorios: DDL, puertos, n8n, copia y corte, enlaces viejos y tests por PR. Por eso este diseño supera las 800 palabras del skill. Casi todo va en tablas para que se lea rápido.

## Enfoque técnico

La propuesta (`sdd/migracion-notion-neon/proposal`) plantea ensayo + corte único, sin doble escritura (ADR-005). Esto se traduce en tres capas dentro de cv-server:

- **Esquema `0011`**, aditivo. Crea un catálogo global y una capa por usuaria, y no toca ninguna tabla existente.
- **Repositorios**: el catálogo no tiene dueña. La capa personal está atada a una `usuario_id` desde el constructor, igual que `RepositorioDeUsuaria` (`repositorio.py:3-6`).
- **Un puerto con dos adaptadores** (Notion y Postgres). Se elige con `FUENTE_DATOS`, que se lee **en cada llamada** y nunca al importar, como `base_de_datos.configurada()` (`base_de_datos.py:52-54`). Así, el corte y la vuelta atrás consisten en cambiar una variable en Render.

Ni n8n ni el panel ven nunca la base de datos: hablan con cv-server por HTTP. n8n usa la clave de máquina (`api.py:157-161`) y el panel, el JWT de Google (`api.py:179-199`). Las rutas nuevas van solo en FastAPI, porque Render ya arranca `uvicorn api:app` (`Procfile:1`).

Siglas: **RLS** (Row-Level Security, filtros por fila que aplica el propio Postgres). **FK** (foreign key, clave ajena). **DDL** (Data Definition Language, las sentencias que crean tablas). **HNSW** (el índice de vecinos cercanos de pgvector).

## Hechos del código que condicionan el diseño

| Hecho | Dónde | Consecuencia |
|---|---|---|
| Los enlaces de los correos solo llevan `?id=<pageId>`, sin el email de la destinataria | `nodes/code-preparar-email-notificacion.js:40-42`, `code-preparar-email-carta-cv.js:48`, `code-extraer-id.js:1-3` | El destinatario **no llega** en la petición: hace falta una tabla de mapeo (D9) |
| Hoy cada ficha se crea con **una sola** usuaria en la relación | `notion.py:602-603` (`crear_oferta_en_notion`) | Una ficha con varias usuarias solo puede venir de una edición a mano. Se esperan ~0 casos, y el simulacro los cuenta |
| El correo ya elegía a quién mandarse con `Email Enviado`, y si no había, con `Email usuario` | `code-preparar-email-notificacion.js:15-18`, `code-preparar-email-carta-cv.js:22-23` | Es la regla para desempatar una ficha con varias usuarias en la copia |
| El texto embebido de la oferta es puesto + empresa + descripción, sin nada del perfil | `encaje_semantico.py:147-149` | Hay un vector por oferta y modelo, y vive en el catálogo |
| `puntuacion.py` embebe el perfil y las ofertas en un solo lote | `puntuacion.py:76-85` | Se separa en dos: perfil por un lado y ofertas sin vector por otro |
| `mas_parecida` compara solo contra las ofertas de la misma usuaria | `vectores.py:48-56` | Se mantiene con un JOIN a sus filas personales |
| `embeddings_oferta` tiene la clave `(usuario_id, notion_page_id)` | `0010_embeddings_clave_usuaria.py:21` | La copia lleva los vectores a través de `ofertas_notion`. La tabla se borra en F1-11 |
| Estados válidos: Pendiente, Aprobado, En proceso, Enviado, Entrevista, Rechazado, Descartado, Caducada, Contactada directamente | `puente.py:46-47` | `CHECK` en `ofertas_usuaria.estado` |
| Los campos que edita el panel están en `puente.py` | `puente.py:52-81` | Mapa campo a campo para la copia y para el `PATCH` |
| El aislamiento se hace en la app y lo vigilan dos tests: uno textual y otro sembrado | `tests/test_sql_con_dueno.py:15-40`, `tests/test_aislamiento_usuarias.py:32-92` | Se amplían. El test sembrado falla si aparece una tabla nueva con `usuario_id` sin cubrir |
| La regla del MCP exige que la usuaria esté en Notion | `mcp_remoto/herramientas.py:91,137-139`, `servicios.py:25-27`, `errores.py:22,54` | F1-5a la cambia a «está en `usuarios` con perfil» |
| La búsqueda de usuaria del CV y de la carta va contra Notion | `server.py:942-944` y `:1332-1334` | F1-5a, detrás del puerto |
| Pool de Neon: 2 conexiones, PgBouncer | `base_de_datos.py:42-49` | Pesa en contra de RLS (D2) y de que n8n conecte directo a la base (D4) |

## Decisiones de arquitectura

| # | Decisión | Elegido | Rechazado (motivo) |
|---|---|---|---|
| D1 | Puerto y adaptadores | Un módulo `fuente_datos.py` con dos `Protocol` (`FuenteUsuarias`, `FuenteOfertas`) y `fuente()`, que lee `FUENTE_DATOS` en cada llamada. Valor desconocido → excepción (falla cerrado). Adaptadores: `fuente_notion.py`, un envoltorio fino sobre `notion.py` sin lógica nueva, y `fuente_postgres.py`, sobre los repositorios. Los llamadores (`server.py`, `puntuacion.py`, `encaje_core.py`, `rutas_encaje.py`, `notion_resumen.py`, `mcp_remoto/servicios.py`) solo conocen el puerto | `if FUENTE_DATOS` repartidos por cada ruta (12 sitios que pueden divergir y que habría que borrar uno a uno en F1-11). Leerlo al importar (la vuelta atrás exigiría redeploy y los tests no podrían cambiarlo) |
| D2 | Cómo se aísla a cada usuaria | **En la app**, en tres niveles: (1) `RepositorioCandidaturas(conexion, usuario_id)` sin ningún método que reciba otra usuaria; (2) FK compuestas que hacen imposible, en la base, enlazar una fila con la de otra usuaria; (3) los dos tests de guardia ampliados con mutación. **RLS: rechazada para la Fase 1** | RLS. Motivos: (a) con PgBouncer en modo transacción, un `SET app.usuario_id` de sesión salta de una petición a otra; obligaría a usar `SET LOCAL` en cada transacción, también dentro de `transaccion()`; (b) la dueña de la tabla salta RLS si no hay `FORCE`, y migraciones y app usan el mismo rol, así que haría falta un segundo rol y una segunda `DATABASE_URL`; (c) las rutas de máquina (búsqueda, puntuación) cruzan inquilinas por diseño, y necesitarían `BYPASSRLS` igual; (d) duplica una garantía que los tests ya prueban. **Se revisa antes de pasar de 5 invitadas o al empezar la Fase 2**, como defensa en profundidad |
| D3 | Repositorios | `catalogo_ofertas.py`: `CatalogoOfertas(conexion)` con `upsert_por_url`, `conocidas(urls)`, `vector(oferta_id, modelo)` y `guardar_vector`, **sin ningún listado**. `repositorio_candidaturas.py`: `RepositorioCandidaturas(conexion, usuario_id)`. Toda lectura de una oferta por parte de una usuaria pasa por `JOIN ofertas_usuaria ... WHERE ou.usuario_id = :u` | Un único repositorio con `usuario_id` opcional (un `None` olvidado lo leería todo) |
| D4 | Cómo deja n8n de hablar con Notion | **HTTP a cv-server con la clave de máquina** (lo que ya fija ADR-005) | Nodo Postgres de n8n directo a Neon. Motivos: la credencial vería a todas las usuarias, sin repositorio ni tests de aislamiento; SQL fuera de la suite de pytest; acoplaría n8n al esquema; gastaría las 2 conexiones del pool |
| D5 | Normalización de la URL | Función Python pura `normalizar_url` en `catalogo_ofertas.py`: esquema y host en minúsculas, sin `www.`, sin fragmento, sin parámetros de rastreo (`utm_*`, `gclid`, `fbclid`, `trk*`, `refId`, `trackingId`), con el resto de la query ordenado y sin barra final. Sin URL: `sin-url:` + sha256(empresa␟puesto␟descripción normalizados). Se guarda en `url_normalizada text NOT NULL UNIQUE` | Una función SQL o una columna generada (la misma lógica en dos lenguajes, y el script de copia la necesita en Python) |
| D6 | Datos públicos frente a correcciones de la usuaria | El catálogo guarda lo que trajo la fuente. Lo que la usuaria edita de un campo público (empresa, puesto, descripción, contacto...) va a `ofertas_usuaria.correcciones jsonb`, limitado a una lista blanca, y la lectura las superpone | Editar el catálogo (la corrección de A cambiaría lo que ve B) |
| D7 | Embeddings | Tabla `ofertas_embeddings (oferta_id, modelo)` con `huella`. Un vector solo se recalcula si cambió la `huella`. `posible_duplicada` busca el vecino más cercano entre las ofertas **con fila personal de esa usuaria** | Seguir con un vector por usuaria (paga el mismo embedding N veces) |
| D8 | Estado desconocido o usuaria sin cuenta en la copia | El simulacro **se detiene** y da la lista. No se inventa nada | Mapear a `Pendiente` en silencio (se perdería información de verdad) |
| D9 | Enlaces de correos viejos | `ofertas_notion` tiene una sola fila por página y apunta a **la fila personal que recibió el correo** (ver la sección «Enlaces viejos») | Pedir el email en el enlace (los correos ya enviados no lo llevan) |
| D10 | Rutas nuevas | `rutas_ofertas.py` (APIRouter) incluido en `api.py`. **No se añaden a Flask**. Si el test de paridad lo pide, van a su lista de excepciones | Duplicar en `server.py` (Render ya no lo ejecuta) |
| D11 | `actualizado_en` | Trigger `tocar_actualizado_en` en `ofertas_usuaria` y `candidaturas` | Que lo ponga cada `UPDATE` de la app (`exportar_a_notion.py` depende de que nunca se olvide) |
| D12 | Corte visible | `/health` añade `fuente_datos` | Fiarse de lo que diga el panel de Render |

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
    'Enviado','Entrevista','Rechazado','Descartado','Caducada','Contactada directamente')),
  encaje integer, avisos text[] NOT NULL DEFAULT '{}', correcciones jsonb NOT NULL DEFAULT '{}',
  notas text, fase text, seguimiento date, fecha_entrevista date, formato_tecnico text,
  palabras_clave text, verificada boolean NOT NULL DEFAULT false, link_prep text,
  creado_en timestamptz NOT NULL DEFAULT now(), actualizado_en timestamptz NOT NULL DEFAULT now(),
  UNIQUE (usuario_id, oferta_id),
  UNIQUE (id, usuario_id));                          -- destino de las FK compuestas
CREATE INDEX ON ofertas_usuaria (usuario_id, estado, creado_en DESC);
CREATE INDEX ON ofertas_usuaria (oferta_id);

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

Detalles:

- **`ON DELETE RESTRICT` en `oferta_id`**: borrar algo del catálogo nunca se lleva por delante la fila personal de nadie.
- **Eliminar desde el panel** borra la fila personal y escribe `huellas_eliminadas`. Restaurar recrea la fila a partir de la copia.
- **`downgrade`**: hace `DROP` de las tablas nuevas en orden inverso. Se niega si `ofertas_usuaria` tiene filas de más de una usuaria, igual que hace `0010`.
- **Guardias**: `test_aislamiento_usuarias.TABLAS_SEMBRADAS` suma `ofertas_usuaria`, `candidaturas`, `documentos`, `eventos` y `huellas_eliminadas`. `ofertas_notion` va a `FUERA_DE_ALCANCE`, con el motivo «mapeo de migración; se resuelve solo por la ruta de máquina» y su test propio.

## Interfaces / contratos

```python
# fuente_datos.py
class FuenteUsuarias(Protocol):
    def perfil_por_email(self, email: str) -> dict | None: ...      # server.py:942/1332, MCP
    def activas(self) -> list[dict]: ...                            # api.py:290 /usuarios, puntuacion
class FuenteOfertas(Protocol):
    def crear_para_usuaria(self, usuario_id, oferta: dict, idioma: str) -> str: ...  # devuelve un id opaco
    def buscar_de_usuaria(self, usuario_id, empresa: str, puesto: str) -> dict | None: ...
    def guardar_link_cv(self, usuario_id, empresa, puesto, link, nombre) -> bool: ...
    def por_puntuar(self, usuario_id, limite: int) -> list[dict]: ...
    def escribir_encaje(self, usuario_id, id_oferta: str, encaje: int, avisos: list[str]) -> None: ...
    def leer_de_usuaria(self, usuario_id, ids: list[str]) -> dict: ...  # rutas_encaje
def fuente() -> tuple[FuenteUsuarias, FuenteOfertas]   # lee FUENTE_DATOS en cada llamada

# repositorio_candidaturas.py
class RepositorioCandidaturas:
    def __init__(self, conexion, usuario_id): ...
    def crear_fila(self, oferta_id, encaje=None, avisos=()) -> uuid | None   # None si ella la eliminó
    def leer(self, oferta_usuaria_id) -> dict | None      # ajena o inexistente → None
    def listar(self, estados=None, limite=200) -> list[dict]
    def cambiar_estado(self, oferta_usuaria_id, estado) -> bool
    def editar(self, oferta_usuaria_id, cambios: dict) -> bool       # públicos → correcciones
    def eliminar(self, ids) -> list; def restaurar(self, ids) -> list
    def registrar_candidatura(self, oferta_usuaria_id, **campos) -> uuid
```

**Rutas para n8n** (F1-6, con la clave de máquina; sin clave → 401; un token MCP o de Google no entra):

| Ruta | Sustituye a (nodo de n8n) |
|---|---|
| `GET /usuarias/activas` | Notion — Query usuarios activos |
| `POST /ofertas/conocidas {urls}` → las que ya están en el catálogo | Notion - Ofertas existentes |
| `POST /crear-oferta` (pasa a crear la fila de catálogo y la personal; devuelve `oferta_usuaria_id`) | Notion - Crear Oferta, Obtener Datos Recién Creada |
| `GET /ofertas-usuaria/{id}` | Obtener Datos Oferta / Mandar |
| `POST /ofertas-usuaria/{id}/estado {estado}` | Marcar Aprobado / En Proceso / Descartado / Enviado a empresa |
| `GET /candidaturas/aprobadas` | Notion - Buscar Aprobadas |
| (ninguna: lo escribe `generar_cv_core`) | Notion - Guardar Link CV |

- **`{id}`** acepta un uuid o un id de Notion (32 hex, con guiones o sin ellos, vía `notion.normalizar_id`). `resolver_id_maquina(conexion, valor)` devuelve `(usuario_id, oferta_usuaria_id)` o `None`, y la escritura se hace después con `RepositorioCandidaturas(conexion, dueña)`.
- **Una ficha ambigua** responde 409 `ambigua`, y n8n avisa al admin por la rama de error que ya existe (`code-preparar-email-error*.js`).
- **Lo inexistente** responde 404, idéntico en todos los casos.
- **`test_sql_con_dueno.EXCEPCIONES`** recibe dos entradas justificadas: la resolución de id a dueña y `conocidas` (catálogo global).

**Rutas del panel** (F1-8, con el JWT de Google): `GET /candidaturas`, `PATCH /candidaturas/{id}`, `POST /candidaturas/eliminar`, `POST /candidaturas/restaurar`, `GET /candidaturas/eliminadas` y `GET /opciones`. Son el mismo contrato que `puente.py:8-12`, así que el panel cambia la URL base, no el modelo.

## Enlaces viejos (el riesgo abierto)

**La petición no trae el email de la destinataria**: solo `id` (ver la tabla de hechos). Solución:

1. Al copiar, cada página genera una fila en `ofertas_notion`.
   - **Una usuaria en la relación**: su fila personal.
   - **Sin relación**: la fila de Verónica.
   - **Varias usuarias**: la de la usuaria cuyo email coincide con `Email Enviado` o, si no hay, con `Email usuario` de la página. Es la misma regla que usaba n8n para elegir destinataria.
   - **Si no coincide ninguna, o coinciden varias**: `ambigua = true` y `oferta_usuaria_id = NULL`. Las demás usuarias de esa página conservan su fila personal; solo pierden el enlace viejo.
2. La ruta de máquina resuelve el id de Notion con `ofertas_notion` y, si la ficha es ambigua, responde 409, no hace nada y avisa al admin.
3. Los correos nuevos (F1-7) llevan `oferta_usuaria_id`, que es un uuid, así que `ofertas_notion` solo hace falta para lo enviado antes del corte. Se conserva hasta H2 + 30 días y después se puede borrar.

## Script de copia `scripts/migrar_notion.py` (F1-4)

- **Entrada**:
  - `NOTION_TOKEN_LECTURA`: una integración con permiso de lectura solamente.
  - `--destino` (URL de la rama de Neon).
  - `--simulacro` (todo dentro de una transacción que termina en `ROLLBACK`) o `--aplicar`.
  - `--informe salida.json`.
  - `--veronica-email`.
- **Núcleo puro**: `traducir_ficha(pagina, mapa_usuarias, veronica_id) -> FilasFicha`. Se prueba sin red.
- **Mapa de usuarias**: página «Usuarios» → `notion.emails_de_usuario` → `usuarias.id_por_emails` (`usuarias.py:105-112`).
- **Upserts idempotentes**, en este orden:
  1. `ofertas` por `url_normalizada`. En las fusiones gana la ficha con `last_edited_time` más reciente, y las diferencias se guardan en `correcciones` de las filas perdedoras.
  2. `ofertas_usuaria` por `(usuario_id, oferta_id)`.
  3. `ofertas_notion` por página.
  4. `candidaturas` si `Estado ∈ {Enviado, Entrevista, Rechazado, Contactada directamente}` o si hay `Fecha envio`, `Via envio` o `Email Enviado`.
  5. `documentos`: `Link CV Drive`/`CV usado` → `cv`; `Carta Enviada`/`Aviso autónoma` → `carta`.
  6. `eventos`: uno por fecha presente.
  7. `huellas_eliminadas` desde `eliminadas.json` (se le pasa la ruta como argumento).
- **Vectores**: `INSERT INTO ofertas_embeddings SELECT … FROM embeddings_oferta e JOIN ofertas_notion n ON n.notion_page_id = replace(e.notion_page_id,'-','') … ON CONFLICT DO NOTHING`. El informe cuenta los copiados y los que quedaron sin mapear.
- **Informe y código de salida**:
  - fichas, papelera, URLs distintas = filas de `ofertas`;
  - fichas × usuarias = filas de `ofertas_usuaria`, menos las fusiones del mismo par usuaria/URL, que se informan;
  - desglose por estado y por usuaria;
  - sin relación, varias usuarias, ambiguas, estados desconocidos y vectores.
  - Sale con un código distinto de 0 si algo no cuadra o si hay un caso D8.
- **`exportar_a_notion.py`** (F1-9): solo las filas de Verónica con `actualizado_en > --corte`. Con mapeo → `PATCH` de la página; sin mapeo → crea la página con la relación `Usuario` y guarda el id en `ofertas_notion`, así que repetirlo no duplica. Usa el token de escritura del gestor de contraseñas, solo en local. Tiene `--simulacro`.

## Runbook del corte (F1-10)

Un domingo por la tarde. «V» = Verónica, «A» = la agente.

| # | Quién | Paso | Comprobación / abortar |
|---|---|---|---|
| T-7 | V | `pg_dump` + rama de Neon `pre-0011`; aplicar `0011` en producción (no cambia nada mientras `FUENTE_DATOS=notion`) | `alembic current` = 0011 |
| T-1 | A | Simulacro sobre una rama nueva de Neon | Código 0 e informe revisado con V |
| 1 | V | Pausar el workflow de n8n | No hay ejecuciones en curso |
| 2 | V | Rama de Neon `pre-corte` + exportación de Notion | — |
| 3 | A | `migrar_notion.py --aplicar` contra producción | Código distinto de 0 → `TRUNCATE` de las tablas nuevas, reanudar n8n, fin |
| 4 | A+V | 10 fichas al azar comparadas campo a campo | Si una no cuadra → abortar como en el 3 |
| 5 | V | Render: `FUENTE_DATOS=postgres`, quitar `NOTION_TOKEN` y redeploy | `/health` → `fuente_datos: postgres` |
| 6 | V | n8n: importar el workflow nuevo y borrar la credencial «Notion account» | La ejecución manual no toca `api.notion.com` |
| 7 | V | Notion: la integración se queda solo con «Read content»; el token de escritura, al gestor de contraseñas | Un `PATCH` de prueba → 403 |
| 8 | A+V | Humo: enlace viejo de Aprobar con un `pageId` real; el panel solo muestra lo suyo | — |
| 9 | V | Reanudar n8n | La búsqueda de las 9:00 del día siguiente crea filas en Postgres |

**Vuelta atrás (7 días)**:

1. `FUENTE_DATOS=notion` y volver a poner el token en Render.
2. Reimportar `workflows/PROD/backups/<previo>`.
3. Ejecutar `exportar_a_notion.py --corte <hora del paso 5>`.

## Ficheros

| Fichero | Acción | PR |
|---|---|---|
| `migraciones/versions/0011_catalogo_y_capa_usuaria.py`, `tests/test_migracion_0011.py`, `tests/test_aislamiento_usuarias.py` | Crear / ampliar | F1-2 |
| `catalogo_ofertas.py`, `repositorio_candidaturas.py`, `tests/test_repositorio_candidaturas.py`, `tests/test_sql_con_dueno.py` | Crear / ampliar | F1-3 |
| `scripts/migrar_notion.py`, `tests/fixtures/notion/*.json`, `tests/test_migrar_notion.py` | Crear | F1-4 |
| `fuente_datos.py`, `fuente_notion.py`, `fuente_postgres.py` (usuarias), `server.py:553-563,942,1332,1810`, `api.py:290`, `mcp_remoto/{herramientas,servicios,errores,trabajos}.py` (`sin_perfil`) | Crear / modificar | F1-5a |
| `fuente_postgres.py` (ofertas), `server.py:1169,1609-1680,936,1326` | Modificar | F1-5b |
| `puntuacion.py`, `vectores.py`, `encaje_core.py`, `rutas_encaje.py`, `notion_resumen.py` | Modificar | F1-5c |
| `rutas_ofertas.py` (máquina), `api.py` (`include_router`, `/health`) | Crear / modificar | F1-6 |
| buscartrabajo `workflows/PROD/workflow.json`, `nodes/*.js` (los enlaces con `oferta_usuaria_id`) | Modificar | F1-7 |
| `rutas_ofertas.py` (panel), panel-empleo `ofertas/*` (sin `desde-notion.ts`) | Modificar | F1-8a/b |
| `docs/RUNBOOK-corte-notion.md`, `scripts/exportar_a_notion.py` | Crear | F1-9 |
| `fuente_notion.py`, las escrituras de `notion.py`, `embeddings_oferta` (migración `0012`) | Borrar | F1-11 |

## Estrategia de tests

Todo con TDD estricto. Los tests de base de datos usan `docker-compose.pruebas.yml` (pgvector), y los destructivos solo corren con `ALLOW_DESTRUCTIVE_DB_TESTS=1`. La suite nunca llama a Notion, Drive ni a un LLM. **Mutación**: la mutación se aplica con un script y se mira `git diff` antes de pasar los tests (lo mismo que en `mcp-remoto-oauth`).

| PR | Unitarios (sin red) | Integración (Postgres local) | Mutaciones que tienen que morir |
|---|---|---|---|
| F1-2 | — | Ida y vuelta 0010↔0011 con foto del esquema; misma URL dos veces = 1 oferta; A y B = 1 oferta + 2 filas personales; candidatura de A apuntando a la fila de B → violación de la FK; `CHECK` de estado; `ofertas_notion` ambigua sin fila | Quitar `UNIQUE (id, usuario_id)` o la FK compuesta |
| F1-3 | `normalizar_url` (rastreo, www, barra final, sin URL) | A no lee, no edita, no elimina ni restaura nada de B, y la foto de B queda idéntica byte a byte; A no ve una oferta del catálogo sin fila suya; `crear_fila` respeta `huellas_eliminadas` | Quitar `usuario_id = :u`; quitar el JOIN; `correcciones` que escriben en el catálogo |
| F1-4 | `traducir_ficha` con fixtures: sin usuaria, dos usuarias, misma URL, usuaria sin cuenta (se detiene), papelera, estado desconocido (se detiene), desempate por `Email Enviado` | Dos ejecuciones = mismas filas; los vectores se copian; el simulacro no deja ninguna fila | Recuento que no compara por usuaria; upsert sin `ON CONFLICT` |
| F1-5a | Con `FUENTE_DATOS=postgres`, un doble falso de `notion` que **explota** si se le llama; valor desconocido → error; MCP `sin_perfil` | Alta sin Notion | Leer `FUENTE_DATOS` al importar |
| F1-5b | Una URL conocida no se vuelve a embeber (el doble falso cuenta las llamadas) | Misma oferta para A y B → 2 filas con puntuaciones distintas; la huella de A no afecta a B | Saltarse el filtro de huellas |
| F1-5c | Perfil y ofertas embebidos aparte; la duplicada solo dentro de sus filas | Encaje distinto por usuaria | Quitar el JOIN de `mas_parecida` |
| F1-6 | — | Sin clave → 401; JWT o token MCP → 401; inexistente y ajena → el mismo 404; id de Notion → la fila correcta; ambigua → 409 sin escribir | Saltarse `resolver_id_maquina` |
| F1-7 | `npm test` de los nodos; test estructural: 0 URLs `api.notion.com`, 0 credenciales de Notion, todo HTTP con la credencial de la clave de máquina; guardián de diferencias de la spec 008 | — | Dejar un nodo apuntando a Notion |
| F1-8a/b | Tests de Angular (servicio con un HTTP falso) | La API solo devuelve lo propio; restaurar con huella | Quitar `usuario_id` en `listar` |
| F1-9 | Exportador con un cliente de Notion falso: solo las filas posteriores al corte, idempotente | — | Exportar filas de otra usuaria |

## Preguntas abiertas

- [ ] **Comprobar en F1-7**: este diseño se leyó sobre una copia local de `buscartrabajo` donde todavía no aparecen #14-#16 («Mandar Empresa» sigue siendo un GET directo, `code-preparar-email-carta-cv.js:48`). El contrato que se fija aquí (`id` en la query, tanto en el GET como en el POST) vale para los dos casos, pero F1-7 tiene que partir de `develop` con #14-#16 ya dentro.
- [ ] ¿Cuántas fichas tienen varias usuarias o están ambiguas? Lo dirá el primer simulacro. Si salen más de 0, Verónica decide caso por caso antes del corte.
- [ ] La ruta de `eliminadas.json` en su Mac para la copia (no se lee ningún secreto: solo la pasa como argumento).
