# Retomar `mcp-remoto-oauth` (para cualquier agente: Claude Code, OpenCode…)

Actualizado: 9-dic-2026 (J3a hecho; J3b con relevo escrito). Léelo entero antes de tocar nada.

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
| `mcp/j2b-ejecutor` | `trabajos_almacen.py` (estados, reserva única, barrido), `ejecutor.py` (1 hilo, cola 3, latido) y `trabajos.py` (idempotencia por huella, ventana 30 min, IDOR) | ✅ (subida) |
| `mcp/j3a1-errores-limites` | `errores.py` (catálogo R32 + `ToolError`), `limites.py` (6/h y 60/h), y el arreglo `rechazado` de J2b (`96cc593`, cae aquí por orden de commits) | ✅ (sin subir) |
| `mcp/j3a2-herramientas` | `identidad.py`, `resumen.py`, `recientes`, `herramientas.py` (`generar_cv`/`consultar_cv`, anotaciones, descripción) | ✅ (sin subir) |

**Siguiente: J3b** (`/mcp`, transporte). Rama nueva `mcp/j3b-transporte` desde `mcp/j3a2-herramientas`. Es la ÚNICA que toca `api.py` y `montaje.py`.

### Relevo J3b (para Claude, sin releer todo el hilo)

La lógica ya está hecha y probada (J3a): `Herramientas` en `mcp_remoto/herramientas.py`, con todo inyectado. J3b es el **cableado**:

1. **Adaptador MCP**: registrar `generar_cv` y `consultar_cv` en el servidor del SDK (`mcp==2.3.0`) con `ANOTACIONES_GENERAR/CONSULTAR` y `DESCRIPCION_GENERAR/CONSULTAR`. `quien()` = `Quien(usuario_id=usuario_id_de(get_access_token().subject), client_id=<client_id del token>)`, con `identidad.usuario_id_de` (devuelve UUID; algo que no sea UUID lanza `ValueError`). `email_de` = `identidad.email_principal` dentro de `motor.begin()`. `buscar_en_notion` = `notion.buscar_usuario_por_email`. `limites` = `Limites.desde_entorno(os.environ)`. El `**_ignorados` de `generar_cv` es para que un `email` extra no rompa; el esquema publicado NO debe anunciar `email`.
2. **Errores**: `ToolError` ya sale del catálogo; comprobar que el SDK lo devuelve como error de herramienta (`isError`) con el texto tal cual, y que una excepción rara NO filtra su texto (`errores.desde_excepcion`).
3. **Espera híbrida (R26)**: tras `trabajos.pedir`, esperar hasta 20 s (configurable) a que el trabajo salga de `en_cola/generando` consultando la base, con progreso cada 5 s; si no termina, devolver `en_curso` con `trabajo_id`. Esperar con `await` SOLO a la consulta, nunca al future del ejecutor (D10: si el cliente corta, el trabajo sigue). `generar_cv` hoy es síncrona y devuelve lo que `pedir` encontró: la espera es nueva.
4. **Seguridad del transporte (R15, R16)**: sin token -> 401 con `WWW-Authenticate` al PRM; `Origin: https://evil.example` -> 403 aunque el token sea válido; sin `Origin` pasa; Host no listado se rechaza. MUT en Origin.
5. **Lifespan de `api.py`**: entrar en `session_manager.run()`, `trabajos.arrancar()` al iniciar y `trabajos.parar()` al apagar (barrido + devolución de unidades).
6. **J3.9**: `DELETE /cuenta` borra `trabajos_cv`, `mcp_tokens`, `mcp_codigos` (`repositorio.py`); retención (7 d `listo`, 24 h `fallido`/`rechazado`) con limpieza perezosa. `trabajos_almacen` no tiene aún función de borrado/retención.
7. **J3.10 e2e**: el cliente corta a los 5 s y `consultar_cv` da `listo` con UNA reserva; sin ids ni tokens en logs (R29b). Ojo: `herramientas.py` registra solo el tipo de excepción.
8. **Pendiente de decisión** (cabo suelto de J3a): topes de tamaño (empresa/puesto 200, descripción 20000) elegidos por mí; ajustar si el uso real los queda cortos. Un trabajo `rechazado` se devuelve como `ResultadoCV` con `estado: "fallido"` y el mensaje de cuota (el contrato solo tiene 3 estados), no como `ToolError`.

Después de J3b viene PR6 (documentación). Ver «Orden y paralelismo» en `tasks.md`.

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
