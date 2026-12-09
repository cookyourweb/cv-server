# Tareas: MCP remoto con OAuth en cv-server (`mcp-remoto-oauth`)

## Reglas de trabajo (valen para TODAS las tareas)
- TDD estricto: RED (ver el test fallar por la razón correcta, no por un error de import) -> GREEN (lo mínimo) -> REFACTOR. No se relajan tests para que pasen.
- Runner: `pytest` con el venv del proyecto. Tareas de seguridad (marcadas MUT): prueba de mutación manual (romper la regla en el código, ver el test en rojo, revertir).
- Tests herméticos: tras PR-T, Postgres local; nunca `.env.local` ni BD remota.
- Commits convencionales en español, sin atribución de IA. Un commit por unidad de trabajo.
- NO push, deploy, cambio en el dashboard de Render ni migración a la BD real sin OK explícito de Verónica (`[VERO]`).
- Secretos: jamás impresos ni logueados (R38).
- Cada PR < 400 líneas cambiadas; si al aplicar se pasa, se corta.

## Decisión de la dueña (9-dic), opción A
El MCP remoto mantiene la regla de hoy: solo genera para usuarias que existen en Notion (`generar_cv_core` da 404 si no, `server.py` ~L887). Apoyar invitadas solo-Neon es OTRO cambio futuro.

## Fuera de alcance (añadido)
- Generar CV para invitadas que solo están en Neon (otro cambio).
- Todo lo ya excluido en la propuesta (token personal, Tasks, carta, plan de pago, keep-alive, rehacer d4782c3).

## PR-T: tests de BD herméticos (sin dependencias)
- [x] T.1 RED: test de la guarda de `conftest`: `bd_destructiva` se niega si el host no es localhost ni CI (R34). GREEN: guarda en `tests/conftest.py`.
- [x] T.2 `docker-compose.pruebas.yml` (`pgvector/pgvector:pg18`, puerto 54329, tmpfs, healthcheck) + `scripts/bd-pruebas.sh up|down`. Verificación: suite `bd` corre 2 veces seguidas sin `OperationalError` y sin `.env.local` (R34). `[VERO]` confirmar Docker/OrbStack/colima; si no, `brew install postgresql@18 pgvector`.
- [x] T.3 `CONTRIBUTING.md`: cómo levantar la BD de pruebas.

## PR0: Render a uvicorn (sin dependencias)
- [x] 0.1 RED: `tests/test_paridad_flask_fastapi.py` compara cada (método, ruta) de `server.app.url_map` con `api.app`, con lista explícita de excepciones, y el CORS del panel (R33). GREEN: arreglar las diferencias reales en `api.py`.
- [x] 0.2 RED: `DELETE /consentimientos/{tipo}` devuelve 204 sin cuerpo (hoy 200 con JSON en FastAPI). GREEN: `api.py` (R33).
- [x] 0.3 RED: filtro de `uvicorn.access` quita el query string (`/buscar-para-usuaria/progress?token=` no aparece en el log) (R29b, R38). MUT: quitar el filtro -> rojo. GREEN: filtro instalado en `api.py`.
- [x] 0.4 RED: test que lee `Procfile` y exige `uvicorn api:app ... --workers 1 --timeout-graceful-shutdown 20` y ningún `--timeout` por petición (R33). GREEN: `Procfile`/Dockerfile.
- [ ] 0.5 `[VERO]` Confirmar el Start Command actual del dashboard (P2), cambiarlo ella o dar OK, y probar `/health` + panel. Rollback: volver a `gunicorn server:app`.

## PR1: migración 0008 (depende de PR0, PR-T)
- [x] 1.1 RED (`tests/test_migracion_0008.py`, marca `bd`): CHECKs de `origen`/`tipo`/`estado` rechazan valores ajenos; borrar la usuaria hace CASCADE en `mcp_codigos`/`mcp_tokens`; `downgrade` ida y vuelta (`bd_destructiva`); no toca tablas existentes (R35, R9 hash). GREEN: `migraciones/versions/0008_mcp_oauth.py`.
- [ ] 1.2 `[VERO]` aplicar 0008 en Neon prod: solo tras OK y backup.

## PR2: lógica pura (depende de PR1; el código puro puede arrancar ya)
- [x] 2.1 RED: token opaco 256 bits con prefijos `cvmcp_at_`/`cvmcp_rt_`; solo se guarda SHA-256 (R9, R37). Archivo `mcp_remoto/oauth_puro.py`.
- [x] 2.2 RED: canonicalización de `resource`; ajeno -> `invalid_target`; `aud` ajena rechazada (R5, R6). MUT.
- [x] 2.3 RED: redirect exacto; loopback acepta cualquier puerto mismo path; `http://evil` no (R9b, R13). MUT.
- [x] 2.4 RED: decisiones de caducidad de código (<=10 min), rotación de refresh y reuso -> revocar familia (R8, R9). MUT.
- [x] 2.5 RED: validación del documento CIMD (client_id = URL, https, redirect_uris, tamaño) (R13).
- [x] 2.6 RED: `mcp_remoto/config.py` lee al llamar; con flag activo y falta de BD/secreto/URL no monta nada (falla cerrado) (R17, R38, R37).

## PR3: proveedor del SDK + login Google (depende de PR2). Se prevé > 400: se parte en 3a y 3b
- [x] 3.0 (primero, antes de escribir código) Dependencias: `pip install --dry-run mcp==2.3.0` contra `fastapi==0.115.6` (starlette < 0.42) y `sse-starlette>=3`. Si choca, subir FastAPI en un commit propio y correr toda la suite; medir RAM con el SDK cargado (512 MB). Sale el diff de `requirements.txt`.
### PR3a: núcleo
- [x] 3.1 RED (BD local): `mcp_remoto/almacen.py`: canje atómico de código (segundo canje falla y revoca familia); rotación de refresh (R8, R9).
- [x] 3.2 RED: `proveedor.py` authorize: sin `code_challenge` o no S256 -> `invalid_request` sin código; redirect no registrado -> error sin redirigir (R4, R9b). MUT.
- [x] 3.3 RED: token: `code_verifier` malo -> `invalid_grant`; `resource` ajeno -> `invalid_target` (R4, R5, R8). MUT.
- [x] 3.4 RED: `load_access_token` con `aud` ajena, caducado o revocado -> 401 (`validate_token_resource=True`) (R6, R3). MUT.
### PR3b: Google + montaje
- [x] 3.5 RED: `consentimiento.py`: pantalla por cliente (nombre, host de vuelta), cookie `__Host-`, `state` propio hacia Google; `state` distinto aborta (R9b, R7). Google simulado.
- [x] 3.6 RED: callback usa `autenticacion.verificar_token`; no invitada -> `access_denied` sin código; `email_verified` false rechazado (R11, R12). MUT. `[VERO]` crear/rotar client secret de Google, añadir la redirect URI nueva, confirmar tipo "Web application"; el secreto va solo a variables de entorno de Render.
- [x] 3.7 RED: metadatos PRM y AS propios con `client_id_metadata_document_supported` (test detecta si el SDK lo cambia); `registration_endpoint` ausente con DCR apagado (R1, R2).
- [x] 3.8 RED: `montaje.py`: `MCP_REMOTO_ACTIVO=0` no monta nada; `/register` -> 404; el token de Google nunca vale (R14, R17, R7).

## PR4: registro de clientes (depende de PR3b)
- [x] 4.1 RED: `cimd.py` SSRF: http, puerto != 443, IP privada, redirección, > 64 KB, `client_id` distinto, timeout -> rechazo (R13). MUT.
- [x] 4.2 RED: `clientes.py`: prioridad prerregistro > CIMD > DCR; claude.ai, Claude Code y OpenCode prerregistrados (secreto por `secreto_var`) (R13).
- [x] 4.3 RED: DCR con flag: solo públicos, rechaza pedir secreto (R14).

## J1: migración 0009 (depende de PR0, PR-T)
- [x] J1.1 RED (BD): `trabajos_cv` con estados CHECK, índice único parcial `(usuario_id, huella)` activo, `reserva_id` SET NULL, `downgrade` (R22, R35). GREEN: `0009_trabajos_cv.py` (el `trabajos_almacen.py` se difiere a J2a/J2b, donde se conoce qué funciones necesita el ejecutor). No se guarda la descripción.
- [x] J1.2 Alinear nombres de estado spec/diseño (ver Riesgos). Hecho: manda la spec. `[VERO]` aplicar 0009 en Neon prod tras OK (con backup) PENDIENTE.

## J2: ejecutor desacoplado (depende de J1). Se prevé > 400: se parte en J2a y J2b
### J2a: huella y cuota
- [x] J2.1 RED: huella HMAC con normalización; otro puesto, otra huella (R23, R37). GREEN: `mcp_remoto/huella.py` (`normalizar` NFC+casefold+espacios; HMAC leído al llamar, falla cerrado). MUT: falla abierto -> muere.
- [x] J2.2 RED: `al_reservar` en `generar_cv_core` guarda el id; a lo sumo una reserva por trabajo (R24). GREEN: `_reservada` encadenada con `reservas` (d4782c3) + `ReservaUnica`; si el gancho revienta, la reserva se cierra `fallida`. MUT: no liberar -> muere.
- [x] J2.3 RED: `cuota.cerrar_interrumpida`: `marcar_fallida` o `devolver_unidades`; fallo de Drive tras modelo -> fallido, unidades devueltas, reintento = 1 unidad neta; Notion falla no devuelve (R31). MUT. GREEN: `cerrar_interrumpida` (propaga errores de BD).
### J2b: ejecutor
- [x] J2.4 RED: `ejecutor.py` `max_workers=1`, cola 3 (`ocupado`); cancelar la espera NO cancela el trabajo (R25). GREEN: `Ejecutor` (future nunca se `await`ea) + `Latido`. MUT: cola con `>` -> muere.
- [x] J2.5 RED: latido 30 s; barrido al arrancar solo con latido > 3 min; SIGTERM marca `interrumpido` y devuelve unidades (R27). MUT. GREEN: `trabajos_almacen.interrumpir_{instancia,caducados}` + `Trabajos.{barrer,parar}`. MUT: barrido sin los 3 min y parada sin filtrar instancia -> mueren.
- [x] J2.6 RED: mismo `generar_cv` con trabajo en curso = mismo id y UNA reserva; repetido tras terminar = mismo link sin cobro (R23). GREEN: `Trabajos.pedir` (INSERT ... ON CONFLICT + ventana 30 min) y `consultar` con `usuario_id` (IDOR). MUT: ignorar el `listo` reciente -> muere.

## J3/PR5: `/mcp` (depende de PR4, J2). Se prevé > 400: J3a y J3b
### J3a: herramientas
- [x] J3.1 RED: `herramientas.py` `generar_cv`: validación (idioma fuera del enum sin gastar cuota, límites por campo); `email` como argumento se ignora o rechaza; identidad del token (R12, R18). MUT.
- [x] J3.2 RED: `consultar_cv` con id propio, sin id (lista), id ajeno/inexistente/caducado = mismo "No encuentro ese trabajo." (R19, R29). MUT.
- [x] J3.3 RED: anotaciones y descripción (arranque ~50 s, 1-2 min, cómo retomar) (R20).
- [x] J3.4 RED: `errores.py`: textos exactos por estado (R32); nunca `str(e)` de `CVError` (R31, R29b). Opción A: usuaria fuera de Notion -> `sin_perfil_notion`, sin tocar cuota.
- [x] J3.5 RED: `limites.py` rechaza antes de reservar cuota, con tiempo de espera (R21). Exención `CUOTA_EXENTAS` por identidad del token y 429/503 intactos (R30).
### J3b: transporte
- [x] J3.6 RED: `/mcp` sin sesión; sin token -> 401 con `WWW-Authenticate` al PRM (R15, R3). `transporte.py` + `montaje.py` (`stateless_http=True`, `exigir_token`); token ajeno, de otra audiencia o de Google -> 401 igual.
- [x] J3.7 RED: `Origin: https://evil.example` -> 403 aunque el token sea válido; sin Origin pasa; Host no listado rechazado (R16). MUT. `TransportSecuritySettings` desde `config.hosts_permitidos`/`origenes_permitidos`; Host no listado -> 421.
- [x] J3.8 RED: espera 20 s configurable, `en_curso` + `trabajo_id`, progreso cada 5 s (R26); lifespan de `api.py` entra en `session_manager.run()`. `espera.py` + `montaje.ciclo_de_vida`/`registrar_ciclo` (el lifespan se registra desde `montar`, no se edita a mano en `api.py`).
- [x] J3.9 RED: `DELETE /cuenta` borra `trabajos_cv`, `mcp_tokens`, `mcp_codigos`; retención y limpieza perezosa (R28). `repositorio.py` (`TABLAS_MCP`, salta las tablas que no existan) y `trabajos_almacen.borrar_vencidos` (7 d `listo`; 24 h `fallido`/`rechazado`/`interrumpido`).
- [x] J3.10 RED e2e: cliente corta a los 5 s y `consultar_cv` da `listo` con una reserva (R25). Sin ids ni tokens en logs (R29b). `tests/test_mcp_e2e.py`.
- [ ] J3.11 `[VERO]` Pruebas reales: conector en claude.ai, Claude Code (`--client-id --callback-port`), no invitada, abandono, arranque en frío. Activar flag en Render.

## PR6: documentación (depende de J3)
- [x] 6.1 `docs/ADR-013-mcp-remoto-oauth.md`, `docs/RUNBOOK-mcp-remoto.md`, `README.md`, `CHANGELOG.md`, `AGENTS.md`: decisiones, variables de entorno (solo nombres), opción A, CORS no soportado, rollback (R39).

## Cobertura de requisitos
| R | Tareas | R | Tareas |
|---|---|---|---|
| R1 | 3.7 | R22 | J1.1 |
| R2 | 3.7 | R23 | J2.1, J2.6 |
| R3 | 3.4, J3.6 | R24 | J2.2 |
| R4 | 3.2, 3.3 | R25 | J2.4, J3.10 |
| R5 | 2.2, 3.3 | R26 | J3.8 |
| R6 | 2.2, 3.4 | R27 | J2.5 |
| R7 | 3.5, 3.8 | R28 | J3.9 |
| R8 | 2.4, 3.1, 3.3 | R29 | J3.2 |
| R9 | 2.1, 2.4, 3.1 | R29b | 0.3, J3.4, J3.10 |
| R9b | 2.3, 3.2, 3.5 | R30 | J3.5 |
| R11 | 3.6 | R31 | J2.3, J3.4 |
| R12 | 3.6, J3.1 | R32 | J3.4 |
| R13 | 2.3, 2.5, 4.1, 4.2 | R33 | 0.1, 0.2, 0.4, 0.5 |
| R14 | 3.8, 4.3 | R34 | T.1, T.2 |
| R15 | J3.6 | R35 | 1.1, J1.1 |
| R16 | J3.7 | R36 | MUT en 2.2-2.4, 3.2-3.4, 3.6, 4.1, J2.3, J2.5, J3.1, J3.2, J3.7 |
| R17 | 2.6, 3.8 | R37 | 2.1, 2.6, J2.1 |
| R18 | J3.1 | R38 | 0.3, 2.6, 3.6 |
| R19 | J3.2 | R39 | reglas de trabajo, 6.1 |
| R20 | J3.3 | R21 | J3.5 |

## Orden y paralelismo
PR-T y PR0 en paralelo (PR1 y J1 esperan a ambos). Después: cadena PR1 -> PR2 -> PR3a -> PR3b -> PR4 en paralelo con J1 -> J2a -> J2b. PR2 (puro) puede arrancar antes que PR1. J3a y J3b esperan a PR4 y J2b. PR6 al final.

## Review Workload Forecast
| PR | Líneas estimadas |
|---|---|
| PR-T | ~120 |
| PR0 | ~220 |
| PR1 | ~200 |
| PR2 | ~300 |
| PR3a / PR3b | ~330 / ~330 (más `requirements.txt`) |
| PR4 | ~300 |
| J1 | ~180 |
| J2a / J2b | ~250 / ~300 |
| J3a / J3b | ~330 / ~330 |
| PR6 | ~150 |
Total ~3.0k líneas en 14 PRs. PR3, J2 y J3 salen sobre 400 en una pieza, por eso están partidos.
- Chained PRs recommended: Yes
- 400-line budget risk: Medium (High si no se parten PR3, J2, J3; si 3.0 obliga a subir FastAPI, PR3a sube)
- Decision needed before apply: Yes. Con `ask-on-risk`: confirmar cadena de PRs (ya planificada) y las respuestas de abajo antes de PR-T/PR0.

## Preguntas abiertas para Verónica
1. BYOK de prueba: si la generación falla, ¿se devuelve la prueba gastada? (hoy NO; se mantiene).
2. ¿Qué Start Command tiene HOY el dashboard de Render?
3. ¿El client ID de Google del panel es tipo "Web application"?
4. ¿Hay Docker/OrbStack/colima en su Mac para PR-T? (si no, `brew install postgresql@18 pgvector`).

## Riesgos de coherencia detectados
- Spec y diseño difieren en estados (spec: `en_cola/generando/listo/rechazado`; diseño: `pendiente/en_curso/hecho`, sin `rechazado`) y en retención (spec 7 días/24 h; diseño 48 h). J1.2 los alinea; por defecto manda la spec.
