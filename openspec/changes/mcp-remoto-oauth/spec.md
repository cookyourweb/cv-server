# Especificación: MCP remoto con OAuth en cv-server (`mcp-remoto-oauth`)

Describe QUÉ debe ser verdad cuando el cambio esté aplicado. No dice cómo se construye (eso es el diseño).
Palabras clave en sentido RFC 2119: DEBE = obligatorio, DEBERÍA = recomendado, PUEDE = opcional.
Base: spec MCP de autorización 2026-07-28, ADR-003 (varias cuentas de correo), ADR-010 (cuota) y la propuesta `proposal.md`.

## Decisiones fijas (no se reabren)
- OAuth propio DENTRO de cv-server, con piezas del SDK `mcp` 2.3.0. Rechazados: token personal Bearer, Google directo como AS, proxy Google de FastMCP, AS gestionado.
- Render gratis: se acepta que se duerma. Sin plan de pago ni keep-alive. Se avisa a la usuaria.
- Se construye encima del fix de cobro `d4782c3` (rama `fix/cuota-devolver-si-falla-tras-modelo`); no se rehace.
- Extensión MCP Tasks y carta de presentación por MCP: fuera de alcance.

## Preguntas abiertas (NO decididas; no bloquean la spec)
- **P1. Prueba BYOK:** si la generación falla, ¿se devuelve también la prueba BYOK gastada? Hoy NO se devuelve. Hasta que Vero decida, el comportamiento actual se mantiene (ver R30).
- **P2. Start Command de Render:** ¿qué tiene HOY el dashboard? Se supone `gunicorn server:app` (según CHANGELOG), sin confirmar. PR0 no cambia el dashboard sin OK de Vero (ver R33).

---

## A. Autorización MCP (servidor de autorización propio)

### R1. Metadatos del recurso protegido
El servidor DEBE publicar en `/.well-known/oauth-protected-resource` los metadatos PRM (RFC 9728), con `resource` = URL pública del MCP y `authorization_servers` apuntando a su propio servidor de autorización.
- Dado un cliente sin token, cuando pide ese documento, entonces recibe 200 con JSON que contiene `resource` y `authorization_servers`.

### R2. Metadatos del servidor de autorización
El servidor DEBE publicar metadatos RFC 8414 (`/.well-known/oauth-authorization-server`) con `authorization_endpoint`, `token_endpoint`, `revocation_endpoint`, `code_challenge_methods_supported` = `["S256"]` y `client_id_metadata_document_supported` = true. `registration_endpoint` SOLO aparece si el flag de DCR está activo (R10).
- Dado DCR apagado, cuando se piden los metadatos, entonces no hay `registration_endpoint`.

### R3. 401 que guía al cliente
Una petición a `/mcp` sin token o con token inválido DEBE responder 401 con cabecera `WWW-Authenticate: Bearer resource_metadata="<URL del PRM>"`.
- Dado un POST a `/mcp` sin `Authorization`, entonces 401 y la cabecera apunta al PRM.

### R4. PKCE S256 obligatorio
El endpoint de autorización DEBE rechazar peticiones sin `code_challenge` o con método distinto de `S256`. El endpoint de token DEBE verificar el `code_verifier` contra el desafío.
- Dado un `authorize` sin `code_challenge`, entonces error `invalid_request` y no se emite código.
- Dado un `token` con `code_verifier` incorrecto, entonces `invalid_grant`.

### R5. Parámetro `resource` y audiencia
El cliente DEBE enviar `resource` (RFC 8707) en `authorize` y `token`; el servidor DEBE rechazar un `resource` distinto de la URL del MCP. Los access tokens DEBEN llevar `aud` = URL del MCP.
- Dado un `resource` ajeno, entonces `invalid_target`.

### R6. Validación del token en cada petición
En cada petición a `/mcp` el servidor DEBE comprobar: firma o hash conocido, `aud` = URL del MCP, no caducado y no revocado. Si falla cualquiera, 401.
- Dado un token con `aud` ajena, entonces 401.
- Dado un token caducado, entonces 401.
- Dado un token revocado, entonces 401.

### R7. Sin pasar el token de largo
El servidor NO DEBE reenviar el token del cliente a ningún servicio externo (Google, Drive, Notion, modelos). Los tokens de Google solo se usan para el login y no se guardan más de lo necesario.

### R8. Códigos de autorización de un solo uso
Los códigos DEBEN ser de un solo uso, con TTL corto (<= 10 minutos), ligados a cliente, redirect URI, desafío PKCE y `resource`.
- Dado un código ya canjeado, cuando se canjea otra vez, entonces `invalid_grant` y se revocan los tokens emitidos con ese código.
- Dado un código caducado, entonces `invalid_grant`.

### R9. Refresco con rotación y revocación
Cada uso de un refresh token DEBE emitir uno nuevo e invalidar el anterior. Reusar uno ya invalidado DEBE revocar la familia de tokens. Existe endpoint de revocación (RFC 7009). Los tokens DEBEN guardarse con hash, nunca en claro.
- Dado un refresh token usado dos veces, entonces la segunda falla y la familia queda revocada.

### R9b. Redirect URI, `state` y consentimiento
- La redirect URI DEBE coincidir EXACTAMENTE con una registrada para ese cliente (sin comodines ni prefijos). Si no coincide, error mostrado en el servidor, sin redirigir.
- El servidor DEBE enviar y verificar un `state` propio hacia Google, y devolver al cliente el `state` que este mandó.
- El servidor DEBE mostrar una pantalla de consentimiento POR CLIENTE (nombre del cliente y qué permisos pide) antes de emitir el código. Sin aprobación explícita no hay código.
- Dado un `redirect_uri` que no está en la lista del cliente, entonces se rechaza y no hay redirección.
- Dado un `state` de Google que no coincide, entonces se aborta el login.

## B. Identidad

### R11. Login con Google + lista de invitadas
La usuaria se identifica con Google (el servidor es cliente OIDC de Google). Solo entran las del listado de invitadas (reutilizando `autenticacion.py`). Una persona no invitada DEBE ser rechazada antes de emitir ningún código, con mensaje claro.
- Dado un correo de Google no invitado, entonces no se emite código ni token.

### R12. Email solo del token verificado
La identidad (email, `sub`) DEBE salir SOLO del token verificado. Ninguna herramienta acepta email, usuario ni id de usuaria como argumento; si llega, se ignora o se rechaza. Respeta ADR-003 (varias cuentas de correo resueltas al mismo usuario).
- Dado `generar_cv` con un argumento `email` de otra persona, entonces no tiene efecto: se usa la identidad del token.
- El email DEBE venir de un ID token de Google verificado con `email_verified` = true.

## C. Registro de clientes

### R13. CIMD y prerregistro
El servidor DEBE admitir Client ID Metadata Documents (CIMD) y clientes prerregistrados. Prioridad: prerregistro > CIMD > DCR. Prerregistrados:
- claude.ai, redirect `https://claude.ai/api/mcp/auth_callback`.
- Claude Code, callback en `localhost` (puerto variable).
- OpenCode (callback local).
- Dado CIMD, cuando se descarga el documento, entonces se valida que `client_id` sea la propia URL, se usa HTTPS y se limita tamaño y tiempo de descarga (sin SSRF a redes internas).
- Dada una redirect URI de `localhost`, se acepta solo si el cliente la declara; el puerto puede variar solo para clientes nativos de loopback.

### R14. DCR apagado por defecto
El registro dinámico (`/register`) DEBE estar detrás de un flag, APAGADO por defecto. Apagado, `/register` responde 404 (no existe).
- Dado el flag apagado, cuando se llama a `/register`, entonces 404.

## D. Transporte

### R15. Streamable HTTP sin sesión en `/mcp`
`/mcp` DEBE ser Streamable HTTP sin sesión (sin `Mcp-Session-Id`), montado en `api.py`. El estado entre llamadas viaja como argumentos (ids de trabajo), no como sesión.

### R16. Origin y Host
- Si llega cabecera `Origin` no permitida, DEBE responder 403.
- El servidor DEBE tener lista de `Host` permitidos y rechazar el resto.
- Peticiones sin `Origin` (clientes no navegador) se aceptan si el token es válido.
- Dado `Origin: https://evil.example`, entonces 403 aunque el token sea válido.

### R17. Flag para apagar todo
Un flag DEBE permitir no montar `/mcp` ni los endpoints OAuth (rollback). Revocar todos los tokens = borrar las filas del almacén.

## E. Herramientas

### R18. `generar_cv`
- Entrada: `empresa` (texto), `puesto` (texto), `descripcion` (texto), `idioma` (enum `es`|`en`, opcional; por defecto `es`). Límites de tamaño por campo.
- Salida si termina: `ResultadoCV` con `link` (Drive), `idioma` y `avisos` (guardrails).
- Salida si no termina en la espera: estado `en_curso` + `trabajo_id`.
- Dado una entrada válida y generación rápida, entonces devuelve `ResultadoCV`.
- Dado una entrada con `idioma` fuera del enum, entonces error de validación sin gastar cuota.

### R19. `consultar_cv`
- Entrada: `trabajo_id` opcional.
- Con id: devuelve el estado/resultado de ESE trabajo si es de la usuaria.
- Sin id: lista los trabajos recientes de la usuaria (id, empresa, puesto, estado, fecha), nunca los de otras.

### R20. Anotaciones y descripciones
Las dos herramientas DEBEN llevar anotaciones MCP (`readOnlyHint` true en `consultar_cv`; `generar_cv` no es de solo lectura, no destructiva, `openWorldHint` true). La descripción de `generar_cv` DEBE avisar de: arranque en frío (~50 s en Render gratis), generación de 1-2 min, y cómo retomar (`consultar_cv`) si el cliente se cansa.

### R21. Límite de ritmo por usuaria
Las herramientas DEBEN tener límite de peticiones por usuaria (id del token) en una ventana, además de la cuota mensual. Al excederlo: error claro con tiempo de espera, sin tocar cuota ni modelo.
- Dado un exceso de llamadas en la ventana, entonces se rechaza antes de reservar cuota.

## F. Llamadas largas

### R22. Tabla `trabajos_cv`
Cada generación DEBE registrarse en `trabajos_cv` (migración 0009, aditiva, con `downgrade`) con: id impredecible, usuaria, huella, estado, id de reserva de cuota, latido, resultado (link, idioma, avisos), fechas. Estados: `en_cola`, `generando`, `listo`, `fallido`, `interrumpido`, `rechazado`.

### R23. Idempotencia por huella
La huella DEBE ser HMAC(clave del servidor, usuaria + entrada normalizada: empresa, puesto, descripcion, idioma). Una entrada repetida de la misma usuaria DEBE enganchar el trabajo en curso o devolver el resultado guardado (ventana ~30 min), SIN nueva reserva de cuota ni nueva prueba BYOK.
- Dado el mismo `generar_cv` dos veces seguidas, cuando el primero sigue en curso, entonces el segundo devuelve el mismo `trabajo_id` y hay UNA sola reserva.
- Dado un `generar_cv` repetido tras terminar, entonces devuelve el mismo link (mensaje "listo repetido") y NO se vuelve a cobrar.
- Dada una entrada distinta (otro puesto), entonces es un trabajo nuevo.

### R24. Una reserva por trabajo
Cada trabajo DEBE tener a lo sumo una reserva de cuota, guardando su id (gancho `al_reservar` de `d4782c3`). Un trabajo no puede quedar `listo` con su reserva devuelta, ni `fallido`/`interrumpido` con la reserva cobrada.

### R25. Generación desacoplada
La generación DEBE ejecutarse fuera del ámbito de la petición HTTP: si el cliente se desconecta, la generación sigue y su resultado se guarda. (El SDK 2.3.0 cancela el handler al desconectar; no debe cancelar el trabajo.) Un solo trabajo a la vez por proceso es aceptable.
- Dado un cliente que corta a los 5 s, cuando acaba la generación, entonces `consultar_cv` devuelve `listo` con el link.

### R26. Espera configurable
`generar_cv` DEBE esperar hasta N segundos (por defecto ~20, configurable por entorno) a que termine; si no, responde `en_curso` + `trabajo_id`. DEBERÍA enviar notificaciones de progreso mientras espera.

### R27. Latido, barrido y SIGTERM
- Mientras genera, el trabajo actualiza `latido` periódicamente.
- Al arrancar, un barrido DEBE marcar `interrumpido` los trabajos con latido caduco (> 3 min) y devolver sus unidades. No toca trabajos con latido reciente (despliegues solapados).
- En SIGTERM, los trabajos en curso de ese proceso DEBEN marcarse `interrumpido` y devolver unidades.
- Dado un reinicio a mitad, entonces tras el barrido la usuaria ve "interrumpido" y su cuota no baja.

### R28. Caducidad y borrado
- Trabajos `listo`: se conservan 7 días. `fallido` y `rechazado`: 24 h. Después se borran (o se vuelven "no encontrado").
- `DELETE /cuenta` DEBE borrar los trabajos de la usuaria.

### R29. Ids no adivinables y ligados a la usuaria
Los `trabajo_id` DEBEN tener >= 128 bits aleatorios. Consultar un id de OTRA usuaria, inexistente o caducado DEBE dar el mismo mensaje "no encontrado" (sin distinguir casos).
- Dado el id válido de la usuaria A pedido por B, entonces "no encontrado".

### R29b. Sin datos sensibles en logs
Los logs NO DEBEN contener contenido del CV, descripción de oferta, ids de trabajo, ni tokens (acceso, refresco, códigos, secretos). Solo tipos de excepción y contadores.

## G. Cuota y coste (ADR-010 sin cambios)

### R30. Reglas de cuota intactas
Se mantienen: 8 solicitudes/mes, CV 0,7 unidades, tope global 20 EUR, reserva antes del modelo con bloqueo, 429 con `motivo` `cuota`/`tope`, 503 `indisponible`. Un CV por MCP consume igual que por `/generar-cv`. La exención (`CUOTA_EXENTAS`) se aplica por la identidad del token.

### R31. Devolver unidades si no se entrega
Si el modelo respondió pero la entrega falla (DOCX, Drive), o el trabajo se interrumpe, las unidades DEBEN devolverse (`completada` -> `fallida` conservando `coste_real`, como en `d4782c3`). Una anotación fallida en Notion NO devuelve. El error de Drive no filtra `str(e)`.
- Dado un fallo de Drive tras el modelo, entonces el trabajo queda `fallido`, unidades devueltas, y un reintento NO cobra dos veces (una sola unidad neta al final).
- **Abierto (P1):** la prueba BYOK gastada antes de la cuota sigue SIN devolverse hasta decisión de Vero.

## H. Mensajes a la usuaria (textos exactos)

### R32. Texto por estado
Los mensajes DEBEN ser estos (en español, sin jerga, sin ids internos salvo el `trabajo_id` cuando se indica):

| Estado | Texto |
|---|---|
| en_cola | `Tu CV está en cola. Vuelve a pedirlo con consultar_cv en un minuto. Tu id es {trabajo_id}.` |
| generando | `Estoy generando tu CV (suele tardar 1-2 minutos; si el servidor estaba dormido, hasta 1 minuto más). Pregunta con consultar_cv usando el id {trabajo_id}.` |
| listo | `Tu CV está listo: {link}` (más los avisos, si los hay) |
| listo repetido | `Ya tenías este CV hecho, no se te ha cobrado de nuevo: {link}` |
| fallido | `No se pudo generar el CV. No se te descontó nada de tu cuota. Puedes intentarlo de nuevo.` |
| interrumpido | `La generación se interrumpió (el servidor se reinició). No se te descontó nada. Vuelve a pedirlo.` |
| rechazado (cuota) | `Has llegado al límite de tu cuota de este mes. Se renueva el {se_renueva}. Si quieres seguir ahora sin pagar, crea una clave gratuita de Groq y añádela en tu panel, en Cuenta → Tu clave de IA: esas generaciones usan tu clave y no cuentan en esta cuota.` |
| no encontrado | `No encuentro ese trabajo.` |

- "rechazado" por tope global DEBERÍA decir `El servicio ha llegado a su límite de gasto de este mes. Se renueva el {se_renueva}. Si quieres seguir ahora sin pagar, crea una clave gratuita de Groq y añádela en tu panel, en Cuenta → Tu clave de IA: esas generaciones usan tu clave y no cuentan en esta cuota.` (texto complementario, mismo patrón; la clave propia también se salta el tope, ADR-010 9-dic). Sin URL a propósito: no se pudo verificar la página de claves de Groq.
- El mensaje de "fallido" solo puede decir "no se te descontó" si la reserva fue realmente devuelta (R31).

## I. Infraestructura y pruebas

### R33. PR0: paridad Render -> uvicorn
Producción DEBE arrancar con `uvicorn api:app` (o equivalente ASGI) para poder montar `/mcp`. DEBE existir un test de paridad: las rutas que hoy sirve Flask responden igual desde FastAPI. NO DEBE haber un timeout por petición menor que la duración máxima de una generación (hoy `gunicorn --timeout 120` puede matarla). El Start Command del dashboard solo se cambia con OK de Vero. Rollback = volver al Start Command anterior. **Abierto (P2):** valor actual del dashboard sin confirmar.

### R34. PR-T: tests de BD herméticos
Los tests que usan base de datos DEBEN correr contra un Postgres local (docker o servicio de CI), sin depender de `DATABASE_URL_PRUEBAS` remota ni de `.env.local`. Dos ejecuciones seguidas no DEBEN dar `OperationalError`. Los tests nuevos de este cambio (OAuth, trabajos) DEBEN estar en esa base y ser herméticos.
- Dado que no existe `.env.local`, cuando se corre la suite de BD, entonces pasa.

### R35. Migraciones aditivas
Las migraciones 0008 (almacén OAuth: clientes, códigos, tokens con hash) y 0009 (`trabajos_cv`) DEBEN ser aditivas, con `downgrade`, y no tocar tablas existentes.

### R36. Calidad de los tests de seguridad
DEBEN existir tests de abuso que fallen si se rompe la regla: `aud` ajena, redirect no registrado, código reusado, refresh reusado, PKCE ausente, Origin ajeno, usuaria no invitada, id de trabajo ajeno. Se exige ver el rojo antes del verde (TDD estricto) y no relajar tests para que pasen.

## J. No funcional
- R37. La lógica pura (PKCE, audiencia, caducidad, rotación, huella, normalización) DEBE vivir en módulos sin red, probables sin servidor.
- R38. Los secretos (client secret de Google, clave HMAC, tokens) NO DEBEN imprimirse ni loguearse.
- R39. Cada PR < 400 líneas cambiadas, commits convencionales sin atribución de IA.

## Criterios de aceptación globales (de la propuesta)
1. Conector real en claude.ai: login Google, invitada genera un CV y recibe link.
2. Lo mismo en Claude Code.
3. No invitada rechazada; token con otra `aud`: 401.
4. Cliente que abandona: `consultar_cv` devuelve el resultado con una sola reserva.
5. Arranque en frío: la usuaria ve el aviso (descripción de la tool), no un error mudo.
6. Tests de BD verdes de forma estable.
