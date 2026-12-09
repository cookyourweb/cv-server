# Retomar `mcp-remoto-oauth` (para cualquier agente: Claude Code, OpenCode…)

Actualizado: 9-dic-2026 (J2b hecho; J3a con relevo escrito). Léelo entero antes de tocar nada.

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

**Siguiente: J3a** (`/mcp`, herramientas). Rama nueva `mcp/j3a-herramientas` desde `mcp/j2b-ejecutor`. **J3a NO toca `api.py` ni `montaje.py`**: el transporte (montar el servidor MCP, Origin/Host, espera híbrida, lifespan) es J3b.

### Relevo J3a (para Claude, sin releer todo el hilo)

**Qué construir** (tareas J3.1-J3.5 de `tasks.md`; módulos puros + tests, sin MCP ni red donde se pueda):
1. `mcp_remoto/errores.py`: catálogo con los textos EXACTOS de R32 y conversión a `ToolError` (`from mcp.server.mcpserver.exceptions import ToolError`, verificado con `mcp==2.3.0`). NUNCA pasar `CVError.message` (mete `str(e)`); traducir por status/código. Códigos: `cuota_agotada`, `tope_mensual`, `no_invitada`, `sin_perfil_notion`, `master_ilegible`, `drive`, `modelo_no_disponible`, `byok_denegado`, `ocupado`, `limite`, `interrumpido`, `no_encontrado`, `interno`.
2. `mcp_remoto/limites.py`: límite en memoria por usuaria (D17): **6 `generar_cv`/hora y 60 `consultar_cv`/hora**, `MCP_LIMITE_GENERACIONES_HORA` configurable. Reloj inyectable y segundos de espera en el error. No toca base ni modelo (R21).
3. `mcp_remoto/herramientas.py`: `generar_cv` y `consultar_cv` como lógica pura con dependencias inyectadas (espejo de `lab-a2a/src/lab_a2a/mcp_cv/herramienta.py`, contrato en `design.md` líneas 118-131).
4. `trabajos_almacen.recientes(c, usuario_id, desde, limite=5)` para `consultar_cv` sin id (R19): hoy NO existe.

**Identidad (R12, D15)**: `usuario_id` sale SOLO del token: `int(get_access_token().subject)` (`proveedor.py:186/245` ya pone `subject = str(usuarios.id)`). El email, del buzón `principal` de `usuario_emails` para ese `usuario_id`, en cada llamada (ADR-003: varias cuentas). Si llega un argumento `email`, se ignora: test de que el email de otra persona no cambia nada.

**Orden obligatorio de `generar_cv` (todo ANTES de tocar cuota/modelo)**:
1. validar `idioma ∈ {es, en}` (por defecto `es`), campos no vacíos y topes de tamaño;
2. `limites` (error claro con espera si se pasa);
3. Opción A: `notion.buscar_usuario_por_email(email)`; si devuelve `None` → `sin_perfil_notion`, sin cuota;
4. `trabajos.pedir(usuario_id=..., client_id=..., email=..., empresa=..., puesto=..., descripcion=..., idioma=...)`.
La cuota mensual sigue dentro de `cuota.generar` en el worker (ADR-010): no duplicar aquí.

**Deuda detectada en J2b (arreglar en J3a)**: `Trabajos._ejecutar` marca `fallido` también cuando el rechazo es de cuota (429). R32 pide estado `rechazado` para cuota/tope. Añadir `marcar_rechazado` (o parámetro) y ajustar `test_un_fallo_antes_del_modelo...` de `tests/test_mcp_trabajos.py`; el mensaje debe llevar `se_renueva`. No dejarlo como `fallido`.

**Contrato**: `ResultadoCV` con `estado: "hecho"|"en_curso"|"fallido"`, `trabajo_id`, `link | None`, `idioma | None`, `avisos`, `mensaje` (español, listo para enseñar). Con id ajeno/inexistente/caducado → MISMO `no_encontrado` (R29). Sin id → últimos 5 en 48 h.

**Anotaciones y descripción (R20)**: `generar_cv` `readOnlyHint=False`, `destructiveHint=False`, `idempotentHint=True` (por la huella), `openWorldHint=True`; `consultar_cv` `readOnlyHint=True`. La descripción de `generar_cv` DEBE avisar: Render gratis despierta en ~50 s, luego 1-2 min de generación; si la llamada corta, `consultar_cv` sin argumentos, y repetir la misma petición no cobra dos veces.

**Tests (TDD estricto)**: `tests/test_mcp_herramientas.py`, `tests/test_mcp_limites.py`, `tests/test_mcp_errores.py`. MUT obligatorias: email ajeno ignorado; idioma inválido sin gastar cuota; id ajeno = mismo mensaje; límite antes de reservar; sin perfil de Notion = sin cuota. BD local con `scripts/bd-pruebas.sh`; los 2 fallos flaky de `test_yo_modos.py` se ignoran.

**Presupuesto**: si J3a pasa de 400 líneas, partirla igual que PR3a/PR3b: J3a-1 (`errores` + `limites`) y J3a-2 (`herramientas` + `recientes`). Commits convencionales en español, sin atribución, **sin push ni PR**.

**Cableado ya listo de J2b**: `Trabajos(abrir=motor.begin, ejecutor, ...)`, `Ejecutor(trabajos.ejecutar)`, `trabajos.arrancar()` (barrido + latido) y `trabajos.parar()` en el lifespan (eso último es J3b); `trabajos.pedir(...)` devuelve `Pedido(trabajo, nuevo, repetido)` y `consultar(usuario_id, id)` ya filtra por dueña. Códigos de error guardados en `trabajos_cv`: `cuota/drive/master_ilegible/modelo_no_disponible/interno/ocupado` (más `rechazado` cuando se arregle la deuda). Estados: `en_cola/generando/listo/fallido/interrumpido/rechazado`. Retención (7 d `listo`, 24 h `fallido`/`rechazado`) y `borrar_cuenta` son J3.9; `MCP_RETENCION_TRABAJOS_HORAS` ya no aplica.

Después vienen J3b (`/mcp`: transporte: montar el servidor MCP en `api.py`, Origin/Host, espera de 20 s con progreso, lifespan, retención y `borrar_cuenta`) y PR6 (documentación). Ver «Orden y paralelismo» en `tasks.md`.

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
