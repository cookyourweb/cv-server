"""mcp_remoto.proveedor contra la base local y las rutas OAuth REALES del SDK (sin simular el SDK).

R4 PKCE · R5 resource · R6/R3 validacion del token · R8 codigo de un solo uso · R9 refresh · R9b redirect.
"""
import asyncio
import base64
import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
from mcp.server.auth.middleware.auth_context import AuthContextMiddleware
from mcp.server.auth.middleware.bearer_auth import BearerAuthBackend, RequireAuthMiddleware
from mcp.server.auth.provider import AuthorizationParams, AuthorizeError, ProviderTokenVerifier, TokenError
from mcp.server.auth.routes import create_auth_routes
from mcp.server.auth.settings import RevocationOptions
from pydantic import AnyHttpUrl
from sqlalchemy import text
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.authentication import AuthenticationMiddleware
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from mcp_remoto import almacen
from mcp_remoto.config import ConfiguracionMCP
from mcp_remoto.oauth_puro import hash_token
from mcp_remoto.proveedor import ClienteCV, ProveedorCV, endurecer_rutas
from test_migracion_0001 import _usuario, motor  # noqa: F401

pytestmark = pytest.mark.bd

BASE = "https://cv.example"
RECURSO = f"{BASE}/mcp"
CONFIG = ConfiguracionMCP(activo=True, url_publica=BASE, database_url="x", google_secreto="x")
VERIFIER = "v" * 43
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
REDIRECT = "https://app.example/cb"


def _ahora():
    return datetime.now(timezone.utc)


@pytest.fixture
def mundo(motor):
    client_id = "cli-" + uuid.uuid4().hex
    cliente = ClienteCV(client_id=client_id, redirect_uris=[REDIRECT, "http://127.0.0.1:5000/cb"],
                        token_endpoint_auth_method="none", grant_types=["authorization_code", "refresh_token"],
                        scope="cv")

    async def buscar(cid):
        return cliente if cid == client_id else None

    relojes = {"ahora": None}
    proveedor = ProveedorCV(motor, CONFIG, buscar, reloj=lambda: relojes["ahora"] or _ahora())
    app = Starlette(routes=endurecer_rutas(create_auth_routes(proveedor, AnyHttpUrl(BASE),
                                                           revocation_options=RevocationOptions(enabled=True)), RECURSO))
    with motor.begin() as c:
        uid = _usuario(c)

    class Mundo:
        pass

    m = Mundo()
    m.motor, m.cliente, m.client_id, m.proveedor, m.uid, m.relojes = motor, cliente, client_id, proveedor, uid, relojes
    m.http = TestClient(app, base_url=BASE, follow_redirects=False)
    yield m
    with motor.begin() as c:
        c.execute(text("DELETE FROM mcp_codigos WHERE client_id=:c"), {"c": client_id})
        c.execute(text("DELETE FROM usuarios WHERE id=:u"), {"u": uid})


def _filas(m, tabla):
    with m.motor.connect() as c:
        return c.execute(text(f"SELECT * FROM {tabla} WHERE client_id=:c"), {"c": m.client_id}).all()


def _query(respuesta):
    return {k: v[0] for k, v in parse_qs(urlsplit(respuesta.headers["location"]).query).items()}


def _authorize(m, **extra):
    q = {"client_id": m.client_id, "response_type": "code", "redirect_uri": REDIRECT, "code_challenge": CHALLENGE,
         "code_challenge_method": "S256", "state": "st", "resource": RECURSO, "scope": "cv"}
    q.update(extra)
    return m.http.get("/authorize", params={k: v for k, v in q.items() if v is not None})


def _codigo(m, recurso=RECURSO, client_id=None, familia=None):
    """Un codigo ya emitido (como lo dejaria la pantalla de consentimiento)."""
    codigo, s = "code-" + uuid.uuid4().hex, uuid.uuid4().hex
    with m.motor.begin() as c:
        almacen.guardar_solicitud(c, solicitud_hash=s, client_id=client_id or m.client_id, redirect_uri=REDIRECT,
                                  redirect_explicito=True, code_challenge=CHALLENGE, state_cliente="st",
                                  alcances=["cv"], recurso=recurso, caduca_en=_ahora() + timedelta(minutes=10))
        almacen.emitir_codigo(c, s, m.uid, hash_token(codigo), _ahora() + timedelta(minutes=5))
    return codigo


def _token(m, **form):
    datos = {"grant_type": "authorization_code", "client_id": m.client_id, "redirect_uri": REDIRECT,
             "code_verifier": VERIFIER, "resource": RECURSO}
    datos.update(form)
    return m.http.post("/token", data={k: v for k, v in datos.items() if v is not None})


def _revocado(m, token):
    with m.motor.connect() as c:
        return c.execute(text("SELECT revocado_en FROM mcp_tokens WHERE hash=:h"),
                         {"h": hash_token(token)}).scalar_one() is not None


def _correr(corutina):
    return asyncio.run(corutina)


# ---------------------------------------------------------------- 3.2 authorize (R4, R9b, R5)

def test_authorize_ok_saves_the_request_and_sends_the_person_to_our_consent_page(mundo):
    r = _authorize(mundo)
    destino = urlsplit(r.headers["location"])
    assert r.status_code == 302 and f"{destino.scheme}://{destino.netloc}{destino.path}" == f"{BASE}/oauth/consentimiento"
    solicitud = parse_qs(destino.query)["solicitud"][0]
    assert len(solicitud) >= 43 and "code" not in parse_qs(destino.query)
    (fila,) = _filas(mundo, "mcp_codigos")
    assert fila.solicitud_hash == hash_token(solicitud) and solicitud not in fila
    assert (fila.estado, fila.code_challenge, fila.recurso, fila.state_cliente, fila.alcances) == (
        "pendiente", CHALLENGE, RECURSO, "st", ["cv"])
    assert timedelta(minutes=9) < fila.caduca_en - fila.creado_en <= timedelta(minutes=10, seconds=5)


@pytest.mark.parametrize("extra", [{"code_challenge": None}, {"code_challenge_method": "plain"},
                                   {"code_challenge_method": None, "code_challenge": "corto"}])
def test_authorize_without_s256_pkce_is_invalid_request_and_issues_nothing(mundo, extra):
    r = _authorize(mundo, **extra)
    assert r.status_code == 302 and _query(r)["error"] == "invalid_request" and _query(r)["state"] == "st"
    assert _filas(mundo, "mcp_codigos") == []


def test_authorize_with_an_unregistered_redirect_shows_an_error_and_does_not_redirect(mundo):
    for malo in ("https://evil.example/cb", REDIRECT + "/", "https://app.example/cb?x=1", REDIRECT.upper()):
        r = _authorize(mundo, redirect_uri=malo)
        assert r.status_code == 400 and "location" not in r.headers and r.json()["error"] == "invalid_request"
    assert _filas(mundo, "mcp_codigos") == []


def test_authorize_accepts_a_loopback_redirect_with_another_port_but_not_another_path(mundo):
    ok = _authorize(mundo, redirect_uri="http://127.0.0.1:61234/cb")
    assert ok.status_code == 302 and "/oauth/consentimiento" in ok.headers["location"]
    assert [f.redirect_uri for f in _filas(mundo, "mcp_codigos")] == ["http://127.0.0.1:61234/cb"]
    malo = _authorize(mundo, redirect_uri="http://127.0.0.1:61234/otra")
    assert malo.status_code == 400 and "location" not in malo.headers


def test_authorize_with_a_foreign_resource_is_invalid_target_and_issues_nothing(mundo):
    r = _authorize(mundo, resource="https://otro.example/mcp")
    assert r.status_code == 302 and _query(r)["error"] == "invalid_target"
    assert _filas(mundo, "mcp_codigos") == []


def test_authorize_without_resource_binds_the_request_to_our_only_resource(mundo):
    assert _authorize(mundo, resource=None).status_code == 302
    assert [f.recurso for f in _filas(mundo, "mcp_codigos")] == [RECURSO]


def test_provider_refuses_a_missing_or_malformed_challenge_even_if_the_sdk_let_it_pass(mundo):
    for challenge in ("", "x" * 42, "x" * 44, "+" * 43):
        params = AuthorizationParams(state=None, scopes=None, code_challenge=challenge, redirect_uri=REDIRECT,
                                     redirect_uri_provided_explicitly=True, resource=RECURSO)
        with pytest.raises(AuthorizeError) as e:
            _correr(mundo.proveedor.authorize(mundo.cliente, params))
        assert e.value.error == "invalid_request"
    assert _filas(mundo, "mcp_codigos") == []


# ---------------------------------------------------------------- 3.3 token (R4, R5, R8, R9)

def test_token_with_the_right_verifier_returns_tokens_and_the_database_keeps_only_hashes(mundo):
    r = _token(mundo, code=_codigo(mundo))
    cuerpo = r.json()
    assert r.status_code == 200 and cuerpo["token_type"] == "Bearer" and cuerpo["expires_in"] == 3600
    assert cuerpo["access_token"].startswith("cvmcp_at_") and cuerpo["refresh_token"].startswith("cvmcp_rt_")
    assert cuerpo["scope"] == "cv"
    hashes = {f.hash for f in _filas(mundo, "mcp_tokens")}
    assert hashes == {hash_token(cuerpo["access_token"]), hash_token(cuerpo["refresh_token"])}
    assert {f.usuario_id for f in _filas(mundo, "mcp_tokens")} == {mundo.uid}


def test_token_with_a_wrong_verifier_is_invalid_grant_and_issues_no_tokens(mundo):
    codigo = _codigo(mundo)
    r = _token(mundo, code=codigo, code_verifier="w" * 43)
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"
    assert _filas(mundo, "mcp_tokens") == []
    assert _token(mundo, code=codigo).status_code == 200  # el codigo no se gasto con el intento malo


def test_token_with_a_foreign_resource_is_invalid_target_and_does_not_spend_the_code(mundo):
    codigo = _codigo(mundo)
    for ajeno in ("https://otro.example/mcp", RECURSO + "/x"):
        r = _token(mundo, code=codigo, resource=ajeno)
        assert r.status_code == 400 and r.json()["error"] == "invalid_target"
    assert _filas(mundo, "mcp_tokens") == []
    assert _token(mundo, code=codigo, resource=None).status_code == 200


def test_a_code_bound_to_a_foreign_resource_cannot_mint_tokens(mundo):
    r = _token(mundo, code=_codigo(mundo, recurso="https://otro.example/mcp"), resource=None)
    assert r.status_code == 400 and r.json()["error"] == "invalid_target" and _filas(mundo, "mcp_tokens") == []


def test_reusing_a_code_is_invalid_grant_and_revokes_what_it_issued(mundo):
    codigo = _codigo(mundo)
    primero = _token(mundo, code=codigo).json()
    segundo = _token(mundo, code=codigo)
    assert segundo.status_code == 400 and segundo.json()["error"] == "invalid_grant"
    assert _revocado(mundo, primero["access_token"]) and _revocado(mundo, primero["refresh_token"])


def test_an_expired_code_is_invalid_grant(mundo):
    codigo = _codigo(mundo)
    mundo.relojes["ahora"] = _ahora() + timedelta(minutes=30)
    r = _token(mundo, code=codigo)
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant" and _filas(mundo, "mcp_tokens") == []


def test_a_code_of_another_client_looks_like_it_does_not_exist(mundo):
    r = _token(mundo, code=_codigo(mundo, client_id="otro-cliente"))
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant" and _filas(mundo, "mcp_tokens") == []
    with mundo.motor.begin() as c:
        c.execute(text("DELETE FROM mcp_codigos WHERE client_id='otro-cliente'"))


def test_refresh_rotates_and_reusing_the_old_refresh_revokes_the_family(mundo):
    primero = _token(mundo, code=_codigo(mundo)).json()
    r = mundo.http.post("/token", data={"grant_type": "refresh_token", "client_id": mundo.client_id,
                                        "refresh_token": primero["refresh_token"], "resource": RECURSO})
    nuevo = r.json()
    assert r.status_code == 200 and nuevo["refresh_token"] != primero["refresh_token"]
    assert not _revocado(mundo, nuevo["access_token"])
    assert [f.alcances for f in _filas(mundo, "mcp_tokens") if f.hash == hash_token(nuevo["access_token"])] == [["cv"]]
    reuso = mundo.http.post("/token", data={"grant_type": "refresh_token", "client_id": mundo.client_id,
                                            "refresh_token": primero["refresh_token"]})
    assert reuso.status_code == 400 and reuso.json()["error"] == "invalid_grant"
    assert _revocado(mundo, nuevo["access_token"]) and _revocado(mundo, nuevo["refresh_token"])


def test_refresh_with_a_foreign_resource_is_invalid_target_and_keeps_the_refresh_usable(mundo):
    primero = _token(mundo, code=_codigo(mundo)).json()
    datos = {"grant_type": "refresh_token", "client_id": mundo.client_id, "refresh_token": primero["refresh_token"]}
    r = mundo.http.post("/token", data={**datos, "resource": "https://otro.example/mcp"})
    assert r.status_code == 400 and r.json()["error"] == "invalid_target"
    assert mundo.http.post("/token", data=datos).status_code == 200


def test_a_refresh_bound_to_a_foreign_resource_cannot_mint_tokens(mundo):
    _, refresco = _acceso(mundo, recurso="https://otro.example/mcp")
    r = mundo.http.post("/token", data={"grant_type": "refresh_token", "client_id": mundo.client_id,
                                        "refresh_token": refresco})
    assert r.status_code == 400 and r.json()["error"] == "invalid_target"


def _ajeno(mundo):
    return mundo.cliente.model_copy(update={"client_id": "cliente-ajeno"})


def test_the_provider_does_not_hand_one_clients_code_or_refresh_to_another_client(mundo):
    codigo = _codigo(mundo)
    propio = _correr(mundo.proveedor.load_authorization_code(mundo.cliente, codigo))
    assert propio is not None and _correr(mundo.proveedor.load_authorization_code(_ajeno(mundo), codigo)) is None
    with pytest.raises(TokenError) as e:
        _correr(mundo.proveedor.exchange_authorization_code(_ajeno(mundo), propio))
    assert e.value.error == "invalid_grant" and _filas(mundo, "mcp_tokens") == []
    assert _token(mundo, code=codigo).status_code == 200  # el codigo seguia intacto para su cliente
    _, refresco = _acceso(mundo)
    rt = _correr(mundo.proveedor.load_refresh_token(mundo.cliente, refresco))
    assert _correr(mundo.proveedor.load_refresh_token(_ajeno(mundo), refresco)) is None
    with pytest.raises(TokenError):
        _correr(mundo.proveedor.exchange_refresh_token(_ajeno(mundo), rt, ["cv"]))
    assert _correr(mundo.proveedor.exchange_refresh_token(mundo.cliente, rt, ["cv"])) is not None


def test_two_exchanges_of_the_same_loaded_code_leave_one_winner_and_a_revoked_family(mundo):
    """La carrera: ambas peticiones cargaron el codigo antes de que ninguna lo gastara."""
    cargado = _correr(mundo.proveedor.load_authorization_code(mundo.cliente, _codigo(mundo)))
    ganador = _correr(mundo.proveedor.exchange_authorization_code(mundo.cliente, cargado))
    with pytest.raises(TokenError) as e:
        _correr(mundo.proveedor.exchange_authorization_code(mundo.cliente, cargado))
    assert e.value.error == "invalid_grant"
    assert _revocado(mundo, ganador.access_token) and _revocado(mundo, ganador.refresh_token)


def test_revoking_a_refresh_token_kills_the_whole_family(mundo):
    t = _token(mundo, code=_codigo(mundo)).json()
    r = mundo.http.post("/revoke", data={"client_id": mundo.client_id, "token": t["refresh_token"],
                                       "client_secret": ""})  # el SDK 2.3.0 exige la clave aunque vaya vacia)
    assert r.status_code == 200
    assert _revocado(mundo, t["access_token"]) and _revocado(mundo, t["refresh_token"])


# ---------------------------------------------------------------- 3.4 load_access_token (R6, R3)

def _acceso(m, recurso=RECURSO, familia=None):
    with m.motor.begin() as c:
        a, r = almacen.crear_tokens(c, usuario_id=m.uid, client_id=m.client_id, alcances=["cv"], recurso=recurso,
                                    familia_id=familia or uuid.uuid4(), ahora=_ahora())
    return a.token, r.token


def test_load_access_token_returns_the_identity_of_a_valid_token(mundo):
    acceso, _ = _acceso(mundo)
    t = _correr(mundo.proveedor.load_access_token(acceso))
    assert (t.token, t.client_id, t.scopes, t.resource, t.subject) == (acceso, mundo.client_id, ["cv"], RECURSO,
                                                                       str(mundo.uid))
    assert abs(t.expires_at - (_ahora() + timedelta(hours=1)).timestamp()) < 60


def test_load_access_token_refuses_a_foreign_audience(mundo):
    acceso, _ = _acceso(mundo, recurso="https://otro.example/mcp")
    assert _correr(mundo.proveedor.load_access_token(acceso)) is None


def test_load_access_token_refuses_expired_revoked_unknown_and_refresh_tokens(mundo):
    acceso, refresco = _acceso(mundo)
    assert _correr(mundo.proveedor.load_access_token(refresco)) is None
    assert _correr(mundo.proveedor.load_access_token("cvmcp_at_desconocido")) is None
    mundo.relojes["ahora"] = _ahora() + timedelta(hours=1, seconds=1)
    assert _correr(mundo.proveedor.load_access_token(acceso)) is None
    mundo.relojes["ahora"] = None
    acceso2, _ = _acceso(mundo)
    with mundo.motor.begin() as c:
        c.execute(text("UPDATE mcp_tokens SET revocado_en=now() WHERE hash=:h"), {"h": hash_token(acceso2)})
    assert _correr(mundo.proveedor.load_access_token(acceso2)) is None


def _app_protegida(m):
    async def endpoint(scope, receive, send):
        await PlainTextResponse("dentro")(scope, receive, send)

    protegida = RequireAuthMiddleware(endpoint, [], AnyHttpUrl(f"{BASE}/.well-known/prm"))
    return TestClient(Starlette(
        routes=[Route("/mcp", endpoint=protegida)],
        middleware=[Middleware(AuthenticationMiddleware, backend=BearerAuthBackend(
            ProviderTokenVerifier(m.proveedor), resource_server_url=AnyHttpUrl(RECURSO))), Middleware(AuthContextMiddleware)]),
        base_url=BASE)


def test_the_protected_endpoint_answers_401_with_the_discovery_header_for_bad_tokens(mundo):
    http = _app_protegida(mundo)
    bueno, _ = _acceso(mundo)
    assert http.get("/mcp", headers={"Authorization": f"Bearer {bueno}"}).status_code == 200
    ajeno, _ = _acceso(mundo, recurso="https://otro.example/mcp")
    revocado, _ = _acceso(mundo)
    with mundo.motor.begin() as c:
        c.execute(text("UPDATE mcp_tokens SET revocado_en=now() WHERE hash=:h"), {"h": hash_token(revocado)})
    for malo in (ajeno, revocado, "cvmcp_at_nada", None):
        cab = {"Authorization": f"Bearer {malo}"} if malo else {}
        r = http.get("/mcp", headers=cab)
        assert r.status_code == 401 and f'resource_metadata="{BASE}/.well-known/prm"' in r.headers["www-authenticate"]


def test_an_access_token_is_not_accepted_as_a_refresh_token(mundo):
    acceso, _ = _acceso(mundo)
    assert _correr(mundo.proveedor.load_refresh_token(mundo.cliente, acceso)) is None
