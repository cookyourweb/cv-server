# sdd/mcp-remoto-oauth/proposal
topic_key: sdd/mcp-remoto-oauth/proposal
id: 3391

# Propuesta: MCP remoto con OAuth en cv-server (`mcp-remoto-oauth`)

## Intención
Que una persona invitada genere su CV adaptado desde claude.ai, Claude Code u OpenCode conectando un MCP remoto, con login de Google y SIN que la clave de máquina salga del servidor. Hoy `/generar-cv` solo acepta clave de máquina + email en el cuerpo: sirve para n8n, no para un cliente MCP. Decisión de Verónica (8-dic): "la mejor opción aunque lleve más tiempo", conforme a la spec MCP de autorización 2026-07-28.

## Alcance
### Dentro
- Servidor de autorización propio DENTRO de cv-server, con las piezas OAuth del SDK `mcp`: metadatos PRM (RFC 9728) y AS, PKCE, tokens con `aud` = URL del MCP, refresh y revocación.
- Identidad de origen: login de Google + lista de invitadas. El email sale SOLO del token verificado, nunca de los argumentos.
- Registro de clientes: CIMD + prerregistro (claude.ai, Claude Code, OpenCode); DCR detrás de un flag, apagado por defecto.
- `/mcp` (Streamable HTTP sin sesión) montado en `api.py`: `generar_cv` y `consultar_cv`, contrato reutilizado de lab-a2a `mcp_cv` (idioma es/en, `ResultadoCV` link/idioma/avisos).
- Llamadas largas: tabla `trabajos_cv`, huella HMAC(usuaria+entrada) para no cobrar dos veces, generación desacoplada de la petición, espera ~20 s configurable y luego "en curso, id"; latido + barrido al arrancar y en SIGTERM.
- Mensajes claros: la descripción de la tool avisa del arranque en frío (~50 s en Render gratis); notificaciones de progreso.
- Seguridad HTTP: validar `Origin`, 401 con `WWW-Authenticate` que apunta al PRM.
- ADR-013 + documentación.

### Fuera
- Token personal Bearer, Google directo como AS, proxy Google de FastMCP, AS gestionado (rechazados).
- Plan de pago en Render o keep-alive.
- Extensión MCP Tasks (capa opcional más adelante).
- Carta de presentación por MCP, GKE (ADR-012 sigue apagado).
- Rehacer el fix de cobro (rama `fix/cuota-devolver-si-falla-tras-modelo`, commit d4782c3): se construye encima.

## Enfoque
FastAPI ya es ASGI (`api.py`) y paridad completa con Flask (ADR-001). Producción en Render arranca Flask (`Procfile`: `gunicorn server:app --timeout 120`; el Dockerfile ya usa `uvicorn api:app`). Paso previo: pasar Render a uvicorn. La cuota (ADR-010) sigue igual: reservar antes del modelo y devolver unidades si falla; el trabajo guarda el id de la reserva.

## Corte en PRs (cada uno < 400 líneas cambiadas)
| PR | Contenido | Depende de |
|---|---|---|
| PR-T (recomendado) | Tests de BD herméticos con Postgres local (docker/servicio en CI) | — |
| PR0 | Render → `uvicorn api:app`, test de paridad, sin timeout por petición más corto que la generación; cambiar el dashboard solo con OK de Vero | — |
| PR1 | Migración 0008: almacén OAuth (clientes, códigos, tokens con hash) | PR0, PR-T |
| PR2 | Lógica de auth pura (PKCE, audiencia, caducidad, rotación) | PR1 |
| PR3 | Provider del SDK + endpoints + consentimiento vía Google + lista de invitadas | PR2 |
| PR4 | Registro: CIMD, prerregistro, DCR con flag | PR3 |
| J1 | Migración 0009 `trabajos_cv` | PR0 |
| J2 | Ejecutor desacoplado + latido/barrido + ganchos de cuota (sobre d4782c3) | J1 |
| J3/PR5 | `/mcp`: `generar_cv`, `consultar_cv`, mensajes, `Origin`, 401 `WWW-Authenticate` | PR4, J2 |
| PR6 | ADR-013 + docs | J3 |
Las ramas PR1-PR4 y J1-J2 pueden ir en paralelo.

## Áreas afectadas
| Área | Impacto |
|---|---|
| `Procfile` / dashboard Render | Modificado |
| `api.py` | Modificado (monta `/mcp` y endpoints OAuth) |
| `migraciones/versions/0008_*`, `0009_*` | Nuevo |
| módulos nuevos auth OAuth y trabajos | Nuevo |
| `cuota.py` | Ganchos, sin cambiar reglas |
| `requirements.txt` | Añade `mcp` (2.3.0, mismo que lab-a2a) |
| `docs/ADR-013-*.md` | Nuevo |

## Riesgos
| Riesgo | Prob. | Mitigación |
|---|---|---|
| Código de seguridad propio (tokens, PKCE, redirecciones) | Alta | Usar piezas del SDK; lógica pura testeada; tests de abuso (aud ajena, redirect no registrado, code reusado) |
| BD de tests remota (`DATABASE_URL_PRUEBAS`) falla a ratos con `OperationalError` | Alta | PR-T: Postgres local hermético antes de PR1 |
| Cambio a uvicorn rompe algo que solo hace Flask | Media | Test de paridad; rollback = volver Start Command |
| El SDK 2.3.0 cancela la tool si el cliente se desconecta | Alta | Generación desacoplada + trabajos en BD |
| Doble cobro por reintento | Media | Huella HMAC idempotente + fix d4782c3 |
| Render se duerme / reinicia a mitad | Alta | Aviso en la descripción; latido + barrido; `consultar_cv` |
| Clientes implementan CIMD/DCR distinto | Media | Prerregistro de los tres clientes; DCR con flag |

## Plan de rollback
- PR0: volver el Start Command a `gunicorn server:app` (Flask sigue de respaldo).
- MCP/OAuth: flag para no montar `/mcp` ni endpoints OAuth; revocar todos los tokens borrando filas.
- Migraciones 0008/0009 aditivas con `downgrade`; no tocan tablas existentes.

## Criterios de éxito
- [ ] Conector real en claude.ai: login Google, invitada genera un CV y recibe link de Drive.
- [ ] Lo mismo en Claude Code.
- [ ] No invitada: rechazada; token con otra `aud`: 401.
- [ ] Cliente que abandona: `consultar_cv` devuelve el resultado, una sola reserva de cuota.
- [ ] Arranque en frío: la usuaria ve el aviso, no un error mudo.
- [ ] Tests de BD verdes de forma estable (sin `OperationalError` intermitentes).

## Preguntas abiertas para Vero
1. BYOK de prueba: si la generación falla, ¿se devuelve también la prueba gastada?
2. ¿Qué Start Command tiene HOY el dashboard de Render (confirmar que es `gunicorn server:app`)?
