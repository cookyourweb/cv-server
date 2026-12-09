# Runbook: puesta en marcha del MCP remoto

Para Verónica. **El MCP remoto NO está en marcha**: el código está hecho y probado, el flag
`MCP_REMOTO_ACTIVO` está apagado por defecto y nada de esto se ha tocado en Render, Neon ni
Google. Por qué se hizo así: [ADR-013](ADR-013-mcp-remoto-oauth.md). Notas del cambio:
`openspec/changes/mcp-remoto-oauth/RETOMAR.md`.

Cada paso marcado **[TU OK]** cambia algo real (producción, base de datos, Google o un
cliente). Un agente no lo hace sin tu «sí» explícito.

Siglas: **OAuth** = permiso delegado sin dar la contraseña; **Neon** = la base de datos;
**Render** = donde corre el servidor; **Start Command** = la orden con que Render arranca el
servidor; **RAM** = memoria del servidor.

## 0. Antes de empezar

- Los secretos (`GOOGLE_OAUTH_CLIENT_SECRET`, `MCP_HUELLA_SECRETO`) van SOLO a las variables de
  Render. Nunca al repo, a un chat ni a un log.
- Si algo falla en cualquier paso: ve al apartado «Interruptor de emergencia».

## 1. Fusionar las ramas a `main` [TU OK]

Cada rama sale de la anterior; se fusionan EN ESTE ORDEN (revisando cada una):

1. `fix/cuota-devolver-si-falla-tras-modelo`
2. `mcp/pr-t-bd-hermetica`
3. `mcp/pr0-uvicorn`
4. `mcp/pr1-migracion-0008`
5. `mcp/pr2-logica-oauth`
6. `mcp/pr3a-proveedor-nucleo`
7. `mcp/pr3b-google-montaje`
8. `mcp/pr4-registro-clientes`
9. `mcp/j1-migracion-0009`
10. `mcp/j2a-huella-cuota`
11. `mcp/j2b-ejecutor`
12. `mcp/j3a1-errores-limites`
13. `mcp/j3a2-herramientas`
14. `mcp/j3b1-retencion-espera`
15. `mcp/j3b2-transporte`
16. `mcp/pr6-docs`

Con el flag apagado (por defecto) producción no cambia, salvo que Render ya use uvicorn.
Todas están ya subidas a `origin` salvo `mcp/pr6-docs`: súbela antes de abrir los PRs.

## 2. Copia de seguridad de Neon y migraciones [TU OK]

1. Haz copia: una rama de Neon o `pg_dump`.
2. Aplica las migraciones 0008 y 0009 (aditivas, no tocan tablas existentes):

       DATABASE_URL=<url de Neon> .venv/bin/alembic upgrade head

3. Comprueba que existen `mcp_clientes`, `mcp_codigos`, `mcp_tokens` y `trabajos_cv`.

Deshacer: `alembic downgrade` a la revisión anterior (tienen `downgrade`).

## 3. Start Command de Render (uvicorn) [TU OK]

SOLO después de fusionar PR0 (sin sus arreglos, FastAPI rompe `/` y el CORS). En Render,
Settings, Start Command:

    alembic upgrade head && uvicorn api:app --host 0.0.0.0 --port $PORT --workers 1 --proxy-headers --forwarded-allow-ips='*' --timeout-graceful-shutdown 20

Prueba `/health`, `/` y el panel. **Rollback:** pegar de nuevo

    alembic upgrade head && gunicorn server:app --bind 0.0.0.0:$PORT --timeout 120

## 4. Google Cloud Console [TU OK]

En el cliente OAuth del panel (debe ser tipo «Web application»):

1. Añade la redirect URI `<MCP_URL_PUBLICA>/oauth/google/callback` (por ejemplo
   `https://<servicio>.onrender.com/oauth/google/callback`, sin barra final).
2. Crea o rota el client secret. Cópialo directo a Render (paso 5); no lo pegues en otro sitio.

## 5. Variables de entorno en Render [TU OK]

Solo nombres aquí; los valores los pones tú.

| Variable | Obligatoria | Qué es |
|---|---|---|
| `MCP_URL_PUBLICA` | sí | URL https pública del servicio, SIN `/mcp` ni barra final |
| `GOOGLE_OAUTH_CLIENT_SECRET` | sí | secreto del cliente de Google (paso 4) |
| `MCP_HUELLA_SECRETO` | sí | cadena larga aleatoria. Generar: `openssl rand -hex 32`. **No cambiarla nunca después** (cambia las huellas de los trabajos y se pierde la protección contra doble cobro de lo que esté en curso) |
| `MCP_ESPERA_SEGUNDOS` | no | segundos que espera la herramienta antes de decir «en curso» (20) |
| `MCP_HOSTS_PERMITIDOS` | no | solo si usas otro dominio |
| `MCP_ORIGENES_PERMITIDOS` | no | vacío = ningún navegador (lo normal) |
| `MCP_DCR_ACTIVO` | no | registro dinámico de clientes; déjalo apagado |
| `MCP_LIMITE_GENERACIONES_HORA` | no | tope de `generar_cv` por persona y hora (6) |
| `MCP_CLIENTES`, `CUOTA_EXENTAS` | no | prerregistro de clientes / exentas de cuota, si ya los usas |

`OIDC_AUDIENCIA` y `DATABASE_URL` ya existen. Sin `MCP_HUELLA_SECRETO` no se monta nada.

## 6. Encender el MCP [TU OK]

1. Pon `MCP_REMOTO_ACTIVO=1` y redeploy.
2. En el log de arranque debe decir «MCP remoto montado». Si dice «NO montado», nombra la
   variable que falta.
3. Comprobaciones:
   - `GET <MCP_URL_PUBLICA>/.well-known/oauth-protected-resource/mcp` da 200.
   - `POST <MCP_URL_PUBLICA>/mcp` sin token da 401 con cabecera `WWW-Authenticate`.
4. Vigila la RAM: unos 112 MB con el SDK, de 512 MB.

## 7. Conectar cada cliente [TU OK]

- **claude.ai:** Ajustes, Conectores, añadir conector personalizado, URL
  `<MCP_URL_PUBLICA>/mcp`. Te lleva al login de Google.
- **Claude Code:**

      claude mcp add --transport http cv <MCP_URL_PUBLICA>/mcp --client-id claude-code --callback-port <puerto>

  Mira los flags exactos con `claude mcp add --help` en tu versión: pueden variar.
- **OpenCode:** URL `<MCP_URL_PUBLICA>/mcp`. El puerto de vuelta (19876) es de memoria:
  confírmalo antes de fiarte.

## 8. Pruebas reales (J3.11) [TU OK]

1. Conector en claude.ai: login, generar un CV, recibir el link de Drive.
2. Lo mismo en Claude Code.
3. Una persona NO invitada: debe dar «access_denied».
4. Abandonar a mitad: el CV sigue y `consultar_cv` lo recupera, con una sola reserva de cuota.
5. Arranque en frío (servidor dormido): unos 50 s despertando y 1-2 min generando, con el aviso
   de la descripción de la herramienta; no un error mudo.

## Interruptor de emergencia

1. Pon `MCP_REMOTO_ACTIVO=0` (o bórrala) y redeploy: `/mcp` y las rutas OAuth desaparecen, el
   resto queda igual.
2. Para cortar accesos ya concedidos: `DELETE FROM mcp_tokens;` en Neon.
3. Si el problema es uvicorn: vuelve al Start Command de gunicorn (paso 3).
4. Último recurso: `alembic downgrade` de 0009 y 0008 (las tablas son solo del MCP).

## Decisiones pendientes contigo

- Topes de tamaño de `generar_cv` (empresa y puesto 200, descripción 20000): los elegí yo.
- Un trabajo rechazado por cuota se devuelve con `estado: "fallido"` y el mensaje de cuota.
- Por defecto no se permite ningún `Origin` de navegador.
- La prueba BYOK no se devuelve si falla la generación (como hoy).

## Incidente del 9-dic (lecciones)

1. **El Start Command real de Render ejecuta `alembic upgrade head` antes de arrancar.** Si la base está en una migración que el código desplegado no conoce, el arranque falla en bucle (`Can't locate revision`). Orden correcto: **desplegar primero el código que trae la migración** (el propio arranque la aplica) y solo después, si hace falta, migrar a mano.
2. **Render usa por defecto la última versión de Python (3.14).** Con 3.14, `mcp==2.3.0` pide `starlette>=0.48`, incompatible con `fastapi==0.115.6`. Se fija la versión en `PYTHON_VERSION=3.12` (Render) y en `.python-version`. La versión de Python tiene que ser la misma en local, en CI y en producción.
3. **Antes de cualquier cambio en producción, medir `/health`** para saber si ya estaba bien.
4. El despliegue automático de Render está apagado: tras fusionar a `main` hay que hacer **Manual Deploy → Deploy latest commit**.
