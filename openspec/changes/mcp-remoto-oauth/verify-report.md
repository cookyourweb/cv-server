# Informe de verificación: mcp-remoto-oauth

Rama `mcp/pr6-docs` (punta de la cadena). Verificado con la suite real contra Postgres local (`scripts/bd-pruebas.sh`).

## Veredicto
Casi listo: 1 CRITICAL (test de CI en rojo, no afecta a producción), 4 WARNING, 4 SUGGESTION. Tras arreglar el test del CRITICAL, listo para la lista de puesta en marcha de la dueña.

## Suite
- Sin flag destructivo: 1 failed en la 1.ª pasada con `-x` (flaky conocido de `test_yo_modos.py`); 2521 passed hasta ese punto.
- Con `ALLOW_DESTRUCTIVE_DB_TESTS=1`: 2534 passed, 3 failed, 108 s.
- Rojos: los 2 flaky conocidos de `tests/test_yo_modos.py` (dependen del orden; también fallan en la base d4782c3) y 1 NUEVO: `tests/test_migracion_0008.py::test_downgrade_to_0007_and_back_is_clean_and_touches_nothing_else`.
- Paridad (PR0) y Procfile: 153 passed. Flag apagado: `test_the_real_app_mounts_nothing_when_the_flag_is_off` y `test_montar_mcp_with_the_flag_off_changes_nothing` en verde.

## CRITICAL
- C1. `tests/test_migracion_0008.py:16` (`NUEVAS` solo tiene las 3 tablas de 0008) y `:56-62`. Al bajar a 0007 y subir a head, reaparece `trabajos_cv` (0009), que la "foto de lo existente" cuenta como tabla previa que no estaba en `antes`. Es un test desactualizado desde J1; la migración está bien (el test de 0009 pasa). `.github/workflows/tests.yml:41` pone `ALLOW_DESTRUCTIVE_DB_TESTS=1`, así que la CI saldría ROJA. Arreglo: excluir también `trabajos_cv` en la foto (p. ej. `NUEVAS | {"trabajos_cv"}`). No es de seguridad ni afecta a producción.

## WARNING
- W1. R4 (segunda mitad): no hay test del repo que mande un `code_verifier` incorrecto a `/token` y espere `invalid_grant`. Lo impone el SDK (`mcp/server/auth/handlers/token.py:186-194`, leído) pero ningún test lo fija. Añadir un test e2e (cercano a CRITICAL por ser de seguridad).
- W2. Contrato de 3 estados: `herramientas.py` `_resultado` mapea `rechazado` e `interrumpido` a `estado="fallido"` (los textos R32 sí son distintos y correctos). Spec R18/R19 habla de `en_curso`/`hecho`; no contradice, pero el cliente no distingue cuota agotada de error. Decisión de producto.
- W3. Logs con `exc_info=True`: `mcp_remoto/trabajos.py:210` y `mcp_remoto/ejecutor.py:91`. Un traceback de SQLAlchemy puede incluir parámetros (id de reserva/trabajo). R29b pide solo tipo de excepción. No hay token ni contenido de CV en esos parámetros, pero rompe la letra de R29b. Cambiar a `type(error).__name__`.
- W4. R39: varios PR superan 400 líneas con tests (documentado en apply-progress: PR2, J2b, J3a). Más de la mitad es de tests; el código se declaró aparte. Avisar al abrir los PR.

## SUGGESTION
- S1. `CONTRIBUTING`/runbook: `MCP_CIMD_HOSTS_PERMITIDOS` solo aparece en un docstring de `cimd.py:11` (no implementada, bien declarado).
- S2. PKCE: el `!=` del SDK para el verificador no es de tiempo constante (riesgo práctico bajo; el verificador es de un solo uso y de 256 bits).
- S3. Retención/tamaños: coinciden con la spec (7 d listo, 24 h fallido/rechazado/interrumpido; 200/200/20000). El "48 h" del diseño queda sin efecto, ya anotado en apply-progress; conviene corregir `design.md`.
- S4. Tras el flag encendido, una ruta desconocida responde `Not Found` de Starlette, no `{"detail":...}` de FastAPI (anotado).

## Verificaciones de seguridad (leyendo código)
- Tokens solo con hash SHA-256 (`oauth_puro.hash_token`; tablas con `hash`, `solicitud_hash`, `codigo_hash`); no hay texto plano en BD ni en logs. Los `logger.*` de `mcp_remoto/` registran solo tipos o nombres (salvo W3).
- Comparaciones: `hmac.compare_digest` en cookie/estado (`consentimiento.py:72,145,163`) y huella (`huella.py:44`); los tokens se buscan por hash en BD.
- `aud`/`resource`: `/token` (`endurecer_rutas` + `_recurso_o_error`), refresh, código y `load_access_token` (`proveedor.py`), `/mcp` vía `exigir_token`. Un id_token de Google da 401.
- PKCE S256 forzado en `authorize` (`proveedor.py:44,162`); verificador por el SDK (W1).
- Redirect exacta + loopback con puerto libre (`oauth_puro.redirect_uri_valida`, 54 tests); error sin redirigir.
- Código de un solo uso y familia revocada: `almacen.canjear_codigo` (UPDATE atómico con `estado='emitido'`), refresh con `usado_en IS NULL`.
- Sin passthrough: `canjear_con_google` devuelve solo el id_token; el token del cliente nunca se reenvía.
- Origin/Host: `transporte.seguridad` (403/421). CIMD: `cimd.py` con IP pública, sin redirecciones, 64 KB, 3/5 s.
- Identidad solo del token (`identidad.py`, `Herramientas.generar_cv` ignora `email`). IDOR: `trabajos_almacen.leer` filtra por `usuario_id`.
- Flag apagado no monta nada; config incompleta falla cerrada (`montaje.py:168-174`).

## Mutaciones propias (3, restauradas; `git status` limpio)
1. Quitar la comprobación de audiencia en `proveedor.py::load_access_token`: muere (`test_load_access_token_refuses_a_foreign_audience`).
2. Quitar `estado='emitido'` del canje del código en `almacen.py:103`: muere (`test_second_redeem_fails_and_revokes_the_whole_family`).
3. Quitar `AND usuario_id=:u` de `trabajos_almacen.leer` (IDOR): muere (`test_un_trabajo_ajeno_no_se_lee`).

## Cobertura R1..R39 (archivo de test principal; todos en verde salvo lo indicado)
- R1, R2, R3: `test_mcp_montaje.py` (metadatos PRM/AS, 401 con `resource_metadata`), `test_mcp_transporte.py::test_without_a_token_mcp_answers_401_pointing_to_the_resource_metadata`.
- R4: `test_mcp_proveedor.py::test_authorize_without_s256_pkce_is_invalid_request_and_issues_nothing`, `test_provider_refuses_a_missing_or_malformed_challenge...`. Verificador incorrecto: SIN test (W1).
- R5: `test_mcp_recurso.py`, `test_mcp_proveedor.py::test_authorize_with_a_foreign_resource...`, `test_mcp_montaje.py::test_the_mounted_token_endpoint_rejects_a_foreign_resource...`.
- R6: `test_mcp_proveedor.py::test_load_access_token_*` (audiencia, caducado, revocado), `test_mcp_transporte.py`.
- R7: `test_mcp_montaje.py::test_the_google_exchange_sends_the_pkce_verifier_and_keeps_only_the_id_token`, test de id_token de Google = 401.
- R8: `test_mcp_almacen.py::test_second_redeem_fails_...`, `test_mcp_proveedor.py::test_reusing_a_code_is_invalid_grant...`, `test_mcp_caducidad_rotacion.py`.
- R9: `test_mcp_proveedor.py::test_refresh_rotates_and_reusing_the_old_refresh_revokes_the_family`, `test_mcp_almacen.py` (hash).
- R9b: `test_mcp_redirect.py`, `test_mcp_consentimiento.py` (state, cookie, pantalla por cliente).
- R11, R12: `test_mcp_consentimiento.py::test_a_person_who_is_not_invited...`, `test_mcp_herramientas.py` (email ignorado), `test_mcp_identidad.py`.
- R13, R14: `test_mcp_cimd.py`, `test_mcp_cimd_documento.py`, `test_mcp_clientes.py`, `test_mcp_dcr.py::test_con_el_flag_apagado_register_no_existe...`.
- R15, R16: `test_mcp_transporte.py` (sin sesión; Origin 403; Host 421), `test_mcp_config_transporte.py`.
- R17: `test_mcp_montaje_api.py` (flag off/on), `test_mcp_config.py`.
- R18, R19, R20: `test_mcp_herramientas.py`, `test_mcp_transporte.py` (anotaciones, descripciones).
- R21: `test_mcp_limites.py` (+ orden antes de reservar en herramientas).
- R22: `test_migracion_0009.py`. R23: `test_mcp_huella.py`, `test_mcp_trabajos.py`. R24: `test_mcp_cuota_trabajo.py`, `test_mcp_trabajos.py`.
- R25: `test_mcp_espera.py`, `test_mcp_transporte.py`, `test_mcp_e2e.py` (corte del cliente).
- R26: `test_mcp_espera.py`, `test_mcp_config_transporte.py`.
- R27: `test_mcp_trabajos.py` (barrido y parar), `test_mcp_trabajos_almacen.py`, `test_mcp_transporte.py::test_the_lifespan_starts_the_executor_at_startup_and_stops_it_at_shutdown`.
- R28: `test_mcp_retencion.py`, `test_mcp_borrar_cuenta.py`.
- R29: `test_mcp_herramientas.py`, `test_mcp_trabajos_almacen.py::test_un_trabajo_ajeno_no_se_lee`, `test_mcp_e2e.py`.
- R29b, R38: `test_mcp_e2e.py` (logs sin token/id/oferta/correo/código), `test_mcp_config.py::test_ni_repr_ni_mensaje_filtran_secretos`, `test_mcp_montaje.py::test_a_failed_google_exchange_raises_without_leaking_the_secret`. W3 no cubierto.
- R30, R31: `test_cuota*.py`, `test_mcp_cuota_trabajo.py`.
- R32: `test_mcp_errores.py` (textos letra por letra).
- R33: `test_paridad_flask_fastapi.py`, `test_procfile_uvicorn.py` (el cambio del dashboard queda como [VERO]).
- R34: `test_guarda_bd_*.py`, `scripts/bd-pruebas.sh`. R35: `test_migracion_0008.py` (el round-trip está en rojo: C1), `test_migracion_0009.py`.
- R36: cubierto (aud ajena, redirect, código reusado, refresh reusado, PKCE ausente, Origin, no invitada, id ajeno). R37: módulos puros `oauth_puro.py`, `huella.py`, `config.py`.
- R39: ver W4 (commits convencionales sin atribución).

## Tareas
Todas `[x]` salvo las `[VERO]` pendientes: 0.5 (Start Command en Render), 1.2 (aplicar 0008 en Neon con backup) y J3.11 (pruebas reales y activar el flag). Además, aplicar 0009 en Neon (anotado en apply-progress).

## Docs
ADR-013 y runbook: variables `MCP_*` coinciden con el código (ninguna del doc falta en el código); rutas `/mcp`, `/oauth/consentimiento`, `/oauth/google/callback`, flag `MCP_REMOTO_ACTIVO`, client ids `claude-ai`/`claude-code`/`opencode`, Start Command uvicorn igual al `Procfile`, rollback a `gunicorn server:app --timeout 120` consistentes.

## Arreglos de la verificación

Rama `mcp/verify-arreglos` (sale de `mcp/pr6-docs`, sin subir).

- **C1 ARREGLADO** (`6b03899`). El test del viaje de ida y vuelta 0008 solo excluía las tablas de 0008 y se rompió al llegar 0009 (`trabajos_cv`). Ahora la foto de "lo existente" se toma con las tablas que hay en 0007 y se compara solo esa lista: no hay lista fija, así que migraciones futuras no lo rompen. Lo que protege (las tablas viejas quedan idénticas) no cambió. RED visto antes (1 failed), VERDE después. Mutación: una columna añadida a `usuarios` desde 0008 hace fallar el test.
- **W1 CORREGIDO EN EL INFORME + test e2e añadido** (`1d803a0`). El informe decía que no había test del verificador incorrecto; sí había uno por el SDK real (`test_mcp_proveedor.py::test_token_with_a_wrong_verifier_is_invalid_grant_and_issues_no_tokens`, también comprueba que el código no se gasta). Faltaba el de punta a punta: `test_mcp_e2e.py::test_a_wrong_pkce_verifier_...` (flujo completo con el código real; verificador malo = 400 `invalid_grant` y ningún token; después el correcto da 200). La spec R4 solo pide `invalid_grant`; que no se gaste lo manda el diseño de un solo uso. Mutación (comprobación PKCE del SDK desactivada): mueren los dos tests. Pasa en verde desde el principio porque la comprobación vive en el SDK; la mutación es la prueba de que muerde.
- **W3 ARREGLADO** (`4f70caf`). `trabajos.py::_devolver` y `ejecutor.py::Latido._bucle` registran solo `type(error).__name__`, sin traceback. RED (el secreto sentinel aparecía en el log), VERDE, mutación (volver a `exc_info=True`) pone en rojo los 2 tests.
- **S1 y S3 hechos** (`MCP_CIMD_HOSTS_PERMITIDOS` aclarada en `cimd.py`; `design.md` con 7 d / 24 h). S2 y S4 siguen como notas.
- **W2 y W4 siguen** como decisión de la dueña / aviso al abrir los PR.
