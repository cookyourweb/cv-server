"""Proveedor OAuth del MCP remoto: lo que el SDK NO hace por si solo (R4, R5, R6, R8, R9, R9b).

El SDK ya valida el PKCE S256 en /authorize y comprueba el `code_verifier` en /token, pero no mira el
`resource` del canje ni la reutilizacion del codigo: eso es de aqui. El acceso a la base es sincrono
y se ejecuta en un hilo (D14); el reloj se inyecta.
"""
import json
import re
import secrets
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from functools import partial
from urllib.parse import parse_qs

import anyio.to_thread
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
)
from mcp.server.transport_security import DEFAULT_MAX_REQUEST_BODY_SIZE, RequestBodyLimitMiddleware
from mcp.shared.auth import InvalidRedirectUriError, OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl
from starlette.responses import JSONResponse

from mcp_remoto import almacen
from mcp_remoto.config import ConfiguracionMCP
from mcp_remoto.oauth_puro import (
    ErrorOAuth,
    audiencia_valida,
    caducidad_codigo,
    _redirect_registrable,
    hash_token,
    redirect_uri_valida,
    resolver_recurso,
)

TTL_SOLICITUD_SEGUNDOS = 600
LIMITE_REGISTRO = 16 * 1024  # un registro de cliente son unos cientos de bytes
_CHALLENGE_S256 = re.compile(r"[A-Za-z0-9_-]{43}")  # base64url de un SHA-256, sin relleno


class ClienteCV(OAuthClientInformationFull):
    """Cliente cuyo `redirect_uri` se valida con NUESTRA regla (exacta, mas la excepcion loopback)."""

    def validate_redirect_uri(self, redirect_uri: AnyUrl | None) -> AnyUrl:
        registradas = [str(u) for u in self.redirect_uris or []]
        if redirect_uri is None:
            if len(registradas) == 1:
                return self.redirect_uris[0]
            raise InvalidRedirectUriError("redirect_uri must be specified unless the client has exactly one registered URI")
        if not redirect_uri_valida(str(redirect_uri), registradas):
            raise InvalidRedirectUriError("redirect_uri no registrada para este cliente")
        return redirect_uri


class _RevisaCuerpo:
    """ASGI: lee el cuerpo de un POST, lo revisa y, si hay error, responde 400 sin llegar al SDK; si no, se lo repite."""

    def __init__(self, app, revisar: Callable[[bytes], tuple[str, str] | None]):
        self.app, self.revisar = app, revisar

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        cuerpo, mas = b"", True
        while mas:
            mensaje = await receive()
            cuerpo, mas = cuerpo + mensaje.get("body", b""), mensaje.get("more_body", False)
        error = self.revisar(cuerpo)
        if error is not None:
            respuesta = JSONResponse({"error": error[0], "error_description": error[1]}, status_code=400,
                                     headers={"Cache-Control": "no-store", "Pragma": "no-cache"})
            return await respuesta(scope, receive, send)
        pendiente = [{"type": "http.request", "body": cuerpo, "more_body": False}]

        async def repetir():
            return pendiente.pop() if pendiente else await receive()

        await self.app(scope, repetir, send)


def _revisar_recurso(recurso: str, cuerpo: bytes) -> tuple[str, str] | None:
    """El SDK ignora el `resource` de /token; aqui un `resource` ajeno es `invalid_target` (R5)."""
    try:
        for valor in parse_qs(cuerpo.decode("utf-8", "replace"), keep_blank_values=True).get("resource", []):
            resolver_recurso(valor, recurso)
    except ErrorOAuth as e:
        return e.codigo, e.descripcion
    return None


def _revisar_solo_publico(cuerpo: bytes) -> tuple[str, str] | None:
    """DCR solo para clientes publicos (R14): hay que pedir `none` explicitamente y no mandar ningun secreto.

    Si el cliente no dice nada el SDK le asignaria `client_secret_post` y fabricaria un secreto: por eso `none`
    es obligatorio y no se acepta por omision.
    """
    try:
        datos = json.loads(cuerpo)
    except (ValueError, RecursionError):
        return "invalid_client_metadata", "el cuerpo debe ser un objeto JSON"
    if not isinstance(datos, dict):
        return "invalid_client_metadata", "el cuerpo debe ser un objeto JSON"
    if datos.get("token_endpoint_auth_method") != "none":
        return "invalid_client_metadata", "solo se registran clientes publicos: token_endpoint_auth_method debe ser 'none'"
    if any(str(k).startswith("client_secret") for k in datos):
        return "invalid_client_metadata", "un cliente publico no puede traer secreto"
    return None


def endurecer_rutas(rutas, recurso: str):
    """Pone el control de `resource` delante de /token en las rutas que crea el SDK."""
    for ruta in rutas:
        if getattr(ruta, "path", None) == "/token":
            ruta.app = RequestBodyLimitMiddleware(_RevisaCuerpo(ruta.app, partial(_revisar_recurso, recurso)),
                                                  DEFAULT_MAX_REQUEST_BODY_SIZE)
    return rutas


def endurecer_registro(rutas):
    """Pone el control de 'solo publicos' delante de /register (solo existe con el flag de DCR)."""
    for ruta in rutas:
        if getattr(ruta, "path", None) == "/register":
            ruta.app = RequestBodyLimitMiddleware(_RevisaCuerpo(ruta.app, _revisar_solo_publico), LIMITE_REGISTRO)
    return rutas


class ProveedorCV:
    def __init__(self, motor, config: ConfiguracionMCP,
                 buscar_cliente: Callable[[str], Awaitable[OAuthClientInformationFull | None]],
                 reloj: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.motor, self.config, self._buscar, self._reloj = motor, config, buscar_cliente, reloj

    async def _bd(self, funcion, *args):
        """Ejecuta `funcion(conexion, *args)` en un hilo y en UNA transaccion (se confirma si no hay excepcion)."""
        def trabajo():
            with self.motor.begin() as c:
                return funcion(c, *args)
        return await anyio.to_thread.run_sync(trabajo)

    async def get_client(self, client_id: str) -> ClienteCV | None:
        info = await self._buscar(client_id)
        return ClienteCV.model_validate(info.model_dump()) if info else None

    async def register_client(self, client_info) -> None:
        """DCR (solo con el flag): clientes publicos con redirect_uris https o loopback; nunca un secreto (R14)."""
        if client_info.client_secret or client_info.token_endpoint_auth_method != "none":
            raise RegistrationError("invalid_client_metadata", "solo se registran clientes publicos")
        uris = [str(u) for u in client_info.redirect_uris or []]
        if not uris or not all(_redirect_registrable(u) for u in uris):
            raise RegistrationError("invalid_redirect_uri", "redirect_uris debe ser https o loopback http")
        metadatos = client_info.model_dump(mode="json", exclude_none=True)
        await self._bd(almacen.guardar_cliente_dcr, metadatos)

    # --- authorize (R4, R5, R9b)
    async def authorize(self, client, params: AuthorizationParams) -> str:
        if not _CHALLENGE_S256.fullmatch(params.code_challenge or ""):
            raise AuthorizeError("invalid_request", "code_challenge S256 obligatorio")
        try:
            recurso = resolver_recurso(params.resource, self.config.recurso())
        except ErrorOAuth as e:
            raise AuthorizeError("invalid_target", e.descripcion)
        ahora = self._reloj()
        solicitud = secrets.token_urlsafe(32)
        await self._bd(partial(
            almacen.guardar_solicitud, solicitud_hash=hash_token(solicitud), client_id=client.client_id,
            redirect_uri=str(params.redirect_uri), redirect_explicito=params.redirect_uri_provided_explicitly,
            code_challenge=params.code_challenge, state_cliente=params.state, alcances=params.scopes or [],
            recurso=recurso, caduca_en=caducidad_codigo(ahora, TTL_SOLICITUD_SEGUNDOS)))
        return f"{self.config.url_publica.rstrip('/')}/oauth/consentimiento?solicitud={solicitud}"

    # --- canje del codigo (R8, R5)
    async def load_authorization_code(self, client, authorization_code: str) -> AuthorizationCode | None:
        codigo = await self._bd(almacen.cargar_codigo, hash_token(authorization_code), self._reloj())
        if codigo is None or codigo.client_id != client.client_id:
            return None
        return AuthorizationCode(
            code=authorization_code, scopes=codigo.alcances, expires_at=codigo.caduca_en.timestamp(),
            client_id=codigo.client_id, code_challenge=codigo.code_challenge, redirect_uri=AnyUrl(codigo.redirect_uri),
            redirect_uri_provided_explicitly=codigo.redirect_explicito, resource=codigo.recurso,
            subject=str(codigo.usuario_id))

    async def exchange_authorization_code(self, client, authorization_code: AuthorizationCode) -> OAuthToken:
        recurso = self._recurso_o_error(authorization_code.resource)
        ahora = self._reloj()

        def canjear(c):
            # Canjear y emitir van en la MISMA transaccion. Si el codigo ya estaba gastado, la revocacion de
            # la familia se confirma igual: el error se lanza FUERA de la transaccion, no dentro.
            previo = almacen.cargar_codigo(c, hash_token(authorization_code.code), ahora)
            if previo is None or previo.client_id != client.client_id:
                return None  # de otro cliente: ni se gasta
            codigo = almacen.canjear_codigo(c, hash_token(authorization_code.code), ahora)
            if codigo is None:
                return None
            return codigo, almacen.crear_tokens(c, usuario_id=codigo.usuario_id, client_id=codigo.client_id,
                                                alcances=codigo.alcances, recurso=recurso,
                                                familia_id=codigo.familia_id, ahora=ahora)

        resultado = await self._bd(canjear)
        if resultado is None:
            raise TokenError("invalid_grant", "authorization code is not valid")
        return _a_oauth_token(resultado[1], resultado[0].alcances)

    # --- refresh con rotacion (R9)
    async def load_refresh_token(self, client, refresh_token: str) -> RefreshToken | None:
        fila = await self._bd(almacen.leer_refresh, hash_token(refresh_token))
        if fila is None or fila.client_id != client.client_id:
            return None
        return RefreshToken(token=refresh_token, client_id=fila.client_id, scopes=fila.alcances,
                            expires_at=int(fila.caduca_en.timestamp()), resource=fila.recurso,
                            subject=str(fila.usuario_id))

    async def exchange_refresh_token(self, client, refresh_token: RefreshToken, scopes: list[str]) -> OAuthToken:
        recurso = self._recurso_o_error(refresh_token.resource)
        ahora = self._reloj()

        def rotar(c):
            previo = almacen.leer_refresh(c, hash_token(refresh_token.token))
            if previo is None or previo.client_id != client.client_id:
                return None  # de otro cliente: ni se gasta
            fila = almacen.rotar_refresh(c, hash_token(refresh_token.token), ahora)
            if fila is None:
                return None
            return almacen.crear_tokens(c, usuario_id=fila.usuario_id, client_id=fila.client_id, alcances=scopes,
                                        recurso=recurso, familia_id=fila.familia_id, ahora=ahora)

        tokens = await self._bd(rotar)
        if tokens is None:
            raise TokenError("invalid_grant", "refresh token is not valid")
        return _a_oauth_token(tokens, scopes)

    # --- validacion en cada peticion (R6, R3)
    async def load_access_token(self, token: str) -> AccessToken | None:
        fila = await self._bd(almacen.leer_acceso, hash_token(token), self._reloj())
        if fila is None or not audiencia_valida(fila.recurso, self.config.recurso()):
            return None
        return AccessToken(token=token, client_id=fila.client_id, scopes=fila.alcances,
                           expires_at=int(fila.caduca_en.timestamp()), resource=fila.recurso,
                           subject=str(fila.usuario_id))

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        await self._bd(almacen.revocar_por_token, hash_token(token.token), self._reloj())

    def _recurso_o_error(self, guardado: str | None) -> str:
        try:
            return resolver_recurso(guardado, self.config.recurso())
        except ErrorOAuth as e:
            raise TokenError("invalid_target", e.descripcion)


def _a_oauth_token(tokens, alcances: list[str]) -> OAuthToken:
    acceso, refresco = tokens
    return OAuthToken(access_token=acceso.token, refresh_token=refresco.token, scope=" ".join(alcances),
                      expires_in=int(almacen.TTL_ACCESO.total_seconds()))
