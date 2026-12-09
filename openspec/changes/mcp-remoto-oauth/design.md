# Diseño: MCP remoto con OAuth en cv-server (`mcp-remoto-oauth`)

> Nota de tamaño: el orquestador pidió 10 bloques obligatorios (modelo de amenazas, diagramas, esquema SQL); por eso supera las 800 palabras del skill. Todo va en tablas para que se lea rápido.

## Enfoque técnico

Un **paquete nuevo `mcp_remoto/`** dentro de cv-server, en dos capas:

- **lógica pura**: sin red ni base de datos, se prueba con tests unitarios;
- **adaptadores**: Postgres, Google, el SDK `mcp` 2.3.0 y FastAPI.

`api.py` (FastAPI, que es una app ASGI, la interfaz asíncrona estándar de Python para servidores web) hace tres cosas:

- registra un **lifespan** (lo que corre al arrancar y al parar): el gestor de sesiones MCP, el ejecutor de trabajos y el barrido;
- incluye un router de consentimiento;
- monta en `/` la sub-app Starlette (Starlette es el framework sobre el que está hecho FastAPI) que genera el SDK. Va al final, así las rutas propias siempre ganan.

La generación corre **fuera de la petición**: en un hilo propio, con el estado en `trabajos_cv`. Así sobrevive a que el cliente cuelgue. La identidad sale **solo** del token: `subject` = `usuarios.id`.

Siglas que aparecen:

- **AS** (Authorization Server, servidor de autorización): emite los tokens.
- **PRM** (Protected Resource Metadata, RFC 9728): documento que dice qué AS protege `/mcp`.
- **PKCE** (Proof Key for Code Exchange): prueba de que quien canjea el código es quien lo pidió.
- **CIMD** (Client ID Metadata Document): el `client_id` es una URL https con los metadatos del cliente.
- **DCR** (Dynamic Client Registration): registro de clientes por API.
- **SSRF** (Server-Side Request Forgery): obligar al servidor a pedir URLs internas.
- **HMAC** (hash con clave secreta).

## Hechos del SDK 2.3.0 comprobados en el código fuente

| Hecho | Dónde | Consecuencia |
|---|---|---|
| `create_auth_routes` monta `/.well-known/oauth-authorization-server`, `/authorize`, `/token`, `/register` y `/revoke` **en la raíz** | `auth/routes.py` | issuer = raíz del host y montaje en `/` |
| `build_metadata` NO pone `client_id_metadata_document_supported` (el campo existe en `OAuthMetadata`) | `routes.py:170` | **Workaround**: sustituir la ruta de metadatos por una propia que sí lo anuncie, con un test que detecte si el SDK cambia |
| El SDK no trae CIMD de servidor | — | Lo implementamos nosotros dentro de `get_client()` |
| `validate_redirect_uri` exige coincidencia exacta | `shared/auth.py:187` | **Workaround**: una subclase de `OAuthClientInformationFull` acepta cualquier puerto en loopback (RFC 8252 §7.3) para Claude Code y OpenCode |
| `TokenHandler` verifica PKCE, caducidad y `redirect_uri`, pero **no** el `resource` en el canje del código ni la reutilización del código | `handlers/token.py` | El proveedor valida el `resource` (`invalid_target`) y canjea de forma atómica |
| `BearerAuthBackend` compara `AccessToken.resource` con `resource_server_url` si `validate_token_resource=True` | `bearer_auth.py` | Lo activamos: así se liga la audiencia |
| `RequireAuthMiddleware` devuelve 401 con `WWW-Authenticate: … resource_metadata=` | idem | El 401 hacia el PRM viene gratis |
| `ClientAuthenticator` compara el secreto **en claro** | `client_auth.py:113` | El secreto de los prerregistrados vive en una variable de entorno, no en la base de datos. Los clientes DCR solo pueden ser públicos |
| `watch_disconnect` cancela el handler, tanto en la ruta moderna como en la heredada; hay un ping SSE cada 15 s | `_streamable_http_modern.py:488` | Hace falta el ejecutor desacoplado |
| La sub-app Starlette trae `lifespan=session_manager.run()`, pero Starlette **no ejecuta el lifespan de una app montada** | `lowlevel/server.py:851` | El lifespan de `api.py` tiene que entrar en `session_manager.run()` |
| `TransportSecuritySettings`: un `Origin` ausente pasa; uno presente fuera de la lista da 403 y un `Host` no listado da 421 | `transport_security.py` | Lista de hosts y de orígenes sacada del entorno |
| `ToolError(msg)` → `isError=true` con `msg`; cualquier otra excepción → mensaje genérico | `mcpserver/exceptions.py` | Catálogo de errores en español y `ToolError` siempre |
| La extensión Tasks no viene en el SDK | `methods.py` | Queda fuera (ya lo dice la propuesta) |

## Decisiones de arquitectura

| # | Decisión | Elegido | Rechazado (motivo) |
|---|---|---|---|
| D1 | Organización del código | Paquete `mcp_remoto/` con el núcleo puro separado de los adaptadores; tests en `tests/test_mcp_*.py` | Módulos sueltos en la raíz (esconden un contexto entero de 10 ficheros). Llamar `mcp` al paquete (taparía al SDK) |
| D2 | Montaje | `FastAPI(lifespan=…)` + `include_router(consentimiento)` + `app.mount("/", sub_app)` al final, con el flag `MCP_REMOTO_ACTIVO` | Un segundo servicio (otra clave de máquina viajando, otro cold start). Montar en `/mcp` (los well-known tienen que estar en la raíz) |
| D3 | Formato de token | Opaco: 256 bits (`secrets.token_urlsafe(32)`), prefijos `cvmcp_at_` / `cvmcp_rt_` para detectar fugas, y en la base de datos solo el SHA-256 | JWT (Json Web Token: no se puede revocar antes de que caduque, hay que gestionar claves y no gana nada con un solo servidor) |
| D4 | Caducidades | Acceso 1 h. Refresh de 30 días que rota en cada uso, con familia (`familia_id`): si alguien reutiliza un refresh ya rotado, se revoca la familia entera | Refresh sin rotación (un robo daría acceso indefinido) |
| D5 | Audiencia | `resource` = `MCP_URL_PUBLICA + "/mcp"` en forma canónica. Si el cliente no lo manda en `/authorize`, se liga igual a nuestro único recurso. Si manda otro: `invalid_target` | Ignorar el `resource` (la spec lo exige) |
| D6 | Login de la persona | El proveedor redirige a nuestra página `/oauth/consentimiento`. Esa página pone una cookie `__Host-` atada a la solicitud y muestra qué cliente pide acceso y a qué host volverá, con el botón «Continuar con Google». Después viene el code flow de Google con PKCE, `/oauth/google/callback`, `autenticacion.verificar_token` (tal cual) y `usuarias.resolver_o_crear` (invitadas y respaldo). Se reutiliza el client ID del panel (`OIDC_AUDIENCIA`) más `GOOGLE_OAUTH_CLIENT_SECRET` y la redirect URI nueva | Un client de Google aparte (segunda audiencia en `verificar_token`). Saltarse la pantalla de consentimiento (confused deputy) |
| D7 | Clientes | Prioridad: prerregistro (JSON en el entorno, de solo lectura) > CIMD (caché en `mcp_clientes`) > DCR (`MCP_DCR_ACTIVO=0` por defecto; solo clientes públicos con `token_endpoint_auth_method=none`, se rechaza pedir secreto) | Prerregistro sembrado en la migración (los secretos acabarían en la base de datos) |
| D8 | Defensa SSRF en CIMD | Solo https y puerto 443, sin redirecciones. Antes de pedir, resolver el DNS y exigir que todas las IP sean `is_global`. Timeouts de 3 s (conexión) y 5 s (total), tope de 64 KB, JSON obligatorio, `client_id` igual a la URL, `redirect_uris` obligatorio, `auth_method=none`. Caché de 5 min a 24 h según `Cache-Control`. Lista opcional `MCP_CIMD_HOSTS_PERMITIDOS` | Fijar la IP en el transporte (más código. Queda un riesgo TOCTOU, «se comprueba una cosa y se usa otra», aceptado: el SSRF sería ciego, sin respuesta que se refleje) |
| D9 | Ejecutor | `ThreadPoolExecutor(max_workers=1)` creado en el lifespan. Cola global de 3 como máximo; si está llena, error `ocupado` | anyio/asyncio (el núcleo es síncrono y `googleapiclient` no es thread-safe). Celery o una cola externa (no hay worker gratis en Render) |
| D10 | Espera híbrida | El handler **nunca hace `await` del future**: `asyncio.wrap_future`, al cancelarse, cancelaría el trabajo encolado. Consulta `future.done()` cada 1 s hasta `MCP_ESPERA_SEGUNDOS` (20 por defecto) y emite progreso cada 5 s | `await` del future (se cancela al desconectar) |
| D11 | Idempotencia | `huella = HMAC-SHA256(MCP_HUELLA_SECRETO, usuario_id␟empresa␟puesto␟descripción␟idioma)`, con espacios normalizados. Índice único parcial mientras el trabajo está activo. Ventana de 30 min para devolver un trabajo `hecho` | SHA-256 sin clave (si la base de datos se filtra, permite confirmar el contenido por diccionario) |
| D12 | Cuota | Nuevo parámetro opcional `al_reservar` en `generar_cv_core`, encadenado con su lista `reservas`. El trabajo guarda `reserva_id`. Nueva función `cuota.cerrar_interrumpida(id)`: primero `marcar_fallida` y, si no aplica, `devolver_unidades`. Las reglas de ADR-010 no cambian | Envolver `cuota.generar` desde fuera (no expone el id) |
| D13 | Parada y arranque | `instancia` = un uuid por proceso. Un latido cada 30 s en un hilo aparte. **Al apagar**, en el lifespan (uvicorn recibe el SIGTERM y lo ejecuta con `--timeout-graceful-shutdown 20`, por debajo de los 30 s de gracia de Render): los trabajos `en_curso` de **esta** instancia pasan a `interrumpido` y se cierra su reserva. **Al arrancar**: lo mismo, pero solo para trabajos con el latido parado más de 3 min | Barrer todo al arrancar (en un deploy conviven la instancia vieja y la nueva) |
| D14 | Base de datos desde código async | El proveedor llama a funciones síncronas con `anyio.to_thread.run_sync` | Un driver async (sería una segunda pila de acceso a la base de datos) |
| D15 | Email para generar | En cada llamada se resuelve el buzón `principal` de `usuario_emails` a partir del `subject` del token; nunca sale de los argumentos | Guardar el email en el token (PII duplicada, y quitar un buzón no tendría efecto) |
| D16 | CORS | No se toca el CORS global del panel: los clientes MCP llaman servidor a servidor o son nativos. Los clientes MCP de navegador quedan sin soporte (documentado) | Abrir CORS `*` en `/token` (el middleware global ya lo bloquea en el preflight) |
| D17 | Límite por usuaria | En memoria (una sola instancia): 6 llamadas a `generar_cv` por hora y 60 a `consultar_cv` por hora, configurable | Guardarlo en la base de datos (el pool de Neon es de 2 conexiones) |

## Esquema (migraciones con `op.execute` y SQL a mano, igual que de la 0001 a la 0007)

**0008_mcp_oauth**

| Tabla | Columnas clave | Índices / FK |
|---|---|---|
| `mcp_clientes` | `client_id text PK`, `origen CHECK IN ('cimd','dcr')`, `metadatos jsonb`, `cimd_caduca_en`, `usado_en`, `creado_en` | no tiene usuaria. Los prerregistrados no están aquí |
| `mcp_codigos` (solicitud + código) | `solicitud_hash text PK`, `client_id`, `redirect_uri`, `redirect_explicito bool`, `code_challenge`, `state_cliente`, `alcances text[]`, `recurso`, `google_verifier`, `usuario_id uuid NULL`, `codigo_hash text UNIQUE NULL`, `estado CHECK IN ('pendiente','emitido','canjeado')`, `familia_id uuid NULL`, `caduca_en`, `creado_en` | `usuario_id → usuarios ON DELETE CASCADE`. Índice en `caduca_en`. TTL: la solicitud dura 10 min y el código 5 min |
| `mcp_tokens` | `hash text PK`, `tipo CHECK IN ('acceso','refresco')`, `familia_id uuid`, `usuario_id uuid NOT NULL`, `client_id`, `alcances text[]`, `recurso`, `caduca_en`, `usado_en`, `revocado_en`, `creado_en` | FK con CASCADE. Índices en `familia_id`, `usuario_id` y `caduca_en` |

Detalles:

- **Canje atómico del código**: `UPDATE … SET estado='canjeado', familia_id=:f WHERE codigo_hash=:h AND estado='emitido' AND caduca_en>now() RETURNING`. Si ese código se reutiliza, se revoca su `familia_id` (OAuth 2.1).
- **Rotación del refresh**: `UPDATE … SET usado_en=now() WHERE hash=:h AND usado_en IS NULL AND revocado_en IS NULL`. `load_refresh_token` detecta un refresh reutilizado y revoca la familia.

**0009_trabajos_cv**

- Tabla `trabajos_cv`: `id uuid PK DEFAULT gen_random_uuid()`, `usuario_id NOT NULL → usuarios ON DELETE CASCADE`, `client_id`, `huella`, `estado CHECK IN ('pendiente','en_curso','hecho','fallido','interrumpido')`, `empresa`, `puesto`, `idioma`, `reserva_id uuid → gastos_generacion ON DELETE SET NULL`, `resultado jsonb` (link, idioma, avisos), `error_codigo text`, `instancia`, `latido`, `creado_en`, `terminado_en`.
- La **descripción no se guarda**: la entrada viaja en memoria hasta el ejecutor.
- Índices:
  - `(usuario_id, creado_en DESC)`;
  - `UNIQUE (usuario_id, huella) WHERE estado IN ('pendiente','en_curso')`;
  - `(estado, latido)`.

**Limpieza perezosa (sin cron)**:

- al emitir un código o un token se borran los códigos caducados hace más de 1 día y los tokens caducados hace más de 7 días;
- al crear un trabajo se borran los vencidos: 7 d los `listo` y 24 h los `fallido`/`rechazado`/`interrumpido` (manda la spec; no hay variable `MCP_RETENCION_TRABAJOS_HORAS`).

`repositorio.borrar_cuenta` añade `trabajos_cv`, `mcp_tokens` y `mcp_codigos` a su lista explícita.

## Ficheros

| Fichero | Acción | PR |
|---|---|---|
| `docker-compose.pruebas.yml`, `scripts/bd-pruebas.sh`, `CONTRIBUTING.md` | Crear / modificar | PR-T |
| `Procfile`, `api.py` (filtro del access log), `tests/test_paridad_flask_fastapi.py` | Modificar / crear | PR0 |
| `migraciones/versions/0008_mcp_oauth.py`, `tests/test_migracion_0008.py` | Crear | PR1 |
| `mcp_remoto/{__init__,config,oauth_puro}.py` | Crear (puro) | PR2 |
| `mcp_remoto/{almacen,proveedor,consentimiento,montaje}.py`, `requirements.txt` (`mcp==2.3.0`) | Crear / modificar | PR3 |
| `mcp_remoto/cimd.py`, `mcp_remoto/clientes.py` | Crear | PR4 |
| `migraciones/versions/0009_trabajos_cv.py`, `mcp_remoto/trabajos_almacen.py` | Crear | J1 |
| `mcp_remoto/{trabajos,ejecutor}.py`, `cuota.py` (`cerrar_interrumpida`), `server.py` (`al_reservar` opcional en `generar_cv_core`) | Crear / modificar | J2 |
| `mcp_remoto/{herramientas,errores,limites}.py`, `api.py` (lifespan + montaje), `repositorio.py` | Crear / modificar | J3 |
| `docs/ADR-013-mcp-remoto-oauth.md`, `README.md`, `CHANGELOG.md` | Crear / modificar | PR6 |

## Contratos

```python
# mcp_remoto/herramientas.py: contrato de lab-a2a ampliado (link pasa a ser opcional)
class ResultadoCV(TypedDict):
    estado: Literal["hecho", "en_curso", "fallido"]
    trabajo_id: str
    link: str | None
    idioma: str | None
    avisos: list[str]
    mensaje: str            # español, listo para enseñar

generar_cv(empresa: str, puesto: str, descripcion: str, idioma: Literal["es","en"] | None = None) -> ResultadoCV
consultar_cv(trabajo_id: str | None = None) -> ResultadoCV | list[ResultadoCV]   # sin id: últimos 5 dentro de la retención (7 d listo / 24 h fallido-rechazado-interrumpido)
# server.generar_cv_core(..., al_reservar: Callable[[object], None] | None = None)
```

- **Anotaciones**:
  - `generar_cv`: `readOnlyHint=False`, `destructiveHint=False`, `idempotentHint=True` (gracias a la huella), `openWorldHint=True`;
  - `consultar_cv`: `readOnlyHint=True`.
- **Descripción de `generar_cv`**: avisa de que si el servidor está dormido tarda unos 50 s en despertar y luego 1-2 min en generar. Si la respuesta es «en curso», o si la llamada corta por tiempo, hay que llamar a `consultar_cv` sin argumentos: repetir la misma petición no cobra dos veces.
- **Errores**: catálogo en español (`errores.py`), siempre como `ToolError`. Códigos: `cuota_agotada` (con la fecha en que se renueva), `tope_mensual`, `no_invitada`, `sin_perfil_notion`, `master_ilegible`, `drive`, `modelo_no_disponible`, `byok_denegado`, `ocupado`, `limite`, `interrumpido`, `no_encontrado` (también cuando el id es de otra persona) e `interno`.
- **Nunca se pasa `CVError.message` tal cual**: `server.py:929` mete `str(e)` en el mensaje.

## Diagramas

```mermaid
sequenceDiagram
  title Conectar y autorizar
  participant C as Cliente MCP
  participant S as cv-server
  participant G as Google
  C->>S: POST /mcp (sin token)
  S-->>C: 401 WWW-Authenticate resource_metadata=/.well-known/oauth-protected-resource/mcp
  C->>S: GET PRM y /.well-known/oauth-authorization-server
  C->>S: GET /authorize (client_id, PKCE, resource, state)
  S->>S: get_client (prerregistro / CIMD), guardar solicitud
  S-->>C: 302 /oauth/consentimiento?s=…
  C->>S: navegador muestra la página de consentimiento (cookie __Host-)
  S-->>G: 302 accounts.google.com (PKCE, state=s)
  G-->>S: /oauth/google/callback?code&state
  S->>G: canje del code (secreto + verifier)
  S->>S: verificar_token + resolver_o_crear (¿invitada?)
  S-->>C: 302 redirect_uri?code&state
  C->>S: POST /token (code + verifier)
  S-->>C: access (1 h) + refresh (rotatorio)
```

```mermaid
sequenceDiagram
  title Llamada a la herramienta: camino feliz
  C->>S: tools/call generar_cv (Bearer)
  S->>S: token → usuario_id → email principal; límite; huella
  S->>S: INSERT trabajo 'pendiente' y encolar en el ejecutor
  loop cada 5 s hasta 20 s
    S-->>C: progreso «generando…»
  end
  S->>S: hilo: generar_cv_core (reserva → modelo → Drive) → 'hecho'
  S-->>C: ResultadoCV estado=hecho, link
```

```mermaid
sequenceDiagram
  title El cliente corta y luego consulta
  C->>S: generar_cv
  S-->>C: progreso…
  C--xS: desconexión (el handler se cancela, el trabajo sigue)
  S->>S: el hilo termina → 'hecho'
  C->>S: consultar_cv() o generar_cv con la misma entrada
  S-->>C: el mismo trabajo, con link y una sola reserva
```

```mermaid
sequenceDiagram
  title Arranque en frío
  C->>R: POST /mcp (Render dormido)
  R->>S: arranca el proceso (~50 s): lifespan → barrido de trabajos con el latido parado
  S-->>C: respuesta normal (si el cliente esperó)
  Note over C: si el cliente cortó, el aviso de la descripción ya explicó qué hacer
```

## Modelo de amenazas

| Amenaza | Mitigación |
|---|---|
| Confused deputy (un cliente malicioso aprovecha el consentimiento ya dado a Google) | Página de consentimiento propia siempre, con el nombre del cliente y el host de vuelta; cookie `__Host-` atada a la solicitud; `state` |
| Robo de token | Opaco, solo el hash en la base de datos; acceso de 1 h; refresh rotatorio que revoca la familia si se reutiliza; audiencia ligada; `/revoke`; los tokens nunca se loguean |
| Token de otro servicio (passthrough) | `validate_token_resource=True`; el token de Google nunca vale en `/mcp` |
| SSRF en CIMD | D8 |
| Open redirect | `redirect_uri` exacto (loopback: cualquier puerto, mismo path); los errores sin URI válida no redirigen (ya lo hace el SDK) |
| Reutilizar un código | Canje atómico, TTL de 5 min, revocar la familia, PKCE S256 |
| IDOR (acceder a un objeto ajeno cambiando su id) en trabajos | `WHERE id=:id AND usuario_id=:u`; un id ajeno da el mismo `no_encontrado`; uuid v4 |
| DNS rebinding / Origin | `TransportSecuritySettings` con `allowed_hosts`/`allowed_origins` |
| Abuso de coste | Cuota ADR-010 + límite por usuaria + cola de 3 + idempotencia |
| Fugas en logs | Filtro en `uvicorn.access` que quita el query string (hoy `/buscar-para-usuaria/progress?token=` filtraría la clave de máquina, y gunicorn no tenía access log); `privacidad.etiqueta_opaca`; para correlacionar, solo un prefijo de 8 caracteres del hash |

## Variables de entorno (solo nombres)

`MCP_REMOTO_ACTIVO`, `MCP_URL_PUBLICA`, `MCP_HOSTS_PERMITIDOS`, `MCP_ORIGENES_PERMITIDOS`, `MCP_CLIENTES` (JSON; cada secreto por referencia `secreto_var`), `MCP_DCR_ACTIVO`, `MCP_CIMD_HOSTS_PERMITIDOS`, `GOOGLE_OAUTH_CLIENT_SECRET`, `MCP_HUELLA_SECRETO`, `MCP_ESPERA_SEGUNDOS`, `MCP_TTL_ACCESO_SEGUNDOS`, `MCP_TTL_REFRESCO_DIAS`, `MCP_RETENCION_TRABAJOS_HORAS`, `MCP_LIMITE_GENERACIONES_HORA`.

Se reutilizan `OIDC_*`, `INVITADAS*` y `DATABASE_URL`. La configuración se lee al llamar, nunca al importar (como `ConfiguracionOIDC`). Con el flag activo pero sin base de datos, sin secreto o sin URL, se **falla cerrado**: no se monta nada y se loguea qué falta.

## PR0: pasar Render a uvicorn

- **Start Command**: `uvicorn api:app --host 0.0.0.0 --port $PORT --workers 1 --proxy-headers --forwarded-allow-ips='*' --timeout-graceful-shutdown 20`. uvicorn no corta las peticiones por tiempo (adiós a `--timeout 120`). Un solo worker, porque ejecutor y límites viven en memoria.
- **Test de paridad**: compara cada `(método, ruta)` de `server.app.url_map` con las rutas de `api.app`, con una lista explícita de excepciones. Además comprueba el CORS de las rutas del panel y los códigos 204: `DELETE /consentimientos/{tipo}` devuelve una tupla `("",204)`, que en FastAPI sale como 200 con JSON.
- El **filtro del access log** va en este PR.
- **Rollback**: volver el Start Command a `gunicorn server:app …`. El dashboard solo se cambia con el OK de Vero.

## Estrategia de tests

| PR | Unitarios (sin red) | Integración (Postgres local, marca `bd`) | Manual |
|---|---|---|---|
| PR-T | — | La suite `bd` entera contra el compose | `scripts/bd-pruebas.sh up` en su Mac |
| PR0 | Paridad de rutas, filtro de log | — | `/health` y el panel contra el preview de Render |
| PR1 | — | CHECKs, CASCADE al borrar la usuaria, ida y vuelta de downgrade (`bd_destructiva`) | — |
| PR2 | Hash, canonicalización del recurso, loopback, decisiones de caducidad y rotación, validación del documento CIMD | — | — |
| PR3 | Proveedor con almacén falso; casos de abuso: `aud` ajena → 401, redirect no registrado, código reutilizado → familia revocada, refresh reutilizado, no invitada → `access_denied` | Almacén real; flujo completo con `httpx` contra la app ASGI y Google simulado | — |
| PR4 | SSRF: http, IP privada, redirección, 64 KB, `client_id` distinto, timeout | Caché de CIMD | — |
| J1/J2 | Huella; transiciones; mapeo de errores; el ejecutor no se cancela al cancelar la espera | Barrido (latido parado o no), parada que cierra la reserva, una sola reserva al reintentar | — |
| J3 | Herramientas con un ejecutor falso: hecho, en curso, error del catálogo, IDOR | `/mcp` real con un token de la base de datos y el núcleo simulado | Checklist: conector en claude.ai, Claude Code (`--client-id --callback-port`), no invitada, cliente que abandona → `consultar_cv`, arranque en frío |

**PR-T**:

- `docker compose` con `pgvector/pgvector:pg18` (la misma imagen que el CI, porque la 0003 necesita pgvector), en el puerto 54329, con tmpfs y healthcheck. `DATABASE_URL_PRUEBAS=…localhost:54329…?sslmode=disable`.
- Nueva guarda en `conftest`: `bd_destructiva` solo corre si el host es localhost o se está en CI.
- Rechazados:
  - testcontainers: una dependencia más y Docker igual;
  - pytest-postgresql: necesita los binarios de Postgres y pgvector instalados en el Mac.

## Despliegue y rollout

Orden: PR-T → PR0 → (PR1 a PR4 ∥ J1 y J2) → J3 → PR6.

- Flag apagado hasta J3.
- Migraciones aditivas con `downgrade`.
- Revocación de emergencia: `DELETE FROM mcp_tokens`.

## Preguntas abiertas

- [ ] **Bloquea el criterio de éxito**: `generar_cv_core` exige que la usuaria exista en **Notion** (`server.py:887-889`, si no da 404). Una invitada que solo está en Neon no puede generar. ¿El MCP se limita a usuarias que están en Notion, o hace falta un camino por Neon (otro cambio)?
- [ ] ¿El client ID del panel en Google Cloud es de tipo «Web application», para poder añadir la redirect URI y usar el secreto?
- [ ] ¿Tiene Docker, OrbStack o colima en el Mac? Si no: `brew install postgresql@18 pgvector`.
- [ ] Resolver dependencias: `mcp` pide `sse-starlette>=3` y `starlette` reciente, y `fastapi==0.115.6` acota `starlette<0.42`. Puede obligar a subir FastAPI. Comprobarlo con `pip install --dry-run` en PR3.
- [ ] La prueba BYOK sigue sin devolverse si la generación falla (pregunta 1 de la propuesta).
- [ ] La RAM de Render gratis (512 MB) con el SDK cargado: medirla en PR3.
