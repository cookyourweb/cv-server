# apply-progress: mcp-remoto-oauth (slice PR-T)

Rama `mcp/pr-t-bd-hermetica` (desde `fix/cuota-devolver-si-falla-tras-modelo`).

- [x] T.1 Guarda en `conftest.py`: tests `bd_destructiva` abortan (exit 3) si el host no es localhost/127.0.0.1 ni CI. RED visto (2 fallos: el test destructivo intentaba correr contra host remoto). Mutaciones M1 (guarda off), M2 (startswith), M3 (siempre local): cada una mata 2 tests. Test nuevo: `tests/test_guarda_bd_local.py`.
- [x] T.2 `docker-compose.pruebas.yml` + `scripts/bd-pruebas.sh up|down|url`. Sin Docker en marcha (colima roto: falta lima) cae a Postgres.app (pg19 + pgvector 0.8.7) en 127.0.0.1:54329, fsync off. Grupo `bd`: 279 passed en 18 s, dos veces seguidas, sin OperationalError.
- [x] T.3 `CONTRIBUTING.md`: seccion "The test database".
- CI: `.github/workflows/tests.yml` ya tenia service container pgvector pg18; sin cambios.

Suite completa contra BD local: 1604 passed, 2 failed, 61 s. Los 2 fallos (`tests/test_yo_modos.py`) tambien fallan en la base d4782c3 con BD local (1599 passed, 2 failed) y pasan en aislamiento: dependencia de orden preexistente, no tocada.

Tests existentes modificados: ninguno.
