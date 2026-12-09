# Retomar `mcp-remoto-oauth` (para cualquier agente: Claude Code, OpenCode…)

Actualizado: 9-dic-2026 (todo el código y PR6 hechos; falta sdd-verify y la puesta en marcha, que es de Verónica). Léelo entero antes de tocar nada.

## Qué es

Se expone el generador de CVs de cv-server como **servidor MCP remoto** en `/mcp`:
- montado dentro de FastAPI (`api.py`);
- con un **servidor de autorización OAuth propio**, conforme a la spec MCP 2026-07-28;
- con el login de Google y la lista de invitadas de siempre.

Documentos del cambio, en esta carpeta:
- `proposal.md`
- `spec.md`: requisitos R1-R39.
- `design.md`
- `tasks.md`: casillas `[x]` hechas y `[ ]` pendientes.
- `apply-progress.md`: qué se hizo en cada PR y qué se encontró.

## Dónde estamos

Ramas encadenadas, cada una sale de la anterior. Todas están subidas a `origin`; ninguna está fusionada a `main`.

| Rama | Contenido | Estado |
|---|---|---|
| `fix/cuota-devolver-si-falla-tras-modelo` | Devolver unidades si falla Drive tras el modelo | ✅ |
| `mcp/pr-t-bd-hermetica` | BD de tests local (`scripts/bd-pruebas.sh`) | ✅ |
| `mcp/pr0-uvicorn` | Paridad Flask/FastAPI, Procfile uvicorn, log sin query | ✅ |
| `mcp/pr1-migracion-0008` | Tablas `mcp_clientes`, `mcp_codigos`, `mcp_tokens` | ✅ |
| `mcp/pr2-logica-oauth` | Lógica pura (`mcp_remoto/oauth_puro.py`, `config.py`) | ✅ |
| `mcp/pr3a-proveedor-nucleo` | Almacén + proveedor del SDK (`almacen.py`, `proveedor.py`) | ✅ |
| `mcp/pr3b-google-montaje` | Consentimiento, callback de Google, metadatos, montaje tras flag (`consentimiento.py`, `montaje.py`) | ✅ |
| `mcp/pr4-registro-clientes` | Clientes: CIMD con protección SSRF, prerregistro (claude.ai, Claude Code, OpenCode), DCR tras flag (`cimd.py`, `clientes.py`) | ✅ |
| `mcp/j1-migracion-0009` | Tabla `trabajos_cv` (migración 0009, estados de la spec, índice único de trabajo en vuelo) | ✅ (subida, sin fusionar; 0009 sin aplicar en Neon) |
| `mcp/j2a-huella-cuota` | Huella HMAC (`mcp_remoto/huella.py`), `al_reservar` en `generar_cv_core` + `ReservaUnica` (`reserva_trabajo.py`), `cuota.cerrar_interrumpida` | ✅ (subida, sin fusionar) |
| `mcp/j2b-ejecutor` | `trabajos_almacen.py` (estados, reserva única, barrido), `ejecutor.py` (1 hilo, cola 3, latido) y `trabajos.py` (idempotencia por huella, ventana 30 min, IDOR) | ✅ (subida) |
| `mcp/j3a1-errores-limites` | `errores.py` (catálogo R32 + `ToolError`), `limites.py` (6/h y 60/h), y el arreglo `rechazado` de J2b (`96cc593`, cae aquí por orden de commits) | ✅ (subida, sin fusionar) |
| `mcp/j3a2-herramientas` | `identidad.py`, `resumen.py`, `recientes`, `herramientas.py` (`generar_cv`/`consultar_cv`, anotaciones, descripción) | ✅ (subida, sin fusionar) |
| `mcp/j3b1-retencion-espera` | Retención de trabajos (7 d / 24 h, limpieza perezosa), `borrar_cuenta` con tablas MCP, `espera.py` (20 s + progreso), variables de espera/hosts/orígenes | ✅ (subida, sin fusionar) |
| `mcp/j3b2-transporte` | `transporte.py` (adaptador MCP), `/mcp` sin sesión con Origin/Host, ciclo de vida en el lifespan, `servicios.py`, cableado en `api.py`, e2e | ✅ (subida, sin fusionar) |
| `mcp/pr6-docs` | `docs/ADR-013-mcp-remoto-oauth.md`, `docs/RUNBOOK-mcp-remoto.md`, README, CHANGELOG, AGENTS | ✅ (subida) |
| `mcp/verify-arreglos` | Arreglos de la verificación: C1 (test 0008), W1 (test e2e PKCE), W3 (logs sin traceback), S1/S3 | ✅ (subida) |
| `fix/byok-sin-cuota` | La clave propia (BYOK) no gasta la cuota ni el tope de la dueña; sin fallback a claves de la dueña | ✅ (subida) |
| `fix/byok-groq` | La clave propia puede ser de Groq (gratis) además de Anthropic; mensajes de cuota que lo dicen. **Nueva punta de la cadena** (panel: rama `fix/clave-ia-groq`, repo `panel-empleo`) | ✅ (sin subir) |

**Siguiente: la puesta en marcha `[VERO]`** (lista de abajo; versión ordenada en `docs/RUNBOOK-mcp-remoto.md`). La verificación está hecha y sus arreglos (C1, W1, W3) en `mcp/verify-arreglos`, que ya NO es la punta: la punta es `fix/byok-groq` (se fusionan en orden, la última al final). W2 y W4 quedan como decisión/aviso para Verónica.

### Relevo PR6 / puesta en marcha

Todo el código del cambio está hecho y probado (suite: 2530 passed + 2 flaky conocidos). Qué queda:

**PR6 (hecho).** Documentó: decisiones (opción A, CORS no soportado en `/mcp`, sin sesión, ejecutor de 1 hilo, tokens opacos con hash), variables de entorno (SOLO nombres, ver lista), el prefijo «Error executing tool …» que añade el SDK, rollback (apagar el flag; volver al Start Command de gunicorn). Variables: `MCP_REMOTO_ACTIVO`, `MCP_URL_PUBLICA`, `GOOGLE_OAUTH_CLIENT_SECRET`, `MCP_HUELLA_SECRETO` (nueva y OBLIGATORIA con el flag: sin ella no se monta nada), `MCP_ESPERA_SEGUNDOS`, `MCP_HOSTS_PERMITIDOS`, `MCP_ORIGENES_PERMITIDOS`, `MCP_LIMITE_GENERACIONES_HORA`, `MCP_CLIENTES`, `MCP_DCR_ACTIVO` (apagado), `CUOTA_EXENTAS`. `MCP_RETENCION_TRABAJOS_HORAS` y `MCP_CIMD_HOSTS_PERMITIDOS` del diseño NO existen (la retención es fija: manda la spec).

**Puesta en marcha `[VERO]` (no hacer sin su «sí», en este orden):**
1. Revisar y fusionar a `main` la cadena de ramas, EN ORDEN (cada una sale de la anterior): fix/cuota → pr-t → pr0 → pr1 → pr2 → pr3a → pr3b → pr4 → j1 → j2a → j2b → j3a1 → j3a2 → j3b1 → j3b2 → pr6 → verify-arreglos. Con el flag apagado (por defecto) no cambia nada en producción, salvo que Render use ya uvicorn.
2. Backup de Neon (rama de Neon o `pg_dump`) y aplicar las migraciones 0008 y 0009: `DATABASE_URL=<neon> .venv/bin/alembic upgrade head`. Son aditivas. Comprobar que existen `mcp_clientes`, `mcp_codigos`, `mcp_tokens` y `trabajos_cv`.
3. Cambiar el Start Command de Render a `alembic upgrade head && uvicorn api:app --host 0.0.0.0 --port $PORT --workers 1 --proxy-headers --forwarded-allow-ips='*' --timeout-graceful-shutdown 20` (texto en `CHANGELOG.md`). SOLO después de fusionar PR0. Probar `/health` y el panel. Rollback: volver a `alembic upgrade head && gunicorn server:app --bind 0.0.0.0:$PORT --timeout 120`.
4. Google Cloud Console: en el cliente OAuth del panel (tipo «Web application»), añadir la redirect URI `<MCP_URL_PUBLICA>/oauth/google/callback` (por ejemplo `https://<servicio>.onrender.com/oauth/google/callback`, sin barra final) y crear o rotar el client secret. El secreto va SOLO a Render.
5. Variables en Render: `MCP_URL_PUBLICA` (la URL https pública del servicio, sin `/mcp`), `GOOGLE_OAUTH_CLIENT_SECRET`, `MCP_HUELLA_SECRETO` (una cadena larga aleatoria, p. ej. `openssl rand -hex 32`; no cambiarla después: cambia las huellas de los trabajos). `OIDC_AUDIENCIA` y `DATABASE_URL` ya existen. Opcionales: `MCP_ESPERA_SEGUNDOS` (20), `MCP_HOSTS_PERMITIDOS` (si se usa otro dominio), `MCP_ORIGENES_PERMITIDOS` (vacío = ningún navegador).
6. Poner `MCP_REMOTO_ACTIVO=1`. Mirar el log de arranque: debe decir «MCP remoto montado» (si dice «NO montado» nombra la variable que falta). Comprobar `GET /.well-known/oauth-protected-resource/mcp` (200) y `POST /mcp` sin token (401 con `WWW-Authenticate`). Vigilar la RAM (~112 MB con el SDK; límite 512 MB).
7. Pruebas reales (J3.11): conector en claude.ai (URL `<MCP_URL_PUBLICA>/mcp`); Claude Code (`claude mcp add --transport http cv <url>/mcp` con `--client-id claude-code` y `--callback-port`; comprobar los flags en su versión; confirmar el puerto de OpenCode, 19876 es de memoria); una persona NO invitada (debe dar «access_denied»); abandonar a mitad (el CV sigue y `consultar_cv` lo recupera); arranque en frío (~50 s despierta + 1-2 min, con el aviso de la descripción).
8. Si algo falla: `MCP_REMOTO_ACTIVO=0` y redeploy; `/mcp` desaparece y el resto queda igual.

**Cabos sueltos a decidir con Verónica:** (a) topes de tamaño de `generar_cv` (empresa/puesto 200, descripción 20000), elegidos por mí; (b) un trabajo `rechazado` por cuota se devuelve como `ResultadoCV` con `estado: "fallido"` y el mensaje de cuota (el contrato solo tiene 3 estados); (c) por defecto NO se permite ningún `Origin` de navegador (claude.ai conecta desde el servidor, sin Origin).

## Cómo trabajar (obligatorio)

1. **TDD estricto.** Primero el test en ROJO por el motivo correcto (una aserción, no un import), después VERDE, después refactor.
2. **Mutación en las tareas de seguridad.**
   - Romper el código a propósito y confirmar que algún test falla.
   - Aplicar la mutación con un script que compruebe que el texto aparece una sola vez.
   - Mirar `git diff` antes de correr los tests, para saber que la mutación se aplicó de verdad.
   - Restaurar y comprobar que el diff queda limpio.
   - La línea base tiene que estar en verde antes de mutar.
3. **Base de datos de tests local, nunca la remota.**
   ```
   scripts/bd-pruebas.sh up
   export DATABASE_URL_PRUEBAS="$(scripts/bd-pruebas.sh url)"
   .venv/bin/python -m pytest -q
   scripts/bd-pruebas.sh down      # SIEMPRE al terminar
   ```
   - Usa Postgres.app. Docker y colima no funcionan en este Mac.
   - La suite completa tarda ~70 s.
   - Hay 2 fallos que ya existían y dependen del orden: `tests/test_yo_modos.py` (`..._no_fallback_by_default` y `..._generic_503`). Ignorarlos.
4. **Commits convencionales en español, sin Co-Authored-By ni ninguna atribución de IA.** Un commit por unidad de trabajo.
5. **Marcar `[x]` en `tasks.md` y AÑADIR una sección en `apply-progress.md`.** No sobrescribir lo que ya hay.
6. **Secretos nunca impresos.** No leer `.env` en voz alta; solo nombres de variables.

## Lo que NUNCA se hace sin el «sí» explícito de Verónica (`[VERO]`)

- Fusionar a `main` o abrir PRs.
- Cambiar el Start Command en el dashboard de Render. **No hacerlo antes de fusionar a `main`**: sin los arreglos de PR0, FastAPI rompe `/` y el CORS.
- Aplicar las migraciones 0008 y 0009 en Neon de producción, siempre con backup antes.
- Crear o rotar el client secret de Google y añadir la redirect URI. Lo hace ella.
- Probar el conector real en claude.ai o Claude Code.

## Decisiones fijas (no se reabren)

- 9-dic (Verónica): generar con su clave propia activa NO consume la cuota ni el tope de la dueña (no paga nada); el trial de 3 sí. En modo clave propia nunca se usan claves de la dueña. Pendiente: reescribir los mensajes de cuota (R32) cuando se decida lo de Groq (la generación solo usa claves de Anthropic).
- OAuth conforme a la spec, con servidor de autorización propio sobre las piezas del SDK `mcp` 2.3.0.
- Tokens opacos guardados solo como hash, con audiencia = URL del MCP.
- Clientes: CIMD + prerregistro (claude.ai, Claude Code, OpenCode). DCR detrás de un flag, apagado.
- Opción A: solo genera para usuarias que existen en Notion. Lo de las usuarias solo de Neon es otro cambio.
- Render gratis, aunque se duerma. Siempre con un mensaje claro: aviso en la descripción de la herramienta y progreso.
- Si el cliente corta la conexión, se recupera con `trabajos_cv` y `consultar_cv`, sin cobrar dos veces.

## Particularidades del SDK 2.3.0 ya descubiertas

- El endpoint `/token` del SDK ignora `resource`. Lo arregla la capa `endurecer_rutas` del proveedor.
- `/revoke` exige la clave `client_secret` aunque venga vacía. `RevocationOptions` hay que activarlo al montar.
- Si se lanza un error dentro de `with motor.begin()`, se deshace la revocación de la familia. Lanzarlo fuera de la transacción.
- Si el cliente se desconecta, se cancela el handler de la herramienta. Por eso la generación va en un ejecutor aparte.
- RAM con el SDK cargado: ~112 MB (Render gratis da 512 MB).
- `sse_starlette` registra a DEBUG cada trozo enviado (con link e id del trabajo): `montar` fija su nivel a INFO. No bajarlo.
- El SDK antepone «Error executing tool <nombre>: » al texto de un `ToolError`; el catálogo va entero detrás.
- Con cancelar la petición ASGI en las pruebas NO se cancela el handler del SDK: la prueba que cancela el handler es la del adaptador (`test_cancelling_the_call_does_not_cancel_the_job...`).
- `session_manager.run()` solo se puede llamar UNA vez por instancia: una prueba que entra dos veces en el lifespan de la misma app falla.
- `from x import *` en tests no trae nombres con guion bajo inicial.

## Preguntas abiertas para Verónica

1. ¿Se devuelve la prueba BYOK si falla la generación? Hoy no se devuelve.
2. ¿Qué Start Command tiene hoy Render? Se cree que es `gunicorn server:app`.
3. ¿El cliente de Google del panel es de tipo «Web application»?

### Decisión de Verónica (9-dic): Groq gratis como salida cuando se acaba la cuota

Si se le acaba la cuota del mes, la forma gratuita de seguir es su PROPIA clave de Groq (Groq tiene capa gratis). Hecho en `fix/byok-groq`: la puerta de generación sirve la clave propia sea Anthropic o Groq (con las dos, gana la última guardada), con las mismas garantías (ni cuota, ni tope, ni fila, sin fallback a claves de la dueña). Mensajes de cuota/tope y R32 actualizados. Panel en `fix/clave-ia-groq`. Antes de recomendarlo: comprobar la calidad de un CV hecho con Groq con las evals del laboratorio (`buscartrabajo-privado/lab-a2a`).

