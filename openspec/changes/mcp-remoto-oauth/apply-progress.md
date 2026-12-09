# apply-progress: mcp-remoto-oauth (slice PR-T)

Rama `mcp/pr-t-bd-hermetica` (desde `fix/cuota-devolver-si-falla-tras-modelo`).

- [x] T.1 Guarda en `conftest.py`: tests `bd_destructiva` abortan (exit 3) si el host no es localhost/127.0.0.1 ni CI. RED visto (2 fallos: el test destructivo intentaba correr contra host remoto). Mutaciones M1 (guarda off), M2 (startswith), M3 (siempre local): cada una mata 2 tests. Test nuevo: `tests/test_guarda_bd_local.py`.
- [x] T.2 `docker-compose.pruebas.yml` + `scripts/bd-pruebas.sh up|down|url`. Sin Docker en marcha (colima roto: falta lima) cae a Postgres.app (pg19 + pgvector 0.8.7) en 127.0.0.1:54329, fsync off. Grupo `bd`: 279 passed en 18 s, dos veces seguidas, sin OperationalError.
- [x] T.3 `CONTRIBUTING.md`: seccion "The test database".
- CI: `.github/workflows/tests.yml` ya tenia service container pgvector pg18; sin cambios.

Suite completa contra BD local: 1604 passed, 2 failed, 61 s. Los 2 fallos (`tests/test_yo_modos.py`) tambien fallan en la base d4782c3 con BD local (1599 passed, 2 failed) y pasan en aislamiento: dependencia de orden preexistente, no tocada.

Tests existentes modificados: ninguno.

# apply-progress: slice PR0 (Render a uvicorn)

Rama `mcp/pr0-uvicorn` (desde `mcp/pr-t-bd-hermetica`). 4 commits, ~380 lineas.

- [x] 0.1 `tests/test_paridad_flask_fastapi.py`: rutas Flask vs FastAPI con listas de excepcion explicitas + matriz CORS (4 origenes x 18 rutas x GET/preflight). RED: `/` no existia en FastAPI y el CORS difería (FastAPI anunciaba metodos a origenes ajenos, CORS global, `localhost:4200` por defecto). GREEN en `api.py`: portada `/` (sin cache) y CORS propio que reutiliza `server._origen_permitido`/`_RUTAS_CON_CORS`. MUT: quitar `_origen_permitido` -> 40 rojos; renombrar `/` -> 3 rojos.
- [x] 0.2 `DELETE /consentimientos/{tipo}` -> 204 sin cuerpo (antes 200 con `["",204]`). `tests/test_consentimiento_borrar_204.py`. RED: 200 != 204.
- [x] 0.3 Filtro `_QuitarQueryString` en `uvicorn.access` (api.py) + test de punta a punta con uvicorn real. MUT: no instalar el filtro -> 4 rojos; no cortar el `?` -> 3 rojos.
- [x] 0.4 `Procfile` y `Dockerfile` con `--workers 1 --timeout-graceful-shutdown 20` (Procfile ademas `--proxy-headers --forwarded-allow-ips='*'`); `tests/test_procfile_uvicorn.py` (incluye CHANGELOG con comando y rollback). MUT: `--workers 2` y `--timeout 60` -> rojo.
- [ ] 0.5 `[VERO]` pendiente: cambiar el Start Command del dashboard (texto en CHANGELOG).

Diferencias de paridad: Flask-only `GET /static/{filename}` (no hay carpeta static; excepcion). FastAPI-only: `/docs`, `/redoc`, `/openapi.json`, `/docs/oauth2-redirect`, `/buscar-para-usuaria/progress`, `/resumen-pendientes` (excepciones declaradas). Corregidas: `/` y CORS. Comportamiento cambiado: FastAPI ya no añade `localhost:4200` solo (hace falta `CORS_ORIGENES`, como Flask).
Tests existentes modificados: ninguno.
Suite completa: 1761 passed, 3 skipped, 2 failed en 62 s; los 2 rojos son los flaky conocidos de `test_yo_modos.py`.

# apply-progress: slice PR1 (migracion 0008)

Rama `mcp/pr1-migracion-0008` (desde `mcp/pr0-uvicorn`). ~230 lineas.

- [x] 1.1 `migraciones/versions/0008_mcp_oauth.py` (`mcp_clientes`, `mcp_codigos`, `mcp_tokens`; SQL a mano con IF NOT EXISTS; downgrade que borra las 3) + `tests/test_migracion_0008.py` (9 tests, 1 destructivo). RED: 8 rojos por `NoSuchTable`/relacion inexistente. CHECK de `origen`/`estado`/`tipo`, UNIQUE de `codigo_hash` (admite NULL), FK a `usuarios` ON DELETE CASCADE en codigos y tokens, indices de caducidad/familia/usuario, y ninguna columna con secreto en claro (solo `hash`, `solicitud_hash`, `codigo_hash`). El test destructivo baja a 0007, hace foto de columnas/CHECK/FK/indices de las tablas existentes, sube y exige que sean identicas.
  MUT (todas en rojo): CHECK origen, CHECK tipo, CHECK estado -> 1 rojo cada una; sin CASCADE en tokens o en codigos -> 2 rojos; `ALTER TABLE usuarios` extra -> rojo en el destructivo; sin indice `familia_id` -> rojo; `codigo_hash` sin UNIQUE -> rojo.
- [ ] 1.2 `[VERO]` aplicar 0008 en Neon prod (pendiente; backup antes).
- `repositorio.borrar_cuenta`: NO se toca aqui. La lista explicita se amplia en J3.9 (con `trabajos_cv`); hoy `DELETE /cuenta` ya limpia las tablas nuevas por CASCADE (probado).
- Suite completa (BD local, destructivos activos): 1773 passed, 2 failed, 65 s. Los 2 son los flaky conocidos de `test_yo_modos.py`.
- Tests existentes modificados: ninguno.

# apply-progress: slice PR2 (logica OAuth pura)

Rama `mcp/pr2-logica-oauth` (desde `mcp/pr1-migracion-0008`). 6 commits. Codigo ~355 lineas + ~650 de tests (pasa el presupuesto de 400 por los tests; el codigo solo no).

- [x] 2.1 `mcp_remoto/oauth_puro.py`: `emitir_token` (256 bits con `secrets`, prefijos `cvmcp_at_`/`cvmcp_rt_`) y `hash_token` (SHA-256). RED: 6 rojos por asercion. MUT: 16 bytes, md5, prefijo fijo -> rojo.
- [x] 2.2 `canonicalizar_recurso`, `resolver_recurso` (`invalid_target`), `audiencia_valida`. Rechaza fragmento, query, userinfo, `%`, `\`, segmentos `.`/`..`/vacios, punto final, ruta no ASCII; host unicode -> punycode; quita puerto por defecto y barra final. 53 tests. MUT: 10 mutaciones; 9 mueren. Superviviente: `isinstance(aud, str)` era redundante, se elimino el codigo.
- [x] 2.3 `redirect_uri_valida`: igualdad exacta; excepcion loopback (localhost, 127.0.0.1, [::1]) con puerto libre, mismo host literal, esquema http y ruta. 54 tests. MUT: 11 + 4 de repaso; supervivientes equivalentes eliminados o cubiertos con tests nuevos (`http:///cb`, ruta con otra mayuscula, `"" == ""`).
- [x] 2.4 `caducidad_codigo` (tope 10 min), `decidir_canje_codigo` (CANJEAR/CADUCADO/REUTILIZADO/INVALIDO), `decidir_refresh` (ROTAR/CADUCADO/REVOCAR_FAMILIA/RECHAZAR), reloj inyectado, fechas sin zona -> ValueError. 18 tests. MUT: 12 de 12 mueren (incluidos limites `<=` vs `<`).
- [x] 2.5 `validar_documento_cimd(url, bytes)` -> `DocumentoCIMD` / `ErrorCIMD`: 64 KB, JSON objeto, `client_id` == URL, URL https canonica sin puerto, 1-10 redirect_uris (https o loopback), solo cliente publico, sin `client_secret*`, nombre saneado. 48 tests. MUT 12: todas mueren (tras quitar `*` redundante de una clase).
- [x] 2.6 `mcp_remoto/config.py`: `ConfiguracionMCP.desde_entorno()` (al llamar), `decidir_montaje` falla cerrado (MCP_URL_PUBLICA, DATABASE_URL, GOOGLE_OAUTH_CLIENT_SECRET; solo nombres), campos secretos `repr=False`. 37 tests. MUT 11: todas mueren.
- Suite completa (BD local): 1985 passed, 4 skipped, 2 failed (flaky conocidos de `test_yo_modos.py`), 77 s.
- Tests existentes modificados: ninguno.


# apply-progress: slice PR3a (proveedor, nucleo)

Rama `mcp/pr3a-proveedor-nucleo` (desde `mcp/pr2-logica-oauth`). Commits: 3.0 `5d2caa3`, 3.1 almacen, 3.2-3.4 proveedor. Codigo 376 lineas (almacen 163 + proveedor 213) + 508 de tests.

- [x] 3.0 `mcp==2.3.0` + `sse-starlette==3.0.3` fijado a mano (las 3.7+ piden starlette>=0.49; FastAPI 0.115.6 exige <0.42). Sin subir FastAPI; `pip check` limpio (starlette 0.41.3). RAM (RSS): api.py solo 93 MB; con el SDK MCP completo (MCPServer + streamable http) 112 MB; limite Render 512 MB.
- [x] 3.1 `mcp_remoto/almacen.py`: canje atomico (UN UPDATE `estado='emitido' AND caduca_en>ahora`; si ya estaba canjeado se revoca la familia), rotacion de refresh (UPDATE con `usado_en IS NULL`; un refresh usado dos veces revoca la familia), tokens solo como hash (acceso 1 h, refresco 30 d), lecturas `leer_acceso`/`leer_refresh`, `revocar_por_token`. RED: stub, 7 rojos por asercion. MUT 14/14 mueren (tras anadir un test de `cargar_codigo` caducado, que era superviviente). El trabajo previo del agente cortado: `almacen.py` estaba VACIO (0 lineas); los tests (136 lineas) estaban bien planteados y se mantuvieron.
- [x] 3.2 `proveedor.py` authorize: challenge S256 de 43 chars base64url (si no, invalid_request sin guardar nada); `resource` ajeno -> invalid_target; `ClienteCV.validate_redirect_uri` usa `redirect_uri_valida` (exacta + loopback con otro puerto) y el SDK responde 400 SIN redirigir; guarda la solicitud (hash) y manda a `/oauth/consentimiento`.
- [x] 3.3 token: `exchange_authorization_code` canjea y emite en UNA transaccion; el `invalid_grant` se lanza FUERA de ella (si no, el rollback deshace la revocacion de la familia). `resource` ajeno -> invalid_target tambien en /token via `endurecer_rutas` (el SDK 2.3.0 NO pasa el `resource` del /token al proveedor: lo ignora) y sobre el recurso guardado en codigo/refresh. Un codigo/refresh de otro cliente no se gasta.
- [x] 3.4 `load_access_token`: hash conocido, tipo acceso, no revocado, no caducado y audiencia = nuestro MCP (si no -> None -> 401 con `resource_metadata`). Probado tambien con el middleware real del SDK.
- MUT proveedor 25: 24 mueren; 1 superviviente (lanzar el error DENTRO de la transaccion cuando `canjear_codigo` pierde la carrera tras la comprobacion previa): solo se alcanza con concurrencia real; el invariante lo cubre a nivel almacen `test_concurrent_redeems_have_exactly_one_winner` y el comentario del codigo. Mutaciones que SOBREVIVIAN en la 1a pasada (comprobaciones de cliente, `resource` del refresh, alcances) se arreglaron con tests nuevos y comprobaciones previas.
- Hallazgos SDK 2.3.0: `/revoke` exige la clave `client_secret` aunque vaya vacia (clientes publicos); `RevocationOptions` viene apagado (activarlo en el montaje, 3.6); el SDK compara redirect_uri exacto (por eso `ClienteCV`).
- Suite completa (BD local): 2024 passed, 4 skipped, 2 failed (flaky conocidos `test_yo_modos.py`), 71 s.
- Tests existentes modificados: ninguno.

# apply-progress: slice PR3b (Google + montaje)

Rama `mcp/pr3b-google-montaje` (desde `mcp/pr3a-proveedor-nucleo`). Codigo ~315 lineas (consentimiento 194 + montaje 121) + ~15 en almacen y ~22 en api.py; tests ~660.

- [x] 3.5 `mcp_remoto/consentimiento.py`: pantalla por cliente (nombre y host de vuelta escapados con `html.escape`; `X-Frame-Options: DENY`, CSP `frame-ancestors 'none'`, `no-store`). Estado en UNA cookie `__Host-mcp_login` (Secure, HttpOnly, Path=/, SameSite=Lax, sin Domain) firmada con HMAC (clave derivada de `GOOGLE_OAUTH_CLIENT_SECRET`): solicitud, `state` propio hacia Google y verificador PKCE. El POST exige que la cookie sea de ESA solicitud (anti-CSRF y anti-enlace-ajeno). `state` distinto, ausente, cookie sin firma valida o solo de la etapa 1 -> 400 sin llamar a Google. MUT 13/13 mueren (2 supervivientes iniciales -> tests nuevos: cliente desaparecido y cookie de etapa 1 con `state` no vacio).
- [x] 3.6 callback: canje con Google (inyectado), `verificar_token` TAL CUAL (`email_verified`, audiencia, emisor, firma) + el mismo callback de invitadas que usa api.py (`_autorizar_invitada`) + `usuarias.resolver_o_crear`. No invitada / token malo / email sin verificar / error de Google -> redireccion al cliente con `error=access_denied` (o `temporarily_unavailable` si Google o la BD fallan) y SIN codigo. Codigo emitido con `almacen.emitir_codigo` (solo si la solicitud sigue pendiente: el callback no se puede repetir aunque se conserve la cookie). MUT 6/6 (1 superviviente inicial: autorizar y resolver estaban acoplados en el fake; se separaron) + 2/2 en `autenticacion.py` (email_verified ignorado, audiencia ignorada).
- [x] 3.7 `montaje.rutas_metadatos`: PRM del SDK + metadatos del AS propios (se sustituye la ruta del SDK) con `client_id_metadata_document_supported: true`; sin `registration_endpoint` (DCR apagado). Test canario: si el SDK empieza a anunciar CIMD, falla y se puede borrar el parche. Test: nuestro documento == el del SDK + solo ese campo.
- [x] 3.8 `mcp_remoto/montaje.py`: `montar()` lee el flag AL LLAMAR; apagado o config incompleta (solo se loguea el NOMBRE de lo que falta) no monta nada; monta en `/` al final (rutas propias ganan); `/register` -> 404; `RevocationOptions(enabled=True)`; `/token` con `endurecer_rutas`. `middleware_acceso`/`exigir_token` listos para J3: un id_token de Google (aunque lleve `aud` = URL del MCP) da 401 con `resource_metadata`. `canjear_con_google` devuelve SOLO el id_token (R7). `api.py`: `montar_mcp()` al final, con `_autorizar_invitada`, `OIDC_AUDIENCIA` como client id de Google y `_sin_clientes` hasta PR4. MUT 12/12 en montaje + 2/2 en api.py.
- Fix: `hash_token("")` lanzaba ValueError -> 500 con `?solicitud=` vacio; ahora 400.
- Con el flag ENCENDIDO, una ruta desconocida la contesta la sub-app Starlette (texto `Not Found`), no FastAPI (`{"detail":"Not Found"}`). Solo cambia con el flag activo.
- Suite completa (BD local): 2085 passed, 4 skipped, 2 failed (flaky conocidos `test_yo_modos.py`), 71 s.
- Tests existentes modificados: ninguno.
- `[VERO]` de 3.6 pendiente: ver informe (Google Cloud Console).


# apply-progress: slice PR4 (registro de clientes)

Rama `mcp/pr4-registro-clientes` (desde `mcp/pr3b-google-montaje`). 6 commits de codigo y tests + 1 de docs. Codigo ~340 lineas (cimd 121, clientes 104, proveedor +47 netas, resto cableado) + ~730 de tests.

- [x] 4.1 `mcp_remoto/cimd.py` (`DescargadorCIMD`): solo https y puerto 443; DNS resuelto UNA vez y TODAS las IP deben ser publicas (`is_global`, sin multicast, IPv4-mapeada desenvuelta; una IP literal en la URL tambien se comprueba, sin DNS); conexion a ESA IP con el certificado verificado contra el nombre (`http.client` con `connect` propio: `socket.create_connection((ip, 443))` + `server_hostname=host`); sin redirecciones (solo 200); cuerpo leido en trozos y cortado a 64 KB (no se confia en Content-Length); 3 s de conexion y 5 s totales (reloj inyectado, tambien contra el goteo lento); cache de 5 min solo de exitos; despues `validar_documento_cimd` (PR2). 94 tests, sin red. RED: 81 de 90 rojos con un stub ingenuo SIN defensas (el resto pasaba por vacuidad). MUT 31: mueren 27; 2 supervivientes reales (IP no parseable, puerto no numerico) -> tests nuevos y mueren; 4 equivalentes: quitar el desenvolver de IPv4-mapeada (en Python 3.12.14 `is_global` ya lo hace; se deja por si cambia la version), los dos topes del bucle de 64 KB (el tope de la lectura y `validar_documento_cimd` repiten el limite) y una mutacion mia vacia.
- [x] 4.2 `mcp_remoto/clientes.py`: `prerregistrados(entorno)` (fabrica: `claude-ai` con `https://claude.ai/api/mcp/auth_callback`, `claude-code` con `http://localhost/callback` y `127.0.0.1`, `opencode` con `http://127.0.0.1:19876/mcp/oauth/callback`; todos PUBLICOS) + `MCP_CLIENTES` (JSON, puede sustituir uno de fabrica; `secreto_var` nombra la variable; el valor se lee al buscar y no se guarda; un `client_secret` en el JSON, variable ausente/vacia o redirect insegura descartan la entrada). `BuscadorClientes.buscar`: prerregistro > CIMD (solo ids `https://`) > DCR. Cableado en `api.py` como `buscar_cliente` (adios `_sin_clientes`); la BD de DCR solo se toca con `MCP_DCR_ACTIVO` encendido. 19 + 3 tests. MUT 22: todas mueren (2 supervivientes iniciales eran mutaciones mias vacias o un caso sin test: JSON que no es lista -> test nuevo).
- [x] 4.3 DCR tras `MCP_DCR_ACTIVO` (apagado por defecto: `/register` 404 y sin `registration_endpoint`, tests de PR3b intactos). Encendido: `/register` del SDK con la guarda `_revisar_solo_publico` delante (cuerpo <= 16 KB, JSON objeto, `token_endpoint_auth_method` == `none` EXPLICITO, ningun `client_secret*`) + `ProveedorCV.register_client` (publico, redirect https o loopback, guarda en `mcp_clientes` origen dcr). Alcance por defecto y unico: `cv`. Refactor: `_ExigirRecurso` -> `_RevisaCuerpo` generico (mismo comportamiento, tests de /token intactos). 44 tests (BD local). MUT 20: todas mueren (4 supervivientes iniciales, porque las dos capas se tapaban entre si -> tests de cada capa por separado).
- Decisiones: no se acepta `none` por omision en DCR (el SDK pondria `client_secret_post` y fabricaria un secreto). `MCP_CIMD_HOSTS_PERMITIDOS` (lista blanca opcional del diseno) NO se hizo: queda para quien lo pida. Sin limite de registros por hora en DCR: con el flag apagado no importa; si algun dia se enciende, anadirlo.
- `[VERO]`: los client_id de fabrica (`claude-ai`, `claude-code`, `opencode`) los elegimos nosotros; hay que usarlos tal cual al configurar cada cliente (Claude Code: `--client-id claude-code`). El puerto 19876 de OpenCode es el que recordamos de su documentacion: confirmar al probar de verdad.
- Suite completa (BD local): 2245 passed, 4 skipped, 2 failed (flaky conocidos `test_yo_modos.py`), 122 s.
- Tests existentes modificados: ninguno (solo se anadieron tests a `test_mcp_montaje_api.py`).



# apply-progress: slice J1 (migracion 0009 trabajos_cv)

Rama `mcp/j1-migracion-0009` (desde `mcp/pr4-registro-clientes`). Codigo: migracion 50 lineas; tests `tests/test_migracion_0009.py` 156 lineas, 12 tests.

- [x] J1.1 `migraciones/versions/0009_trabajos_cv.py` (aditiva, `IF NOT EXISTS`, `downgrade` = DROP TABLE). Columnas: id uuid aleatorio, `usuario_id` NOT NULL CASCADE, `client_id`, `huella` NOT NULL, `estado` CHECK, `empresa/puesto/idioma` (solo para listar), `reserva_id` -> `gastos_generacion` ON DELETE SET NULL, `resultado jsonb`, `error_codigo`, `instancia`, `latido`, `creado_en`, `terminado_en`. SIN descripcion ni contenido del CV (test lo vigila). Indices: `(usuario_id, creado_en DESC)`, UNICO PARCIAL `(usuario_id, huella) WHERE estado IN ('en_cola','generando')`, `(estado, latido)`.
- [x] J1.2 Desajuste spec/diseno resuelto: MANDA LA SPEC. Estados `en_cola/generando/listo/fallido/interrumpido/rechazado` (el diseno decia `pendiente/en_curso/hecho` y no tenia `rechazado`; `rechazado` es necesario para el texto de cuota agotada, R32). Retencion 7 d / 24 h (R28) es logica de limpieza (J3.9), no de la migracion; el valor de 48 h del diseno queda sin efecto. Activos para el indice unico = `en_cola` y `generando`.
- `trabajos_almacen.py` (citado en J1.1) NO se hizo: las funciones se deciden con el ejecutor (J2); escribirlas ahora seria codigo especulativo sin consumidor.
- RED: la tabla no existia; 9 de 11 tests fallan por `NoSuchTable` (2 tests de rechazo "pasaban" por vacuidad porque cualquier error cuenta; quedan cubiertos por la mutacion). Test de downgrade 0009->0008->head compara una foto de columnas, checks, FKs e indices de TODAS las tablas existentes (mismo patron que 0008; solo corre con `ALLOW_DESTRUCTIVE_DB_TESTS=1`).
- MUT 25/25 mueren: CHECK a `true`, sin `rechazado`, nombres del diseno; indice unico sin huella / sin usuaria / no parcial / solo `en_cola` / incluyendo `listo`; CASCADE quitado o cambiado a SET NULL; `reserva_id` sin FK, con CASCADE o sin ON DELETE; NOT NULL de usuaria/client/huella; sin default de id o de estado; `resultado` text; indices de usuario y de latido; columna `descripcion` anadida; sin `latido`; downgrade vacio; tocar una tabla existente (ALTER usuarios con downgrade simetrico, lo caza la foto). Nota: una mutacion que anade una columna a `usuarios` SIN deshacerla en el downgrade no la caza la foto (la columna ya existe antes de fotografiar); la foto solo caza cambios reversibles.
- `[VERO]` pendiente: aplicar 0009 en Neon prod (con backup) cuando se decida.
- Suite completa (BD local): 2256 passed, 5 skipped, 2 failed (flaky conocidos `test_yo_modos.py`), 211 s (maquina lenta ese rato; antes ~120 s).
- Tests existentes modificados: ninguno.


# apply-progress: slice J2a (huella y cuota)

Rama `mcp/j2a-huella-cuota` (desde `mcp/j1-migracion-0009`). Codigo ~95 lineas (huella 47, reserva_trabajo 17, cuota +20, server +12); tests ~275.

- [x] J2.1 `mcp_remoto/huella.py`: `huella(usuario, empresa, puesto, descripcion, idioma)` = HMAC-SHA256(`MCP_HUELLA_SECRETO`, campos normalizados unidos con `\x1f`), hex. Clave leida AL LLAMAR; vacia o ausente -> `ErrorHuella` (solo nombra la variable). `iguales` con `hmac.compare_digest`. Normalizacion: NFC + `casefold` + recortar y colapsar espacios (`split()`, que ademas parte por `\x1c-\x1f`: el separador no puede colarse dentro de un campo). NO se usa NFKC (cambiaria el significado de simbolos) ni se quitan signos de puntuacion/acentos (otra oferta). MUT 21: 20 mueren; 1 equivalente (poner el valor de la clave en el mensaje del error: ya esta vacio cuando se lanza).
- [x] J2.2 `generar_cv_core(..., al_reservar=None)`: se encadena con la lista `reservas` de d4782c3 (el reembolso por fallo tras el modelo sigue igual). `cuota.generar`: si `al_reservar` lanza, la reserva se cierra `fallida` (si nadie guarda el id, quedaria cobrada para siempre). `mcp_remoto/reserva_trabajo.py::ReservaUnica`: gancho del trabajo; un 2.o id lanza `ErrorDobleReserva`. La decision de NO volver a llamar al nucleo si el trabajo ya tiene reserva es del ejecutor (J2.6).
- [x] J2.3 `cuota.cerrar_interrumpida(reserva_id)`: `reservada` -> `marcar_fallida`; si no, `completada` -> `devolver_unidades`; `None` -> False; errores de BD NO se tragan. MUT 11 (mc) + 3 (server) + 3 (reserva_trabajo): todas mueren. Escenarios: Drive cae tras el modelo -> fallida, reintento = 1 unidad neta; Notion falla tras entregar -> NO devuelve.
- Nota: el nucleo convierte `RuntimeError` en `CVError(503, str(e))` (comportamiento previo); un fallo del gancho con `RuntimeError` filtraria su texto. El ejecutor debe lanzar otro tipo.
- Tests existentes modificados: ninguno. Los dos commits de J2.2 y J2.3 van juntos (`feat(cuota)`) porque comparten fichero de tests y `cuota.py`.


# apply-progress: slice J2b (ejecutor, latido y barrido)

Rama `mcp/j2b-ejecutor` (desde `mcp/j2a-huella-cuota`). Codigo ~456 lineas (`trabajos_almacen` 151, `trabajos` 208, `ejecutor` 97); tests ~538. Supera la estimacion (~300): el desglose de tareas se queda, pero avisar del presupuesto de revision si se abre PR.

- [x] J2.4 `mcp_remoto/ejecutor.py`: `ThreadPoolExecutor(max_workers=1)`; `encolar` cuenta trabajos en vuelo y lanza `Ocupado` con `COLA_MAXIMA=3`; `Parado` tras `parar()`. `Latido(paso, intervalo=30)`: hilo daemon, un fallo no lo mata. El future nunca se espera con `await`: test de cancelacion de la espera (D10) confirma que el trabajo sigue.
- [x] J2.5 `trabajos_almacen.interrumpir_instancia` (solo los activos de ESTE `instancia`) e `interrumpir_caducados` (`COALESCE(latido, creado_en) < ahora-3min`). `Trabajos.barrer()` corre al arrancar y `Trabajos.parar()` en el apagado; ambos cierran la reserva con `cuota.cerrar_interrumpida`. Latido periodico por instancia (incluye `en_cola`: empiezan a latir al crearse).
- [x] J2.6 `mcp_remoto/trabajos.py`: `Trabajos.pedir` calcula la huella, devuelve el `listo` de los ultimos 30 min sin cobrar ni encolar, engancha el `en_cola/generando` existente (mismo id) y si no crea con `INSERT ... ON CONFLICT DO NOTHING` (el indice unico parcial decide la carrera). `consultar(usuario_id, id)` filtra por dueña (IDOR). El gancho del ejecutor llama a `ReservaUnica` y ademas guarda con `guardar_reserva` (una sola vez en BD). Si la cola esta llena, el trabajo queda `fallido`/`ocupado`.
- Errores: `_codigo_de_error` traduce por `status` del `CVError` (429 cuota, 500 drive, 502 master_ilegible, 503 modelo_no_disponible, resto interno). El mapeo fino a mensajes es J3.
- MUT (5): quitar `reserva_id IS NULL`; cola con `>`; barrido sin los 3 min; parada sin filtrar instancia; ignorar el `listo` reciente. Las 5 mueren. Tambien se re-verifico J2a con 2 mutaciones (huella fail-open, no liberar la reserva): mueren.
- Suite completa (BD local): 2338 passed, 5 skipped, solo los 2 flaky conocidos de `test_yo_modos.py`, 121 s.
- Tests existentes modificados: ninguno.
- Deuda detectada para J3a: un rechazo de cuota (429) hoy queda `fallido`; R32 pide `rechazado`. Añadir `marcar_rechazado` y ajustar el test antes de montar las herramientas.


# apply-progress: slice J3a (herramientas, errores, limites)

Partida en dos ramas encadenadas, desde `mcp/j2b-ejecutor`: `mcp/j3a1-errores-limites` (errores + limites) y `mcp/j3a2-herramientas` (identidad, resumen, `recientes`, herramientas). Codigo ~423 lineas (errores 114, limites 59, herramientas 157, identidad 18, resumen 29, resto en `trabajos*`); tests ~715. Sin subir.

Commits, en orden: `96cc593` (rechazado en vez de fallido), `a7aa832` (catalogo + ToolError), `e861e44` (limites) = j3a1; `11dd475` (identidad, resumen, recientes), `05fe947` (mensajes de validacion + causa concreta), `a300e6d` (test de recientes), `7941cb7` (herramientas) = j3a2. Nota de frontera: `96cc593` (la deuda de J2b) quedo ANTES de `a7aa832`, asi que cae en j3a1 aunque conceptualmente es de j3a2. No se reescribio la historia.

- [x] J3.1 `mcp_remoto/herramientas.py::Herramientas.generar_cv`: dependencias inyectadas (`quien`, `email_de`, `buscar_en_notion`, `trabajos`, `limites`). Orden: validar (idioma `es|en`, por defecto `es`; campos no vacios; topes 200/200/20000, elegidos aqui) -> limite -> perfil Notion -> `trabajos.pedir`. `**_ignorados` descarta un `email` de los argumentos. `usuario_id` y `client_id` salen de `quien()` (el token); el email, del buzon principal. MUT: email ajeno ignorado (2 variantes), idioma invalido sin gastar nada, idioma por defecto.
- [x] J3.2 `consultar_cv`: con id propio, sin id (5 recientes en 48 h, de la usuaria), id ajeno / inexistente / mal escrito = MISMO "No encuentro ese trabajo." (R29). Tambien pasa por el limite (60/h). MUT: mensaje distinto para id mal escrito, consultar con otra usuaria, recientes de otra, `ORDER BY` ascendente, `LIMIT` de 7.
- [x] J3.3 Anotaciones (`ToolAnnotations`: generar no solo-lectura, no destructiva, idempotente, openWorld; consultar solo-lectura) y `DESCRIPCION_GENERAR` (arranque ~50 s, 1-2 min, `consultar_cv` sin argumentos, no cobra dos veces).
- [x] J3.4 `errores.py`: textos de R32 letra por letra, `desde_cverror` por status (nunca `CVError.message`), `desde_excepcion`. Ampliado: `validacion(...)` y un `fallido` con `error_codigo` conocido dice su causa (drive, master_ilegible, modelo, byok, sin_perfil, ocupado). Opcion A: sin perfil en Notion -> `sin_perfil_notion` sin llegar a `trabajos.pedir`. Revision del trabajo de la rama anterior: textos verificados contra R32 sin diferencias.
- [x] J3.5 `limites.py`: ventana deslizante 1 h, 6 generar / 60 consultar, `MCP_LIMITE_GENERACIONES_HORA`, reloj inyectable, espera en el error, un rechazo no cuenta, memoria acotada. Se comprueba ANTES de Notion y de reservar (MUT: orden invertido muere). La exencion `CUOTA_EXENTAS` (R30) NO se toca aqui: vive en `cuota.generar`, dentro del ejecutor, y ya se aplica por email del token.
- Deuda de J2b saldada (`96cc593`): `marcar_rechazado`; un 429 queda `rechazado` con `error_codigo` `cuota`/`tope` y `se_renueva` en `resultado`. Se ajusto `test_un_fallo_antes_del_modelo_no_tiene_reserva_que_cerrar`: antes simulaba un 429 y esperaba `fallido`/`cuota`, lo cual contradice R32; ahora simula un 500 de Drive (sigue `fallido`/`drive`) y los casos de 429 tienen tests propios. La asercion no se debilito: cambio el escenario.
- Revision de lo que dejo el agente interrumpido: los 3 commits traen tests reales; se verifico con mutaciones (`>=` por `>` en limites, pasar `CVError.message`, quitar el filtro de usuaria en `recientes`, no distinguir 429 en `_ejecutar`): todas mueren. Habia un cambio SIN commit en `trabajos_almacen.py` (`creado_en >= :d` sustituido por `:d IS NOT NULL`): era una mutacion a medias que no se restauro; se descarto con `git checkout`. Ese test de 48 h lo mata.
- Suite completa (BD local): 2461 passed, 5 skipped, solo los 2 flaky de `test_yo_modos.py`, 79 s. Tests existentes modificados: uno (el de arriba).
- Para J3b: `Herramientas(quien=..., email_de=..., buscar_en_notion=notion.buscar_usuario_por_email, trabajos=..., limites=Limites.desde_entorno(os.environ))`. Falta el adaptador MCP (registrar con `ANOTACIONES_*` y `DESCRIPCION_*`, `quien()` desde `get_access_token()`), la espera de 20 s con progreso y que un `ToolError` salga como error de herramienta.


# apply-progress: slice J3b (transporte `/mcp`, espera, retencion, e2e)

Partida en dos ramas encadenadas desde `mcp/j3a2-herramientas`: `mcp/j3b1-retencion-espera` (retencion, borrar_cuenta, espera, config; ~117 lineas de codigo) y `mcp/j3b2-transporte` (adaptador, montaje, ciclo de vida, `api.py`, e2e; ~237 de codigo). Tests ~970. Sin subir. Codigo total 354 lineas.

- [x] J3.6 `mcp_remoto/transporte.py`: `Adaptador` (async; cada funcion sincrona de `Herramientas` va a un hilo con `to_thread`), `crear_servidor` (SDK `MCPServer`, `add_tool` con `ANOTACIONES_*`/`DESCRIPCION_*`, `structured_output=False`: el JSON va como texto), `endpoint_mcp` (SDK `streamable_http_app(stateless_http=True)`; se reutiliza solo su endpoint ASGI, sin sesion). `montaje.construir_app(servicios=...)` anade `Route("/mcp", exigir_token(...))` y el middleware de acceso. Sin token / token ajeno / de otra audiencia / id_token de Google -> 401 con `resource_metadata`. `quien_del_token()` = `usuario_id_de(token.subject)` + `client_id` del token. `Herramientas.estado_de` (nuevo, sin gastar limite) lo usa la espera.
- [x] J3.7 `seguridad(config)`: Origin presente y no listado -> 403 aunque el token valga; sin Origin pasa; Host no listado -> 421. Lista de hosts = el de `MCP_URL_PUBLICA` + `MCP_HOSTS_PERMITIDOS`; origenes solo `MCP_ORIGENES_PERMITIDOS` (por defecto ninguno). Variables en `config.py` (`espera_segundos`, `hosts_permitidos`, `origenes_permitidos`).
- [x] J3.8 `mcp_remoto/espera.py`: consulta el estado cada 1 s hasta `MCP_ESPERA_SEGUNDOS` (20 por defecto, tope 120, un valor roto vuelve a 20), progreso cada 5 s por `ctx.report_progress`; NUNCA espera al future. `montaje.ciclo_de_vida` + `registrar_ciclo`: `trabajos.arrancar()` (barrido), `session_manager.run()` y, al parar, `trabajos.parar()`; un fallo del barrido no tumba la API. `api.py`: `montar_mcp` pasa `servicios=` (fabrica que solo se llama si se monta). `mcp_remoto/servicios.py` ensambla `Trabajos`+`Ejecutor`+`Limites`+identidad+Notion.
- [x] J3.9 `trabajos_almacen.borrar_vencidos` (7 d `listo`; 24 h `fallido`/`rechazado`/`interrumpido`; nunca un activo) llamada dentro de `pedir`/`consultar`/`recientes` (limpieza perezosa). `repositorio.TABLAS_MCP` y `_borrar_lo_del_mcp` (explicito y antes de borrar la usuaria; salta una tabla ausente: antes de aplicar 0008/0009 en Neon `DELETE /cuenta` sigue funcionando). Nota: la FK en cascada YA borraba estas filas; el test de las tablas "con datos" pasaba antes de implementar, por eso hay otro que mira las sentencias y su orden.
- [x] J3.10 `tests/test_mcp_e2e.py`: /authorize -> consentimiento -> callback (Google simulado) -> /token -> `/mcp` (tools/list, generar_cv, consultar_cv con y sin id; repetir = mismo trabajo y UNA reserva real en `gastos_generacion`); otra usuaria no ve el trabajo; el cliente cuelga (cancelacion de la peticion ASGI) y despues `consultar_cv` da `hecho` con una reserva; logs del servidor sin token, ids, oferta, correo ni codigos.
- Hallazgos: (1) el SDK antepone `Error executing tool <nombre>: ` al texto de un `ToolError` (el texto del catalogo va ENTERO detras; el test comprueba el final). Una excepcion rara sale con el mensaje `interno`. (2) `sse_starlette` registra a DEBUG cada trozo enviado, con el link y el id del trabajo: al montar se fija su nivel a INFO (R29b; test con root en DEBUG). (3) Sin `MCP_HUELLA_SECRETO` no se monta nada (falla cerrado, se loguea solo el nombre). (4) Con el flag apagado `api.py` ya cargaba el SDK antes de este cambio (lo trae `montaje`); no empeora.
- MUT (todas mueren salvo lo indicado): Origin/Host (proteccion off, hosts `*`, origen ajeno anadido), sin `exigir_token`, tope de espera ignorado (20 fijo), sin progreso, `stateless_http=False`, ciclo sin registrar, sin `arrancar`, sin `parar`, barrido sin `try`, flag apagado (`decidir_montaje`), retencion (7 d->1 d, 24 h->7 d, sin `interrumpido`, `<`->`>`, estado listo ampliado, sin la llamada en consultar/recientes/pedir), `borrar_cuenta` (sin una tabla, sin la llamada, sin el filtro de usuaria, sin el `if` de tabla existente), espera (sin `min`, intervalo 3 s y 9 s, `>=`->`>`, sin `try` del aviso, sin el corte por `None`, sin filtrar estado final, tope +5), config (host propio, tope 120, 30 s, `< 0`), `estado_de` (sin usuaria, con limite). Corte del cliente: se simula un adaptador que cancela el trabajo al cancelarse la espera (equivalente a `await` del future): muere en el test del adaptador. SUPERVIVIENTE EXPLICADO: la misma mutacion NO muere en el e2e por ASGI, porque cancelar la peticion en el transporte de pruebas no cancela el handler del SDK; el e2e prueba el resultado (el trabajo acaba y se recupera), el test del adaptador prueba la causa.
- Tests existentes modificados: `tests/test_mcp_montaje_api.py` (dos entornos con flag encendido ganan `MCP_HUELLA_SECRETO`, necesario porque ahora el montaje exige esa variable; `_estado_del_arranque` gana un parametro `ruta` con el valor de antes por defecto) y `tests/test_mcp_transporte.py` es nuevo. Ninguna asercion debilitada.
- Suite completa (BD local): 2530 passed, 5 skipped, solo los 2 flaky de `test_yo_modos.py`, 109 s.



# apply-progress: slice PR6 (documentacion)

Rama `mcp/pr6-docs` (desde `mcp/j3b2-transporte`). Solo documentacion, sin subir.

- [x] 6.1 `docs/ADR-013-mcp-remoto-oauth.md` (ingles, como los demas ADR): contexto, decision, alternativas rechazadas, consecuencias, huecos del SDK 2.3.0 con su apaño, modelo de amenazas y como apagarlo. `docs/RUNBOOK-mcp-remoto.md` (espanol, para Veronica): lista de puesta en marcha en orden con `[TU OK]` en cada paso real, variables solo por nombre, clientes, pruebas J3.11 e interruptor de emergencia. `README.md` (seccion corta y entrada ADR-013), `CHANGELOG.md` (entrada Unreleased), `AGENTS.md` (una linea).
- ADR-010 NO se toco: la enmienda de d4782c3 (unidades devueltas si el CV no se entrego) ya estaba en su regla 4. El ADR-013 la menciona.
- Dicen expresamente que NO esta en marcha. Sin secretos.
- Suite completa (BD local): 2530 passed, 5 skipped, solo los 2 flaky de `test_yo_modos.py`, 122 s.
- Pendiente: J3.11 y toda la puesta en marcha `[VERO]` (ver RETOMAR.md y el runbook).


# apply-progress: arreglos de la verificación

Rama `mcp/verify-arreglos` (desde `mcp/pr6-docs`, sin subir). Commits: `6b03899` (C1), `1d803a0` (W1), `4f70caf` (W3), y el de docs (S1, S3).

- [x] C1: `tests/test_migracion_0008.py`: `_foto_de_lo_existente(motor, tablas)` compara solo las tablas presentes en 0007 (sin lista fija). Test EXISTENTE modificado porque su supuesto (solo 0008 añade tablas) dejó de ser cierto con 0009; la regla del producto no cambió. RED/VERDE/MUT vistos.
- [x] W1: test e2e nuevo en `tests/test_mcp_e2e.py` (`obtener_token` gana el parámetro opcional `antes`). El test de proveedor ya existía (el informe se equivocó). MUT: comprobación PKCE del SDK desactivada -> mueren ambos.
- [x] W3: `exc_info=True` fuera de `trabajos.py` y `ejecutor.py`; 2 tests nuevos (`test_mcp_ejecutor.py`, `test_mcp_trabajos.py`). RED, VERDE, MUT (restaurar exc_info) rojo.
- [x] S1 (docstring de `cimd.py`) y S3 (`design.md`).
- Pendiente: W2 (producto), W4 (aviso de tamaño al abrir PR) y toda la puesta en marcha `[VERO]`.


# apply-progress: BYOK no consume cuota (9-dic)

Rama `fix/byok-sin-cuota` (desde `mcp/verify-arreglos`, sin subir). Decisión de Verónica: con su clave propia activa NO se gasta la cuota mensual ni el tope global de la dueña (la dueña no paga nada).

- [x] `cuota.generar_con_clave_propia`: ni reserva ni fila en `gastos_generacion` (se eligió no tocar el libro: lo más limpio, el libro solo guarda lo que paga la dueña). `server.py` la usa en `/generar-cv` y `/generar-carta` (y por tanto en el MCP) cuando el modo es `key`.
- [x] Coste: en modo `key` no hay fallback a claves de la dueña. `call_llm_invitada(api_key=...)` ya no caía a Groq (test existente). Hallazgo: una usuaria EXENTA con clave propia iba por `call_llm_calidad` (Claude + Groq de la dueña); ahora siempre va por su clave. Modo `key` sin valor de clave -> 503 (antes `api_key=None` habría usado las claves de la dueña).
- [x] Trial: sigue pagado por la dueña y pasa por cuota y tope (tests).
- [x] Tests nuevos: `tests/test_byok_sin_cuota.py` (16). RED visto (12 rojos por la razón correcta: 429, fila en el libro, cadena de la dueña llamada). Mutaciones: `if False` en la rama propia -> 10 rojos; quitar la guarda de clave vacía -> 2; usar `call_llm_calidad` en la rama propia -> 8; quitar el no-fallback de `llm.py` -> 1 (test existente). Ningún test existente modificado.
- [x] ADR-010 enmendado, nota en spec 003.
- [x] (RESUELTO en `fix/byok-groq`, ver sección siguiente) mensajes de cuota (R32 / `_RECHAZOS_DE_CUOTA`) y texto del panel. Hallazgo: la puerta de generación solo resuelve el proveedor `"anthropic"`; una clave de Groq se guarda pero NUNCA se usa para generar. Decir «Anthropic o Groq» sería falso. Hay que decidir: (a) mensajes y panel solo con Anthropic, o (b) soportar Groq en la generación primero.


# apply-progress: BYOK con Groq (9-dic)

Rama `fix/byok-groq` (desde `fix/byok-sin-cuota`, sin subir). Decisión de Verónica: la salida gratis cuando se acaba la cuota es su propia clave de Groq.

- [x] `byok.resolver_generacion(repo, None)`: sirve la clave propia de cualquier proveedor. Con las dos, gana la guardada más recientemente (`repositorio.proveedor_de_clave_reciente`, por `actualizado_en`; no hay marcador de "activa"). La decisión lleva `proveedor`. Con el valor por defecto (`"anthropic"`) todo igual que antes.
- [x] `llm.call_llm_invitada(..., proveedor="groq")`: una sola llamada a Groq con SU clave y `GROQ_MODEL` (`openai/gpt-oss-120b`); fallo -> `RuntimeError` con tipo y código HTTP (nunca el texto de la excepción) -> 503. Sin clave -> falla cerrado, nunca usa `GROQ_API_KEY` de la dueña.
- [x] `server.py` (CV y carta): resuelve con `None`, pasa `proveedor` a la cadena; misma rama `generar_con_clave_propia`.
- [x] Mensajes verdaderos: `_RECHAZOS_DE_CUOTA` (cuota y tope) y `errores.py` + spec R32. Sin URL de Groq (no verificada).
- [x] Guardrails del CV corren igual con Groq (test con LLM falso, cifra inventada detectada).
- [x] Tests nuevos: `tests/test_byok_groq.py` (14), `tests/test_byok_groq_rutas.py` (11, BD real). RED: 20 de 25 rojos con el código antiguo (el de guardrails nace verde: protege una garantía existente; su mutación lo pone rojo). Mutaciones, todas rojas: orden ASC de precedencia, ignorar la clave propia en la cabecera, aceptar Groq sin clave, mensaje con `str(e)`, rama propia no aplicada a Groq, `proveedor` fijo en el server, `proveedor` fijo en byok, guardrails saltados con Groq, quitar la frase de cuota en server y en errores.
- Tests EXISTENTES modificados (solo el texto esperado de los mensajes, que cambia a propósito): `tests/test_mcp_errores.py` (2 tests; `endswith` -> `startswith` con el prefijo completo), `tests/test_mcp_herramientas.py` (1).
- **Recomendación antes de decírselo a las usuarias:** un CV hecho con Groq puede leerse distinto que uno de Claude. Pasar las evals del laboratorio (`buscartrabajo-privado/lab-a2a`) con el modelo de Groq y comparar. No se hizo ninguna llamada real a un modelo.
- [x] `api.py` `GET /clave-api` sin `proveedor` ahora responde por CUALQUIERA de las dos claves (antes solo Anthropic: quien guardaba solo Groq veía «No has configurado tu clave»). Con `proveedor` explícito, igual. 2 tests nuevos en `test_byok_groq_rutas.py` (RED visto; mutación -> rojo).
- [x] Panel (`panel-empleo`, rama `fix/clave-ia-groq`, sin subir): hallazgo: el panel mandaba SIEMPRE `proveedor: 'anthropic'`, así que una clave `gsk_` la rechazaba el servidor. Ahora `gsk_` -> `groq`. Texto del bloque: «Anthropic o Groq», capa gratuita de Groq, no cuenta en la cuota. Aviso de cuota agotada con la frase de la regla 4 (versión «Cuenta → Tu clave de IA»). Textos en `messages.xlf` y `messages.en.xlf`. Vitest: 914 passed (+210 de tokens).

