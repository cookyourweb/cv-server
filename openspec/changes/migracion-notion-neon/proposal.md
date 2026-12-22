# sdd/migracion-notion-neon/proposal
topic_key: sdd/migracion-notion-neon/proposal
id: 3637

# Propuesta: migrar ofertas y candidaturas de Notion a Neon, ya multiusuaria (`migracion-notion-neon`)

## Intención
Hoy ofertas y candidaturas viven en Notion (base compartida con relación `Usuario`) y usuarias/perfiles/CV maestro en Neon (Postgres gestionado, ADR-002). Dos registros de usuarias ya dieron un CV con la cabecera equivocada, y multiusuaria sobre Notion significa aislar con filtros frágiles. ADR-005 (aceptada) manda: el día de la migración Notion queda en solo lectura. Decisión de Verónica (22-dic): migrar PRIMERO, antes de cualquier trabajo MCP multiusuaria, con el sistema ya multiusuaria y ella como usuaria nº 1.

## Alcance
### Dentro
- Migración Alembic (herramienta que versiona el esquema) `0011` (última hoy: `0010_embeddings_clave_usuaria`): catálogo global `ofertas` (`UNIQUE url_normalizada`, sin `usuario_id`, embedding de la descripción una vez por oferta y modelo) + capa personal `ofertas_usuaria` (`usuario_id NOT NULL`, `UNIQUE (usuario_id, oferta_id)`, puntuación/encaje/avisos, Estado, fechas, notas) + `candidaturas` con FK compuesta `(oferta_usuaria_id, usuario_id)` + `ofertas_notion` (`notion_page_id` → fila personal) + `documentos`, `eventos`, `huellas_eliminadas`.
- Repositorios con `usuario_id` obligatorio; tests de aislamiento entre inquilinas (tenants) con mutación desde el primer PR.
- `scripts/migrar_notion.py` (Notion en solo lectura, upsert idempotente, `--simulacro`, recuentos) y `exportar_a_notion.py` (vuelta atrás).
- Todos los lectores/escritores de Notion detrás del interruptor `FUENTE_DATOS=notion|postgres`: `server.py`, `puntuacion.py`, `encaje_core.py`, `rutas_encaje.py`, `api.py`, `notion_resumen.py`, `fuente_master.py`, `mcp_remoto/herramientas.py`/`servicios.py` (`sin_perfil_notion` → `sin_perfil`).
- API con clave de máquina para n8n; workflow de n8n sin Notion (12 accesos); panel leyendo/escribiendo por API en lugar de `puente.py`.
- Enlaces de correos viejos (Aprobar/Descartar/Mandar Empresa, GET seguro + POST de #14-#16) siguen funcionando vía `ofertas_notion`.
- Runbook del corte y limpieza a los 7 días.

### Fuera
- Fase 2: herramientas MCP de candidaturas, alcances OAuth, PDF firmado, envío sin confirmar, F2-11 (destinatarios de reserva de n8n).
- Alta de invitadas (cerrada hasta H2).
- Doble escritura (prohibida por ADR-005). Migrar `Tags` y la segunda base de candidaturas abandonada.
- Despliegue público del panel (pregunta 5 del plan).

## Enfoque
- Ensayo + corte único: hasta el corte manda Notion; ensayos de copia en una rama de Neon; el día del corte se pausa n8n, copia final, recuento exacto (si no cuadra, se aborta), `FUENTE_DATOS=postgres`, workflow nuevo, integración de Notion en solo lectura, token de escritura fuera de Render y n8n.
- Embedding verificado (22-dic): `texto_de_oferta` = puesto + empresa + descripción truncada; NO depende del perfil. El perfil se embebe aparte y `puntuar` hace coseno(perfil, oferta). El diseño «calcular una vez» vale sin ajustes: vector en el catálogo, encaje en `ofertas_usuaria`. Dos detalles: (1) `posible_duplicada` (`vectores.mas_parecida`) hoy compara solo con ofertas de la misma usuaria: se mantiene así con JOIN a sus filas personales para no revelar el catálogo; (2) `puntuacion.py` embebe perfil y ofertas en el mismo lote: se separa para reutilizar vectores ya guardados (huella sha256 del texto). Los vectores de `embeddings_oferta` se copian por `ofertas_notion` en lugar de recalcularlos; la tabla vieja se borra en F1-11.
- Mapeo Notion → filas: una `ofertas` por URL normalizada (fusiones informadas); una `ofertas_usuaria` por usuaria de la relación; ficha sin relación → Verónica; usuaria de Notion sin cuenta en Neon → el simulacro se detiene.

## Áreas afectadas
| Repo / área | Impacto |
|---|---|
| cv-server `migraciones/versions/0011_*` | Nuevo |
| cv-server `catalogo_ofertas.py`, `repositorio_candidaturas.py`, `scripts/migrar_notion.py`, `scripts/exportar_a_notion.py` | Nuevo |
| cv-server `server.py`, `api.py`, `puntuacion.py`, `encaje_core.py`, `rutas_encaje.py`, `notion_resumen.py`, `fuente_master.py`, `vectores.py`, `mcp_remoto/{herramientas,servicios,errores}.py` | Modificado |
| cv-server `notion.py` | Solo lectura tras el corte; escrituras borradas en F1-11 |
| cv-server `tests/test_aislamiento_usuarias.py`, `tests/test_sql_con_dueno.py` | Ampliados |
| cv-server `docs/RUNBOOK-corte-notion.md` | Nuevo |
| buscartrabajo `workflows/PROD/workflow.json` + nodos | Modificado (sin Notion) |
| panel-empleo (`desde-notion.ts`, lectura de `/local/acciones.json`) y buscartrabajo-privado `puente.py` | Sustituidos por API |
| Render / n8n / Notion | Variables y credenciales (Verónica) |

## Riesgos
| Riesgo | Prob. | Mitigación |
|---|---|---|
| Pérdida de datos en la copia | Media | F1-0: `pg_dump` + rama Neon + exportación Notion; upsert idempotente; recuento exacto o abortar; 10 fichas campo a campo |
| Dos fuentes de verdad | Media | Interruptor único, sin doble escritura; token de escritura retirado (control, no promesa: un intento de escritura da 403) |
| Enlaces de correos rotos | Media | `ofertas_notion`; ficha con varias usuarias → se resuelve por el destinatario; si queda ambiguo no hace nada y avisa al admin |
| Fuga entre usuarias | Media | Repos con `usuario_id` obligatorio, FK compuesta, misma 404 para ajeno/inexistente, tests con mutación, `security-auditor` |
| Credenciales de n8n / variables de Render mal puestas | Media | Runbook con lista de comprobación; workflow anterior en `workflows/PROD/backups` |
| Choque con el workflow de #14-#16 | Baja | F1-7 parte de `main` con #14-#16 ya fusionados |
| Tests de BD remota intermitentes | Media | Fixtures herméticas; la suite nunca llama a Notion, Drive ni LLM |

## Plan de rollback
- Migración `0011` aditiva con `downgrade`; no toca tablas existentes.
- Ventana de 7 días: token de escritura de Notion en el gestor de contraseñas de Verónica. Vuelta: `FUENTE_DATOS=notion`, reimportar el workflow anterior, `exportar_a_notion.py` (solo lo escrito desde el corte).
- Ninguna invitada hasta cerrar la ventana y confirmar (H2).

## Criterios de éxito
- [ ] Recuento exacto: URLs distintas de Notion = filas de `ofertas`; fichas × usuarias = filas de `ofertas_usuaria`, por estado y por usuaria.
- [ ] Tests de aislamiento verdes; quitar el filtro `usuario_id` o el JOIN pone uno en rojo.
- [ ] Prueba de humo del corte: 10 fichas al azar iguales; un correo viejo con `pageId` funciona en Aprobar; el panel solo muestra lo suyo; escritura en Notion → 403; la búsqueda de las 9:00 del día siguiente crea filas en Postgres.
- [ ] Con `FUENTE_DATOS=postgres` ningún test llama a Notion (doble falso que explota).
- [ ] Una URL conocida no se vuelve a descargar ni a embeber.

## Review Workload Forecast
- Líneas estimadas: ~3.000-3.500 en 3 repos. Chained PRs recommended: Yes. 400-line budget risk: High (F1-5b y F1-8b al límite). Decision needed before apply: Yes (confirmar cadena en lugar de `size:exception`).

| PR | Repo | Contenido | ~Líneas | Depende de |
|---|---|---|---|---|
| F1-0 [VERO] | — | Copias Neon + Notion, anotar recuento | 0 | — |
| F1-1 | cv-server | proposal/spec/design | docs | F1-0 |
| F1-2 🔒 | cv-server | `0011` + tests de esquema y aislamiento | 300 | F1-1 |
| F1-3 🔒 | cv-server | repositorios + mutación | 380 | F1-2 |
| F1-4 | cv-server | `migrar_notion.py` + fixtures | 350 | F1-3 |
| F1-5a 🔒 | cv-server | usuarias solo en Postgres + regla MCP | 300 | F1-3 |
| F1-5b | cv-server | búsqueda spec 009 sobre catálogo | 390 | F1-3 |
| F1-5c | cv-server | puntuación/encaje/resumen | 300 | F1-5b |
| F1-6 🔒 | cv-server | API para n8n (ids de Notion aceptados) | 350 | F1-5a/b/c |
| F1-7 | buscartrabajo | workflow sin Notion | 350 | F1-6 |
| F1-8a 🔒 | cv-server + panel-empleo | lectura por API (un PR por repo) | 2×250 | F1-6 |
| F1-8b | cv-server + panel-empleo | editar/eliminar/restaurar (un PR por repo) | 2×300 | F1-8a |
| F1-9 | cv-server | runbook + `exportar_a_notion.py` | 250 | F1-8b |
| F1-10 [VERO] | — | día del corte | 0 | F1-9 |
| F1-11 | cv-server (+n8n) | borrar escrituras a Notion y el interruptor | 300 (sobre todo borrado) | F1-10 + 7 días |

**Necesita a Verónica:** copias (F1-0), aprobar este cambio, fusionar cada PR, aplicar `0011` en Neon con copia previa, `FUENTE_DATOS` en Render, importar el workflow y credenciales de n8n, dejar Notion en solo lectura, confirmar H2.

## Preguntas abiertas para Vero
1. ¿Confirmás la cadena de PRs de arriba (sin `size:exception`)?
