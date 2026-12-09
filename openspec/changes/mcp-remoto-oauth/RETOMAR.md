# Retomar `mcp-remoto-oauth` (para cualquier agente: Claude Code, OpenCode…)

Actualizado: 9-dic-2026 (J2b hecho). Léelo entero antes de tocar nada.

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
| `mcp/j1-migracion-0009` | Tabla `trabajos_cv` (migración 0009, estados de la spec, índice único de trabajo en vuelo) | ✅ (sin subir; 0009 sin aplicar en Neon) |
| `mcp/j2a-huella-cuota` | Huella HMAC (`mcp_remoto/huella.py`), `al_reservar` en `generar_cv_core` + `ReservaUnica` (`reserva_trabajo.py`), `cuota.cerrar_interrumpida` | ✅ (sin subir) |
| `mcp/j2b-ejecutor` | `trabajos_almacen.py` (estados, reserva única, barrido), `ejecutor.py` (1 hilo, cola 3, latido) y `trabajos.py` (idempotencia por huella, ventana 30 min, IDOR) | ✅ (sin subir) |

**Siguiente: J3a** (`/mcp`): `mcp_remoto/{herramientas,errores,limites}.py` + `api.py` (lifespan y montaje) + `repositorio.borrar_cuenta`. Crear la rama desde `mcp/j2b-ejecutor`. Cableado listo en J2b: `Trabajos(abrir=motor.begin, ejecutor, ...)` (abrir es un contextmanager), `Ejecutor(trabajos.ejecutar)` (entrada pública del worker), `trabajos.arrancar()` (barrido + latido) y `trabajos.parar()` en el lifespan; `trabajos.pedir(...)` devuelve `Pedido(trabajo, nuevo, repetido)` y `consultar(usuario_id, id)` ya filtra por dueña. Error codes de `trabajos_cv`: `cuota/drive/master_ilegible/modelo_no_disponible/interno/ocupado`; el catálogo de mensajes (R32) es J3. Estados de `trabajos_cv`: `en_cola/generando/listo/fallido/interrumpido/rechazado` (manda la spec). Retención (7 d `listo`, 24 h `fallido`/`rechazado`) es lógica de J3.9; `MCP_RETENCION_TRABAJOS_HORAS` ya no aplica.

Después vienen J3a y J3b (`/mcp`) y PR6 (documentación). Ver «Orden y paralelismo» en `tasks.md`.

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

## Preguntas abiertas para Verónica

1. ¿Se devuelve la prueba BYOK si falla la generación? Hoy no se devuelve.
2. ¿Qué Start Command tiene hoy Render? Se cree que es `gunicorn server:app`.
3. ¿El cliente de Google del panel es de tipo «Web application»?
