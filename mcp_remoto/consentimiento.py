"""Pantalla de consentimiento por cliente y vuelta de Google (R9b, R7, R11, R12).

Flujo: /authorize guarda una solicitud -> GET /oauth/consentimiento (pantalla con el nombre del cliente y el host
al que volvera la persona) -> POST (boton «Continuar con Google») -> Google -> GET /oauth/google/callback ->
`autenticacion.verificar_token` + invitada -> codigo nuestro para el cliente.

El estado vive en UNA cookie `__Host-` firmada (HMAC con una clave derivada del secreto de Google): solicitud,
`state` propio hacia Google y verificador PKCE. Nada de lo que llega por la URL del callback se acepta sin
compararlo con ella. La identidad sale SOLO del id_token verificado (nunca de la query).
"""
import base64
import hashlib
import hmac
import html
import json
import logging
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import UUID

import anyio.to_thread
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

from autenticacion import ErrorDeAutenticacion, Identidad
from mcp_remoto import almacen
from mcp_remoto.config import ConfiguracionMCP
from mcp_remoto.oauth_puro import hash_token

logger = logging.getLogger(__name__)

COOKIE = "__Host-mcp_login"
TTL_COOKIE_SEGUNDOS = 600
TTL_CODIGO = timedelta(minutes=5)
URL_GOOGLE = "https://accounts.google.com/o/oauth2/v2/auth"
MAX_FORMULARIO = 4096


@dataclass
class DepsConsentimiento:
    config: ConfiguracionMCP
    motor: object
    buscar_cliente: Callable[[str], Awaitable[object | None]]
    google_client_id: str
    canjear_google: Callable[[str, str, str], str]  # (code, verifier, redirect_uri) -> id_token
    verificar: Callable[[str], Identidad]  # id_token -> Identidad (ErrorDeAutenticacion si no vale)
    autorizar: Callable[[Identidad], bool]  # la misma regla de invitadas que usa api.py
    resolver_usuario: Callable[[Identidad], UUID | None]
    reloj: Callable[[], datetime] = lambda: datetime.now(timezone.utc)


def _b64(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).rstrip(b"=").decode()


def _firmar(secreto: str, datos: dict) -> str:
    cuerpo = _b64(json.dumps(datos, separators=(",", ":")).encode())
    return f"{cuerpo}.{_b64(hmac.new(_clave(secreto), cuerpo.encode(), hashlib.sha256).digest())}"


def _clave(secreto: str) -> bytes:
    return hashlib.sha256(b"cv-mcp-consentimiento|" + secreto.encode()).digest()


def _leer_cookie(secreto: str, valor: str | None) -> dict | None:
    cuerpo, _, firma = (valor or "").partition(".")
    esperada = _b64(hmac.new(_clave(secreto), cuerpo.encode(), hashlib.sha256).digest())
    if not cuerpo or not hmac.compare_digest(firma.encode(), esperada.encode()):
        return None
    try:
        datos = json.loads(base64.urlsafe_b64decode(cuerpo + "=" * (-len(cuerpo) % 4)))
    except ValueError:
        return None
    return datos if isinstance(datos, dict) else None


_CABECERAS = {"Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
              "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"}


def _pagina(cuerpo: str, estado: int = 200) -> HTMLResponse:
    documento = ("<!doctype html><html lang='es'><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
                 f"<title>Conectar con CV</title><body style='font-family:sans-serif;max-width:32rem;margin:3rem auto'>{cuerpo}</body></html>")
    return HTMLResponse(documento, status_code=estado, headers=_CABECERAS)


def _error(mensaje: str, estado: int = 400) -> HTMLResponse:
    return _pagina(f"<h1>No se pudo continuar</h1><p>{html.escape(mensaje)}</p>", estado)


def _poner_cookie(respuesta: Response, valor: str, max_age: int = TTL_COOKIE_SEGUNDOS) -> Response:
    respuesta.set_cookie(COOKIE, valor, max_age=max_age, path="/", secure=True, httponly=True, samesite="lax")
    return respuesta


def _volver_al_cliente(sol: almacen.Solicitud, **params: str | None) -> RedirectResponse:
    partes = urlsplit(sol.redirect_uri)
    if sol.state_cliente is not None:
        params["state"] = sol.state_cliente
    consulta = urlencode(parse_qsl(partes.query) + [(k, v) for k, v in params.items() if v is not None])
    r = RedirectResponse(urlunsplit(partes._replace(query=consulta)), status_code=302, headers={"Cache-Control": "no-store"})
    return _poner_cookie(r, "", max_age=0)


def rutas_consentimiento(d: DepsConsentimiento) -> list[Route]:
    secreto = d.config.google_secreto
    redirect_google = d.config.url_publica.rstrip("/") + "/oauth/google/callback"

    async def _bd(funcion, *args):
        def trabajo():
            with d.motor.begin() as c:
                return funcion(c, *args)
        return await anyio.to_thread.run_sync(trabajo)

    async def _solicitud(clave: str) -> almacen.Solicitud | None:
        if not clave:
            return None
        return await _bd(almacen.leer_solicitud, hash_token(clave), d.reloj())

    async def pantalla(request: Request) -> Response:
        clave = request.query_params.get("solicitud", "")
        sol = await _solicitud(clave)
        cliente = await d.buscar_cliente(sol.client_id) if sol else None
        if sol is None or cliente is None:
            return _error("La solicitud no existe o ha caducado. Vuelve a conectar desde tu aplicación.")
        nombre = html.escape(getattr(cliente, "client_name", None) or sol.client_id)
        host = html.escape(urlsplit(sol.redirect_uri).netloc)
        cuerpo = (f"<h1>¿Conectar «{nombre}» con tu cuenta?</h1>"
                  f"<p>La aplicación <b>{nombre}</b> pide permiso para generar CVs en tu nombre. "
                  f"Después de iniciar sesión volverás a <b>{host}</b>.</p>"
                  f"<p>Si no la has iniciado tú, cierra esta pestaña.</p>"
                  f"<form method='post' action='/oauth/consentimiento'>"
                  f"<input type='hidden' name='solicitud' value='{html.escape(clave)}'>"
                  f"<button type='submit'>Continuar con Google</button></form>")
        return _poner_cookie(_pagina(cuerpo), _firmar(secreto, {"s": clave}))

    async def continuar(request: Request) -> Response:
        cuerpo = (await request.body())[:MAX_FORMULARIO]
        clave = (parse_qs(cuerpo.decode("utf-8", "replace")).get("solicitud") or [""])[0]
        datos = _leer_cookie(secreto, request.cookies.get(COOKIE))
        if datos is None or not isinstance(datos.get("s"), str) or not hmac.compare_digest(
                datos["s"].encode(), clave.encode()):
            return _error("No pudimos comprobar que seas tú quien pulsó el botón. Vuelve a empezar.", 403)
        if await _solicitud(clave) is None:
            return _error("La solicitud no existe o ha caducado. Vuelve a conectar desde tu aplicación.")
        estado, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        reto = _b64(hashlib.sha256(verifier.encode()).digest())
        destino = URL_GOOGLE + "?" + urlencode({
            "client_id": d.google_client_id, "redirect_uri": redirect_google, "response_type": "code",
            "scope": "openid email profile", "state": estado, "code_challenge": reto,
            "code_challenge_method": "S256", "prompt": "select_account"})
        r = RedirectResponse(destino, status_code=302, headers={"Cache-Control": "no-store"})
        return _poner_cookie(r, _firmar(secreto, {"s": clave, "e": estado, "v": verifier}))

    async def vuelta_de_google(request: Request) -> Response:
        datos = _leer_cookie(secreto, request.cookies.get(COOKIE))
        recibido = request.query_params.get("state", "")
        if (datos is None or not isinstance(datos.get("e"), str) or not isinstance(datos.get("v"), str)
                or not recibido or not hmac.compare_digest(recibido.encode(), datos["e"].encode())):
            return _poner_cookie(_error("La respuesta de Google no corresponde a este inicio de sesión. Vuelve a empezar."),
                                 "", max_age=0)
        sol = await _solicitud(datos["s"])
        if sol is None:
            return _poner_cookie(_error("La solicitud ya se usó o ha caducado. Vuelve a conectar desde tu aplicación."),
                                 "", max_age=0)
        codigo_google = request.query_params.get("code", "")
        if request.query_params.get("error") or not codigo_google:
            return _volver_al_cliente(sol, error="access_denied", error_description="Inicio de sesión cancelado")
        try:
            id_token = await anyio.to_thread.run_sync(d.canjear_google, codigo_google, datos["v"], redirect_google)
            identidad = await anyio.to_thread.run_sync(d.verificar, id_token)
            usuario = await anyio.to_thread.run_sync(d.resolver_usuario, identidad) \
                if await anyio.to_thread.run_sync(d.autorizar, identidad) else None
        except ErrorDeAutenticacion:
            return _volver_al_cliente(sol, error="access_denied", error_description="Cuenta de Google no válida")
        except Exception as e:  # Google caido, claves no disponibles...: nunca se vuelca el mensaje
            logger.warning("login con Google no completado: %s", type(e).__name__)
            return _volver_al_cliente(sol, error="temporarily_unavailable", error_description="Google no responde")
        if usuario is None:
            return _volver_al_cliente(sol, error="access_denied", error_description="Cuenta no invitada")
        codigo = secrets.token_urlsafe(32)
        ahora = d.reloj()
        emitido = await _bd(almacen.emitir_codigo, hash_token(datos["s"]), usuario, hash_token(codigo), ahora + TTL_CODIGO)
        if not emitido:
            return _poner_cookie(_error("La solicitud ya se usó. Vuelve a conectar desde tu aplicación."), "", max_age=0)
        return _volver_al_cliente(sol, code=codigo)

    return [Route("/oauth/consentimiento", pantalla, methods=["GET"]),
            Route("/oauth/consentimiento", continuar, methods=["POST"]),
            Route("/oauth/google/callback", vuelta_de_google, methods=["GET"])]
