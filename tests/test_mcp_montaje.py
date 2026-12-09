"""Metadatos propios (3.7: R1, R2) y montaje detras del flag (3.8: R14, R17, R7). Google simulado, sin red."""
import logging
import time
import uuid
from datetime import datetime, timezone

import pytest
import rsa
from fastapi import FastAPI
from mcp.server.auth.provider import ProviderTokenVerifier  # noqa: F401
from mcp.server.auth.routes import build_metadata
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from pydantic import AnyHttpUrl
from sqlalchemy import text
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware  # noqa: F401
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from mcp.server.auth.middleware.bearer_auth import RequireAuthMiddleware
from mcp_remoto import almacen, montaje
from mcp_remoto.config import ConfiguracionMCP
from mcp_remoto.oauth_puro import hash_token
from mcp_remoto.proveedor import ProveedorCV
from test_mcp_consentimiento import EMISOR, GOOGLE_CLIENT, _id_token
from test_migracion_0001 import _usuario, motor  # noqa: F401

pytestmark = pytest.mark.bd

BASE = "https://cv.example"
RECURSO = f"{BASE}/mcp"
ENTORNO = {"MCP_REMOTO_ACTIVO": "1", "MCP_URL_PUBLICA": BASE, "DATABASE_URL": "postgresql://x",
           "GOOGLE_OAUTH_CLIENT_SECRET": "secreto-de-pruebas"}


async def _sin_clientes(client_id):
    return None


def _montar(app, motor, entorno=ENTORNO):
    return montaje.montar(app, entorno=entorno, motor=lambda: motor, buscar_cliente=_sin_clientes,
                          autorizar=lambda i: True, resolver_usuario=lambda i: None, verificar=lambda t: None,
                          google_client_id=GOOGLE_CLIENT)


@pytest.fixture
def api(motor):
    app = FastAPI()

    @app.get("/propia")
    def propia():
        return {"ok": True}

    assert _montar(app, motor) is True
    return TestClient(app, base_url=BASE, follow_redirects=False)


# ---------------------------------------------------------------- 3.7 metadatos (R1, R2)

def test_the_protected_resource_metadata_names_the_mcp_and_our_own_authorization_server(api):
    r = api.get("/.well-known/oauth-protected-resource/mcp")
    assert r.status_code == 200
    assert r.json()["resource"].rstrip("/") == RECURSO
    assert [u.rstrip("/") for u in r.json()["authorization_servers"]] == [BASE]


def test_the_authorization_server_metadata_advertises_cimd_s256_and_revocation(api):
    r = api.get("/.well-known/oauth-authorization-server")
    meta = r.json()
    assert r.status_code == 200 and meta["client_id_metadata_document_supported"] is True
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["authorization_endpoint"] == f"{BASE}/authorize" and meta["token_endpoint"] == f"{BASE}/token"
    assert meta["revocation_endpoint"] == f"{BASE}/revoke"


def test_with_dynamic_registration_off_there_is_no_registration_endpoint(api):
    assert "registration_endpoint" not in api.get("/.well-known/oauth-authorization-server").json()


def test_the_sdk_still_does_not_advertise_cimd_so_our_own_metadata_route_is_still_needed():
    # Si esto falla, el SDK YA anuncia CIMD: se puede borrar el parche de montaje.rutas_metadatos.
    sdk = build_metadata(AnyHttpUrl(BASE), None, ClientRegistrationOptions(), RevocationOptions(enabled=True))
    assert sdk.client_id_metadata_document_supported is None


def test_our_metadata_is_the_sdk_metadata_plus_only_the_cimd_flag(api):
    sdk = build_metadata(AnyHttpUrl(BASE), None, ClientRegistrationOptions(), RevocationOptions(enabled=True))
    esperado = sdk.model_dump(mode="json", exclude_none=True) | {"client_id_metadata_document_supported": True}
    assert api.get("/.well-known/oauth-authorization-server").json() == esperado


# ---------------------------------------------------------------- 3.8 montaje y flag (R14, R17)

@pytest.mark.parametrize("entorno", [{}, {"MCP_REMOTO_ACTIVO": "0"}, {**ENTORNO, "MCP_REMOTO_ACTIVO": "0"},
                                      {**ENTORNO, "MCP_REMOTO_ACTIVO": ""}])
def test_with_the_flag_off_nothing_is_mounted(motor, entorno):
    app = FastAPI()
    antes = list(app.routes)
    assert _montar(app, motor, entorno) is False
    assert list(app.routes) == antes
    http = TestClient(app, base_url=BASE)
    for ruta in ("/authorize", "/token", "/register", "/revoke", "/.well-known/oauth-authorization-server",
                 "/.well-known/oauth-protected-resource/mcp", "/oauth/consentimiento", "/oauth/google/callback"):
        assert http.get(ruta).status_code == 404 and http.post(ruta).status_code == 404, ruta


def test_with_the_flag_on_but_a_missing_setting_nothing_is_mounted_and_only_the_name_is_logged(motor, caplog):
    app = FastAPI()
    entorno = {k: v for k, v in ENTORNO.items() if k != "GOOGLE_OAUTH_CLIENT_SECRET"}
    with caplog.at_level(logging.WARNING):
        assert _montar(app, motor, entorno) is False
    assert "GOOGLE_OAUTH_CLIENT_SECRET" in caplog.text and "secreto-de-pruebas" not in caplog.text
    assert TestClient(app, base_url=BASE).get("/authorize").status_code == 404


def test_the_flag_is_read_when_called_not_when_imported(motor, monkeypatch):
    app = FastAPI()
    monkeypatch.setenv("MCP_REMOTO_ACTIVO", "0")
    assert montaje.montar(app, motor=lambda: motor, buscar_cliente=_sin_clientes, autorizar=lambda i: True,
                          resolver_usuario=lambda i: None, verificar=lambda t: None,
                          google_client_id=GOOGLE_CLIENT) is False


def test_register_does_not_exist_with_the_flag_on(api):
    assert api.post("/register", json={"redirect_uris": ["https://x.example/cb"]}).status_code == 404
    assert api.options("/register").status_code == 404


def test_our_own_routes_keep_winning_over_the_mounted_ones(api):
    assert api.get("/propia").json() == {"ok": True}


def test_the_revocation_endpoint_is_mounted(api):
    assert api.post("/revoke", data={"token": "x", "client_id": "nadie"}).status_code != 404


def test_the_mounted_token_endpoint_rejects_a_foreign_resource_with_invalid_target(api):
    r = api.post("/token", data={"grant_type": "authorization_code", "resource": "https://otro.example/mcp",
                                 "client_id": "x", "code": "y", "code_verifier": "z" * 43,
                                 "redirect_uri": "https://app.example/cb"})
    assert r.status_code == 400 and r.json()["error"] == "invalid_target"


def test_the_consent_and_google_callback_routes_are_mounted(api):
    assert api.get("/oauth/consentimiento").status_code == 400  # existe; sin solicitud es un error nuestro
    assert api.get("/oauth/google/callback").status_code == 400


# ---------------------------------------------------------------- 3.8 el token de Google nunca vale (R7)

@pytest.fixture
def protegida(motor):
    config = ConfiguracionMCP.desde_entorno(ENTORNO)
    proveedor = ProveedorCV(motor, config, _sin_clientes)

    async def sonda(scope, receive, send):
        await PlainTextResponse("dentro")(scope, receive, send)

    app = Starlette(routes=[Route("/mcp", endpoint=montaje.exigir_token(sonda, config))],
                    middleware=montaje.middleware_acceso(proveedor, config))
    with motor.begin() as c:
        uid = _usuario(c)
    yield TestClient(app, base_url=BASE), uid
    with motor.begin() as c:
        c.execute(text("DELETE FROM usuarios WHERE id=:u"), {"u": uid})


def test_a_google_id_token_is_never_accepted_as_an_mcp_access_token(protegida):
    http, _ = protegida
    google = _id_token(rsa.newkeys(1024), aud=RECURSO, iss=EMISOR)  # incluso con la audiencia del MCP
    for token in (google, _id_token(rsa.newkeys(1024))):
        r = http.get("/mcp", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 401
        assert f'resource_metadata="{BASE}/.well-known/oauth-protected-resource/mcp"' in r.headers["www-authenticate"]


def test_an_mcp_access_token_does_pass_and_no_token_does_not(protegida, motor):
    http, uid = protegida
    with motor.begin() as c:
        acceso, _ = almacen.crear_tokens(c, usuario_id=uid, client_id="cli", alcances=["cv"], recurso=RECURSO,
                                         familia_id=uuid.uuid4(), ahora=datetime.now(timezone.utc))
    assert http.get("/mcp", headers={"Authorization": f"Bearer {acceso.token}"}).text == "dentro"
    assert http.get("/mcp").status_code == 401


# ---------------------------------------------------------------- canje real con Google (R7: solo el id_token)

class _Resp:
    def __init__(self, estado, cuerpo):
        self.status_code, self._c = estado, cuerpo

    def json(self):
        return self._c


def test_the_google_exchange_sends_the_pkce_verifier_and_keeps_only_the_id_token():
    vistos = {}

    def post(url, data, timeout):
        vistos.update(url=url, data=data, timeout=timeout)
        return _Resp(200, {"id_token": "el-id-token", "access_token": "no-lo-queremos", "refresh_token": "ni-esto"})

    r = montaje.canjear_con_google(GOOGLE_CLIENT, "secreto-g", "cod", "ver", f"{BASE}/oauth/google/callback", post=post)
    assert r == "el-id-token"
    assert vistos["url"] == "https://oauth2.googleapis.com/token" and vistos["timeout"] <= 10
    assert vistos["data"] == {"grant_type": "authorization_code", "code": "cod", "code_verifier": "ver",
                              "client_id": GOOGLE_CLIENT, "client_secret": "secreto-g",
                              "redirect_uri": f"{BASE}/oauth/google/callback"}


@pytest.mark.parametrize("respuesta", [_Resp(400, {"error": "invalid_grant"}), _Resp(200, {}), _Resp(200, {"id_token": ""}),
                                       _Resp(200, {"access_token": "solo-esto"})])
def test_a_failed_google_exchange_raises_without_leaking_the_secret(respuesta):
    with pytest.raises(RuntimeError) as e:
        montaje.canjear_con_google(GOOGLE_CLIENT, "secreto-g", "cod", "ver", "https://r", post=lambda *a, **k: respuesta)
    assert "secreto-g" not in str(e.value)
