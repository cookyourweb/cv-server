"""Montaje del MCP remoto detras del flag `MCP_REMOTO_ACTIVO` (R14, R17, R7, R1, R2).

Con el flag apagado, o con el flag activo pero sin configuracion completa, NO se monta nada (falla cerrado).
El SDK `mcp` se importa solo si se va a montar: apagado no gasta RAM. La sub-app va montada en `/` AL FINAL,
asi las rutas propias de `api.py` siempre ganan.
"""
import contextlib
import logging
import os
from collections.abc import Awaitable, Callable
from functools import partial

from mcp_remoto.config import ConfiguracionMCP, decidir_montaje
from mcp_remoto.consentimiento import DepsConsentimiento, rutas_consentimiento

logger = logging.getLogger(__name__)

URL_TOKEN_GOOGLE = "https://oauth2.googleapis.com/token"
ALCANCE = "cv"


def canjear_con_google(client_id: str, secreto: str, code: str, verifier: str, redirect_uri: str,
                       post: Callable | None = None) -> str:
    """Canjea el `code` de Google (con el verificador PKCE) y devuelve SOLO el id_token (R7).

    El access/refresh token de Google se descartan: solo se usa el login. Los errores nunca llevan el secreto.
    """
    if post is None:
        import requests
        post = requests.post
    r = post(URL_TOKEN_GOOGLE, data={
        "grant_type": "authorization_code", "code": code, "code_verifier": verifier, "client_id": client_id,
        "client_secret": secreto, "redirect_uri": redirect_uri}, timeout=5)
    id_token = r.json().get("id_token") if r.status_code == 200 else None
    if not id_token:
        raise RuntimeError(f"Google rechazo el canje (HTTP {r.status_code})")
    return id_token


def rutas_metadatos(config: ConfiguracionMCP) -> list:
    """PRM (RFC 9728) y metadatos del AS (RFC 8414) con `client_id_metadata_document_supported` (R1, R2).

    El SDK 2.3.0 no anuncia CIMD en `build_metadata`: se sustituye SU ruta por una propia (hay un test que
    avisa si el SDK cambia). `registration_endpoint` solo sale si el registro dinamico esta activo (R10).
    """
    from mcp.server.auth.handlers.metadata import MetadataHandler
    from mcp.server.auth.routes import build_metadata, cors_middleware, create_protected_resource_routes
    from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
    from pydantic import AnyHttpUrl
    from starlette.routing import Route

    emisor = AnyHttpUrl(config.url_publica)
    metadatos = build_metadata(emisor, None, ClientRegistrationOptions(enabled=config.dcr_activo),
                               RevocationOptions(enabled=True))
    metadatos.client_id_metadata_document_supported = True
    prm = create_protected_resource_routes(
        resource_url=AnyHttpUrl(config.recurso()), authorization_servers=[emisor], scopes_supported=[ALCANCE],
        resource_name="CV Generator")
    return prm + [Route("/.well-known/oauth-authorization-server",
                        endpoint=cors_middleware(MetadataHandler(metadatos).handle, ["GET", "OPTIONS"]),
                        methods=["GET", "OPTIONS"])]


def middleware_acceso(proveedor, config: ConfiguracionMCP) -> list:
    """Autenticacion de `/mcp`: SOLO tokens opacos nuestros con la audiencia del MCP. Un id_token de Google
    nunca vale aqui (R7): se busca su hash en NUESTRA tabla y no esta."""
    from mcp.server.auth.middleware.auth_context import AuthContextMiddleware
    from mcp.server.auth.middleware.bearer_auth import BearerAuthBackend
    from mcp.server.auth.provider import ProviderTokenVerifier
    from pydantic import AnyHttpUrl
    from starlette.middleware import Middleware
    from starlette.middleware.authentication import AuthenticationMiddleware

    backend = BearerAuthBackend(ProviderTokenVerifier(proveedor), resource_server_url=AnyHttpUrl(config.recurso()))
    return [Middleware(AuthenticationMiddleware, backend=backend), Middleware(AuthContextMiddleware)]


def exigir_token(app, config: ConfiguracionMCP):
    """Envuelve un endpoint ASGI: sin token valido, 401 con `WWW-Authenticate: ... resource_metadata=` (R3)."""
    from mcp.server.auth.middleware.bearer_auth import RequireAuthMiddleware
    from mcp.server.auth.routes import build_resource_metadata_url
    from pydantic import AnyHttpUrl

    return RequireAuthMiddleware(app, [], build_resource_metadata_url(AnyHttpUrl(config.recurso())))


def ciclo_de_vida(session_manager, trabajos):
    """Lo que `api.py` tiene que ejecutar al arrancar y al parar (Starlette NO corre el lifespan de una app
    montada): barrido y latido de trabajos, el gestor de sesiones del SDK y, al apagar, interrumpir y devolver.

    Un fallo del barrido (base caida) no tumba la API entera: se loguea el tipo y se sigue (R27, R29b)."""
    @contextlib.asynccontextmanager
    async def ciclo():
        import anyio
        try:
            await anyio.to_thread.run_sync(lambda: trabajos.arrancar())
        except Exception as error:
            logger.warning("el barrido de trabajos al arrancar fallo: %s", type(error).__name__)
        try:
            async with session_manager.run():
                yield
        finally:
            try:
                await anyio.to_thread.run_sync(lambda: trabajos.parar())
            except Exception as error:
                logger.warning("la parada de trabajos fallo: %s", type(error).__name__)
    return ciclo


def registrar_ciclo(app, ciclo) -> None:
    """Encadena `ciclo` delante del lifespan que ya tuviera `app` (FastAPI o Starlette)."""
    previo = app.router.lifespan_context

    @contextlib.asynccontextmanager
    async def combinado(a):
        async with ciclo():
            async with previo(a) as estado:
                yield estado
    app.router.lifespan_context = combinado


def construir_app(config: ConfiguracionMCP, *, motor, buscar_cliente: Callable[[str], Awaitable[object | None]],
                  autorizar, resolver_usuario, verificar, google_client_id: str, canjear_google: Callable | None = None,
                  servicios=None):
    from mcp.server.auth.routes import create_auth_routes
    from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
    from pydantic import AnyHttpUrl
    from starlette.applications import Starlette

    from mcp_remoto.proveedor import ProveedorCV, endurecer_registro, endurecer_rutas

    proveedor = ProveedorCV(motor, config, buscar_cliente)
    # El SDK trae su propia ruta de metadatos del AS (sin CIMD): se quita para poner la nuestra.
    registro = ClientRegistrationOptions(enabled=config.dcr_activo, valid_scopes=[ALCANCE], default_scopes=[ALCANCE])
    rutas_sdk = [r for r in create_auth_routes(proveedor, AnyHttpUrl(config.url_publica),
                                               client_registration_options=registro,
                                               revocation_options=RevocationOptions(enabled=True))
                 if r.path != "/.well-known/oauth-authorization-server"]
    canjear = canjear_google or partial(canjear_con_google, google_client_id, config.google_secreto)
    consentimiento = DepsConsentimiento(
        config=config, motor=motor, buscar_cliente=buscar_cliente, google_client_id=google_client_id,
        canjear_google=canjear, verificar=verificar, autorizar=autorizar, resolver_usuario=resolver_usuario)
    rutas = (rutas_metadatos(config) + endurecer_rutas(endurecer_registro(rutas_sdk), config.recurso())
             + rutas_consentimiento(consentimiento))
    if servicios is None:
        return Starlette(routes=rutas)
    from starlette.routing import Route

    from mcp_remoto.transporte import Adaptador, endpoint_mcp
    # `sse_starlette` vuelca a DEBUG cada trozo enviado (con el link y el id del trabajo): nunca por debajo de INFO.
    logging.getLogger("sse_starlette").setLevel(logging.INFO)
    asgi, gestor = endpoint_mcp(Adaptador(servicios, espera=config.espera_segundos), config)
    sub = Starlette(routes=rutas + [Route("/mcp", endpoint=exigir_token(asgi, config))],
                    middleware=middleware_acceso(proveedor, config))
    sub.state.ciclo = ciclo_de_vida(gestor, servicios.trabajos)
    return sub


def montar(app, *, entorno=None, motor: Callable[[], object], buscar_cliente, autorizar, resolver_usuario, verificar,
           google_client_id: str, canjear_google: Callable | None = None, servicios=None) -> bool:
    """Monta el servidor de autorizacion en `app` si el flag lo pide y la configuracion esta completa.

    Con `servicios` (una fabrica que se llama SOLO si se monta) tambien monta `/mcp` y registra su ciclo de
    vida en `app`. Sin `MCP_HUELLA_SECRETO` no se monta nada: `generar_cv` no podria ni calcular la huella."""
    config = ConfiguracionMCP.desde_entorno(os.environ if entorno is None else entorno)
    decision = decidir_montaje(config)
    if decision.faltantes:
        logger.warning(decision.mensaje)
    elif decision.montar:
        logger.info(decision.mensaje)
    if not decision.montar:
        return False
    if servicios is not None and not (os.environ if entorno is None else entorno).get("MCP_HUELLA_SECRETO", "").strip():
        logger.warning("MCP remoto NO montado (falta o no es valido: MCP_HUELLA_SECRETO)")
        return False
    sub = construir_app(config, motor=motor(), buscar_cliente=buscar_cliente, autorizar=autorizar,
                        resolver_usuario=resolver_usuario, verificar=verificar, google_client_id=google_client_id,
                        canjear_google=canjear_google, servicios=None if servicios is None else servicios())
    app.mount("/", sub)
    if servicios is not None:
        registrar_ciclo(app, sub.state.ciclo)
    return True
