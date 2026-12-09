# apply-progress: mcp-remoto-oauth (slice PR-T)

Rama `mcp/pr-t-bd-hermetica` (desde `fix/cuota-devolver-si-falla-tras-modelo`).

- [x] T.1 Guarda en `conftest.py`: tests `bd_destructiva` abortan (exit 3) si el host no es localhost/127.0.0.1 ni CI. RED visto (2 fallos: el test destructivo intentaba correr contra host remoto). Mutaciones M1 (guarda off), M2 (startswith), M3 (siempre local): cada una mata 2 tests. Test nuevo: `tests/test_guarda_bd_local.py`.
- [x] T.2 `docker-compose.pruebas.yml` + `scripts/bd-pruebas.sh up|down|url`. Sin Docker en marcha (colima roto: falta lima) cae a Postgres.app (pg19 + pgvector 0.8.7) en 127.0.0.1:54329, fsync off. Grupo `bd`: 279 passed en 18 s, dos veces seguidas, sin OperationalError.
- [x] T.3 `CONTRIBUTING.md`: seccion "The test database".
- CI: `.github/workflows/tests.yml` ya tenia service container pgvector pg18; sin cambios.

Suite completa contra BD local: 1604 passed, 2 failed, 61 s. Los 2 fallos (`tests/test_yo_modos.py`) tambien fallan en la base d4782c3 con BD local (1599 passed, 2 failed) y pasan en aislamiento: dependencia de orden preexistente, no tocada.

Tests existentes modificados: ninguno.

# apply-progress: slice PR0 (Render a uvicorn)

Rama `mcp/pr0-uvicorn` (desde `mcp/pr-t-bd-hermetica`). 4 commits, ~380 lineas.

- [x] 0.1 `tests/test_paridad_flask_fastapi.py`: rutas Flask vs FastAPI con listas de excepcion explicitas + matriz CORS (4 origenes x 18 rutas x GET/preflight). RED: `/` no existia en FastAPI y el CORS difería (FastAPI anunciaba metodos a origenes ajenos, CORS global, `localhost:4200` por defecto). GREEN en `api.py`: portada `/` (sin cache) y CORS propio que reutiliza `server._origen_permitido`/`_RUTAS_CON_CORS`. MUT: quitar `_origen_permitido` -> 40 rojos; renombrar `/` -> 3 rojos.
- [x] 0.2 `DELETE /consentimientos/{tipo}` -> 204 sin cuerpo (antes 200 con `["",204]`). `tests/test_consentimiento_borrar_204.py`. RED: 200 != 204.
- [x] 0.3 Filtro `_QuitarQueryString` en `uvicorn.access` (api.py) + test de punta a punta con uvicorn real. MUT: no instalar el filtro -> 4 rojos; no cortar el `?` -> 3 rojos.
- [x] 0.4 `Procfile` y `Dockerfile` con `--workers 1 --timeout-graceful-shutdown 20` (Procfile ademas `--proxy-headers --forwarded-allow-ips='*'`); `tests/test_procfile_uvicorn.py` (incluye CHANGELOG con comando y rollback). MUT: `--workers 2` y `--timeout 60` -> rojo.
- [ ] 0.5 `[VERO]` pendiente: cambiar el Start Command del dashboard (texto en CHANGELOG).

Diferencias de paridad: Flask-only `GET /static/{filename}` (no hay carpeta static; excepcion). FastAPI-only: `/docs`, `/redoc`, `/openapi.json`, `/docs/oauth2-redirect`, `/buscar-para-usuaria/progress`, `/resumen-pendientes` (excepciones declaradas). Corregidas: `/` y CORS. Comportamiento cambiado: FastAPI ya no añade `localhost:4200` solo (hace falta `CORS_ORIGENES`, como Flask).
Tests existentes modificados: ninguno.
Suite completa: 1761 passed, 3 skipped, 2 failed en 62 s; los 2 rojos son los flaky conocidos de `test_yo_modos.py`.

# apply-progress: slice PR1 (migracion 0008)

Rama `mcp/pr1-migracion-0008` (desde `mcp/pr0-uvicorn`). ~230 lineas.

- [x] 1.1 `migraciones/versions/0008_mcp_oauth.py` (`mcp_clientes`, `mcp_codigos`, `mcp_tokens`; SQL a mano con IF NOT EXISTS; downgrade que borra las 3) + `tests/test_migracion_0008.py` (9 tests, 1 destructivo). RED: 8 rojos por `NoSuchTable`/relacion inexistente. CHECK de `origen`/`estado`/`tipo`, UNIQUE de `codigo_hash` (admite NULL), FK a `usuarios` ON DELETE CASCADE en codigos y tokens, indices de caducidad/familia/usuario, y ninguna columna con secreto en claro (solo `hash`, `solicitud_hash`, `codigo_hash`). El test destructivo baja a 0007, hace foto de columnas/CHECK/FK/indices de las tablas existentes, sube y exige que sean identicas.
  MUT (todas en rojo): CHECK origen, CHECK tipo, CHECK estado -> 1 rojo cada una; sin CASCADE en tokens o en codigos -> 2 rojos; `ALTER TABLE usuarios` extra -> rojo en el destructivo; sin indice `familia_id` -> rojo; `codigo_hash` sin UNIQUE -> rojo.
- [ ] 1.2 `[VERO]` aplicar 0008 en Neon prod (pendiente; backup antes).
- `repositorio.borrar_cuenta`: NO se toca aqui. La lista explicita se amplia en J3.9 (con `trabajos_cv`); hoy `DELETE /cuenta` ya limpia las tablas nuevas por CASCADE (probado).
- Suite completa (BD local, destructivos activos): 1773 passed, 2 failed, 65 s. Los 2 son los flaky conocidos de `test_yo_modos.py`.
- Tests existentes modificados: ninguno.
