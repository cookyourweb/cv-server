# Especificación: migrar ofertas y candidaturas de Notion a Neon, ya multiusuaria (`migracion-notion-neon`)

Describe QUÉ debe ser verdad cuando el cambio esté aplicado. No dice cómo se construye (eso es el diseño).
Palabras clave en sentido RFC 2119: DEBE = obligatorio, DEBERÍA = recomendado, PUEDE = opcional.
Base: `proposal.md`, ADR-002 (Neon), ADR-005 (Notion en solo lectura el día de la migración) y los enlaces seguros de #14-#16 (GET que no actúa + POST).

## Decisiones fijas (no se reabren)
- Se migra PRIMERO, antes de cualquier trabajo MCP multiusuaria; Verónica es la usuaria nº 1.
- Ensayo + corte único: hasta el corte manda Notion. Sin doble escritura (ADR-005).
- Ninguna invitada entra hasta cerrar la ventana de 7 días y confirmarlo (H2).
- Entrega en cadena de PRs (F1-0 a F1-11), cada uno < 400 líneas, sin `size:exception`.
- Fuera de alcance: herramientas MCP de candidaturas, alcances OAuth, PDF firmado, envío sin confirmar, F2-11, migrar `Tags` y la segunda base de candidaturas abandonada, despliegue público del panel.

## Mapa de PRs
| PR | Aterrizan |
|---|---|
| F1-0 [VERO] | R20b (copias previas) |
| F1-1 | esta spec + diseño |
| F1-2 | R1, R2, R3, R4, R5, R6 (esquema), R8 (esquema) |
| F1-3 | R7, R8, R9, R10 (repositorios y mutación) |
| F1-4 | R11-R15, R16 (copia) |
| F1-5a | R17 (usuarias solo en Postgres) |
| F1-5b | R18, R19 (búsqueda sobre catálogo, embedding una vez) |
| F1-5c | R19 (puntuación/encaje/resumen) |
| F1-6 | R20 (enlaces viejos), R21, R22, R23 (API de máquina, ids de Notion aceptados) |
| F1-7 | R24 (n8n) |
| F1-8a / F1-8b | R25 (panel) |
| F1-9 | R26, R27, R28 (runbook, exportación, vuelta atrás) |
| F1-10 [VERO] | R29, R30, R31 (corte) |
| F1-11 | R32 (limpieza tras 7 días) |
| Transversal | R33, R34, R35 |

---

## A. Esquema

### R1. Catálogo global `ofertas` (F1-2)
Existe una tabla `ofertas` SIN `usuario_id`, con `url_normalizada` UNIQUE. Cada URL normalizada corresponde a una sola fila para todas las usuarias.
- Dado `ofertas` con una URL normalizada, cuando se inserta otra fila con la misma, entonces la BD lo rechaza.
- Dado el esquema, entonces `ofertas` no contiene ninguna columna `usuario_id`.

### R2. Embedding en el catálogo (F1-2)
La fila de `ofertas` DEBE guardar el vector de la descripción, el modelo y la huella (sha256 del texto) con que se calculó. Hay un solo vector por oferta y modelo.
- Dado un cambio de modelo, entonces la huella/modelo distinto permite detectar que hay que recalcular; con el mismo modelo y huella no.

### R3. Capa personal `ofertas_usuaria` (F1-2)
`ofertas_usuaria` DEBE tener `usuario_id` NOT NULL, `oferta_id` FK a `ofertas` y `UNIQUE (usuario_id, oferta_id)`. Guarda lo personal: puntuación, encaje, avisos, Estado, fechas, notas y `posible_duplicada`.
- Dado un INSERT sin `usuario_id`, entonces falla.
- Dado un segundo INSERT con el mismo par (usuario, oferta), entonces falla.
- Dada la misma oferta para dos usuarias, entonces hay dos filas personales y una sola fila en `ofertas`.

### R4. `candidaturas` con FK compuesta (F1-2)
`candidaturas` DEBE referenciar `(oferta_usuaria_id, usuario_id)` con clave foránea compuesta contra `ofertas_usuaria`.
- Dado `candidaturas.usuario_id = A` y un `oferta_usuaria_id` que pertenece a B, cuando se inserta, entonces la BD lo rechaza.

### R5. Tabla puente `ofertas_notion` (F1-2)
`ofertas_notion` DEBE mapear `notion_page_id` (UNIQUE) a una fila personal de `ofertas_usuaria`.
- Dado un `notion_page_id` ya mapeado, cuando se intenta mapear a otra fila, entonces se rechaza.

### R6. Tablas auxiliares y migración reversible (F1-2)
Existen `documentos`, `eventos` y `huellas_eliminadas`. La migración `0011` DEBE ser aditiva (no toca tablas existentes) y tener `downgrade`.
- Dado `alembic upgrade` y luego `downgrade` a `0010_embeddings_clave_usuaria`, entonces las tablas previas quedan intactas y las nuevas desaparecen.

---

## B. Aislamiento entre usuarias

### R7. Repositorios con `usuario_id` obligatorio (F1-3)
Toda función de repositorio que lea o escriba datos personales (`ofertas_usuaria`, `candidaturas`, `documentos`, `eventos`, `ofertas_notion`) DEBE exigir `usuario_id` y aplicarlo en cada consulta. No existe función pública que acepte un id sin dueño.
- Dado un repositorio llamado sin `usuario_id`, entonces falla con error de tipo/argumento.

### R8. Aislamiento de lectura y escritura (F1-2 esquema, F1-3)
La usuaria A NUNCA DEBE leer ni modificar filas de B, ni por listado, ni por id, ni por búsqueda de similares.
- Dadas filas de A y de B, cuando A lista, entonces solo ve las suyas.
- Dado un id de B, cuando A lo lee, edita, elimina o restaura, entonces recibe la MISMA respuesta (404) que para un id inexistente, sin distinguir.
- Dado un `UPDATE`/`DELETE` de A sobre una fila de B, entonces afecta 0 filas.

### R9. Los tests de aislamiento detectan la mutación (F1-3)
`tests/test_aislamiento_usuarias.py` y `tests/test_sql_con_dueno.py` DEBEN cubrir cada repositorio. Quitar el filtro `usuario_id` de una consulta, o el JOIN con la capa personal, DEBE poner al menos un test en rojo.
- Dado el mutante «consulta sin `usuario_id`», cuando corre la suite, entonces hay al menos un test que falla.
- DEBE existir un test que recorre las consultas SQL del repositorio y falla si alguna toca tablas personales sin filtro de dueño.

### R10. `posible_duplicada` por usuaria (F1-3, F1-5b)
La detección de duplicadas compara SOLO contra ofertas personales de la misma usuaria (JOIN con `ofertas_usuaria`), no contra todo el catálogo.
- Dadas A con la oferta X y B sin ella, cuando B importa una oferta muy parecida a X, entonces no se marca duplicada ni se revela la existencia de X.
- Dadas A con X y A importa una muy parecida, entonces `posible_duplicada` = true en la fila de A.

---

## C. Copia desde Notion

### R11. Script de copia idempotente y de solo lectura sobre Notion (F1-4)
`scripts/migrar_notion.py` DEBE leer Notion sin escribir nada y hacer upsert idempotente.
- Dado el script ejecutado dos veces seguidas, entonces el segundo no crea ni cambia filas.
- Dado un doble falso de Notion que explota ante cualquier escritura, entonces el script termina bien.

### R12. Simulacro (F1-4, ensayado en F1-0/F1-9)
`--simulacro` DEBE ejecutarse contra una rama de Neon, no contra producción, y mostrar recuentos sin efectos permanentes en producción.
- Dado `--simulacro` apuntando a la URL de producción, entonces se niega a ejecutar.

### R13. Mapeo Notion → filas (F1-4)
- Una fila de `ofertas` por URL normalizada; las fusiones de fichas con la misma URL se informan.
- Una fila de `ofertas_usuaria` por cada usuaria de la relación `Usuario` de la ficha.
- Ficha sin usuaria → se asigna a Verónica.
- Ficha con dos usuarias → una fila personal para cada una, con sus propios Estado/notas.
- Cada ficha deja su `notion_page_id` en `ofertas_notion`.
- Dadas 3 fichas con la misma URL y distintas usuarias, entonces 1 fila en `ofertas` y una fila personal por usuaria distinta.

### R14. Parada por usuaria sin cuenta (F1-4)
Si una usuaria de Notion no tiene cuenta en Neon, el simulacro DEBE detenerse con un mensaje que la nombre, sin copiar nada parcial.
- Dado un usuario de Notion desconocido en Neon, entonces el script termina con código distinto de 0 y 0 filas escritas.

### R15. Recuento exacto (F1-4)
Tras la copia DEBE verificarse: URLs distintas de Notion = filas de `ofertas`; fichas × usuarias = filas de `ofertas_usuaria`, por estado y por usuaria. Si no cuadra, aborta (en el corte: no se activa Postgres).
- Dado un desfase de una fila, entonces el script falla y lo indica por estado/usuaria.

### R16. Embeddings copiados, no recalculados (F1-4)
Los vectores de `embeddings_oferta` se copian al catálogo a través de `ofertas_notion`; la copia NO llama a ningún modelo.
- Dado un doble falso del servicio de embeddings que explota, entonces la copia termina bien y los vectores coinciden con los de origen.
- La tabla antigua `embeddings_oferta` se borra solo en F1-11.

---

## D. Fuente de datos y rutas del código

### R17. Interruptor `FUENTE_DATOS` y usuarias solo en Postgres (F1-5a)
`FUENTE_DATOS=notion|postgres` DEBE gobernar todos los lectores y escritores de Notion: `server.py`, `puntuacion.py`, `encaje_core.py`, `rutas_encaje.py`, `api.py`, `notion_resumen.py`, `fuente_master.py`, `mcp_remoto/herramientas.py`/`servicios.py`. Con `postgres`, usuarias y perfiles se leen solo de Neon, y el error `sin_perfil_notion` pasa a `sin_perfil`.
- Dado `FUENTE_DATOS=postgres`, cuando corre cualquier ruta, entonces ningún test ni código llama a Notion (el doble falso explota si se invoca).
- Dado un valor desconocido de `FUENTE_DATOS`, entonces el arranque falla con mensaje claro (no hay valor por defecto silencioso).

### R18. Búsqueda sobre catálogo (F1-5b)
La búsqueda (spec 009) DEBE consultar y escribir el catálogo `ofertas` y la capa personal.
- Dada una URL ya presente en `ofertas`, cuando otra usuaria la encuentra, entonces no se vuelve a descargar y solo se crea su fila en `ofertas_usuaria`.

### R19. Embedding una vez, encaje por usuaria (F1-5b, F1-5c)
El vector de oferta se calcula una vez por oferta y modelo y se reutiliza. El perfil se embebe aparte; `puntuar` calcula coseno(perfil, oferta) con vectores guardados y guarda el resultado en `ofertas_usuaria`.
- Dada una URL conocida con huella igual, cuando se vuelve a procesar, entonces ni se descarga ni se embebe (doble falso de embeddings sin llamadas).
- Dadas dos usuarias con la misma oferta, entonces una sola llamada de embedding de oferta y dos puntuaciones personales.
- Dado un cambio de descripción (huella distinta), entonces se recalcula solo ese vector.

---

## E. Enlaces antiguos

### R20. Enlaces de correos viejos siguen funcionando (F1-6)
Los enlaces Aprobar, Descartar y Mandar Empresa ya enviados (con `pageId` de Notion) DEBEN resolver la fila personal vía `ofertas_notion`, manteniendo el patrón seguro: GET muestra una página y NO actúa (resiste el prefetch); la acción solo ocurre con POST.
- Dado un GET con un `pageId` conocido, entonces 200 con página de confirmación y 0 cambios en BD.
- Dado el POST posterior, entonces el Estado de la fila cambia.
- Dado un `pageId` desconocido, entonces 404 genérico.
- Dado un `pageId` con varias usuarias, entonces se resuelve por el destinatario del enlace; si queda ambiguo, no hace nada y avisa al admin.
- Dado el mismo enlace usado dos veces, entonces la segunda no duplica efectos.

---

## F. API y clientes

### R21. API con clave de máquina para n8n (F1-6)
Existe una API para n8n autenticada con clave de máquina, que acepta ids de Notion y ids nuevos. Sin clave o con clave inválida, 401.
- Dada una petición sin clave, entonces 401.
- Dada la clave de máquina, cuando indica un `usuario_id`, entonces solo opera sobre ese dueño explícito (R8).

### R22. Misma respuesta para ajeno e inexistente (F1-6)
Cualquier id (nuevo o de Notion) que no sea de la usuaria ni de la clave autorizada devuelve la misma 404 que uno inexistente.

### R23. API sin Notion (F1-6)
Con `FUENTE_DATOS=postgres`, la API no importa ni llama a `notion.py` para escribir.

### R24. Workflow de n8n sin Notion (F1-7)
`workflows/PROD/workflow.json` DEBE funcionar sin ningún nodo de Notion (los 12 accesos sustituidos por la API). El workflow anterior queda en `workflows/PROD/backups`.
- Dado el JSON del workflow, entonces no contiene nodos de tipo Notion ni credenciales de Notion.
- Dada la búsqueda de las 9:00, entonces crea filas en Postgres y no en Notion.
- El workflow DEBE partir de `main` con #14-#16 ya fusionados.

### R25. Panel por API (F1-8a lectura; F1-8b editar/eliminar/restaurar)
El panel DEBE leer y escribir por la API en lugar de `desde-notion.ts`, `puente.py` y `/local/acciones.json`, y solo muestra lo de la usuaria autenticada.
- Dado el panel de A, entonces nunca aparece una oferta de B.
- Dado editar, eliminar y restaurar, entonces cada acción afecta solo a filas de la usuaria; eliminar inserta en `huellas_eliminadas` para no reimportarla.

---

## G. Corte y vuelta atrás

### R26. Runbook (F1-9)
`docs/RUNBOOK-corte-notion.md` DEBE listar en orden: pausar n8n, copia final, recuento, `FUENTE_DATOS=postgres`, importar workflow, Notion a solo lectura, token de escritura fuera de Render y n8n; con lista de comprobación de credenciales y variables.
- Dado el runbook, entonces cada paso tiene su comprobación y su acción si falla (abortar).

### R27. `exportar_a_notion.py` (F1-9)
Devuelve a Notion solo lo escrito desde el corte.
- Dado un cambio hecho en Postgres tras el corte, cuando se exporta, entonces aparece en Notion; lo anterior al corte no se reescribe.
- Dado dos ejecuciones, entonces no duplica fichas.

### R28. Vuelta atrás de 7 días (F1-9, F1-10)
Durante 7 días el token de escritura de Notion permanece en el gestor de contraseñas de Verónica. Vuelta: `FUENTE_DATOS=notion`, reimportar workflow anterior, `exportar_a_notion.py`.
- Dado `FUENTE_DATOS=notion` tras la vuelta, entonces el sistema vuelve a leer de Notion.

### R29. Corte único sin doble escritura (F1-10)
No existe ningún estado en que se escriba en ambas fuentes. El día del corte: n8n pausado, copia final, recuento exacto; si no cuadra se aborta y Notion sigue mandando.
- Dado un recuento que no cuadra, entonces `FUENTE_DATOS` no cambia.
- Dado `FUENTE_DATOS=postgres`, entonces ninguna escritura va a Notion.

### R30. Notion en solo lectura y sin token de escritura (F1-10)
La integración de Notion queda en solo lectura y el token de escritura se retira de Render y n8n. Es un control, no una promesa.
- Dado un intento de escritura a Notion tras el corte, entonces 403.

### R31. Sin altas de invitadas antes del cierre (F1-10)
No se da de alta a ninguna invitada mientras la ventana de 7 días esté abierta.
- Dado un intento de alta antes de que Verónica confirme H2, entonces se rechaza.

### R32. Limpieza tras la ventana (F1-11)
Pasados 7 días y con OK de Verónica: se borran las escrituras a Notion, el interruptor `FUENTE_DATOS`, la tabla `embeddings_oferta` y las credenciales de escritura restantes.
- Dado F1-11 aplicado, entonces ningún módulo contiene escrituras a Notion.
- F1-11 NO se fusiona antes de pasados 7 días desde F1-10.

---

## H. Transversales

### R33. Tests herméticos (todos los PR)
La suite nunca llama a Notion, Drive, Google ni modelos; usa fixtures herméticas sin `.env.local`; `pytest -q` pasa completa antes de cada commit; tablas de entrada con `parametrize`.
- Dado `FUENTE_DATOS=postgres`, entonces un doble falso de Notion que explota nunca se dispara.

### R34. Registros sin secretos (todos los PR)
Los logs y errores de la copia, la API y el corte NO DEBEN contener tokens, claves de máquina, URLs de BD con contraseña ni contenido de CV/descripciones completas.
- Dado un fallo en la copia, entonces el mensaje no incluye la cadena de conexión ni el token de Notion.

### R35. Prueba de humo de aceptación del corte (F1-10)
Tras el corte DEBE pasar: 
1. 10 fichas al azar iguales campo a campo entre Notion y Postgres.
2. Un correo viejo con `pageId` funciona en Aprobar (GET sin efecto, POST con efecto).
3. El panel solo muestra lo de la usuaria autenticada.
4. Una escritura a Notion devuelve 403.
5. La búsqueda de las 9:00 del día siguiente crea filas en Postgres.
6. Una URL conocida no se vuelve a descargar ni a embeber.
- Cualquier fallo se trata como motivo de vuelta atrás (R28).

### R20b. Copias previas (F1-0 [VERO])
Antes de cualquier migración existen: `pg_dump` de Neon, rama de Neon y exportación de Notion, con el recuento anotado.
- Dado F1-2 sin copias confirmadas por Verónica, entonces `0011` no se aplica en Neon.

---

## Preguntas abiertas
- Ninguna bloquea la spec. Cadena de PRs confirmada por Verónica.

## Supuestos de la spec
- «Usuaria» de la relación Notion se resuelve por email/cuenta existente en Neon; el criterio exacto (clave de cruce) lo fija el diseño.
- La ambigüedad de fichas con varias usuarias en enlaces viejos se resuelve por destinatario; si el enlace no lo trae, el diseño define cómo se identifica.
