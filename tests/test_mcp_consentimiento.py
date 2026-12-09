"""Consentimiento por cliente (3.5: R9b, R7) y vuelta de Google (3.6: R11, R12). Google es simulado, sin red.

La BD es la local de pruebas. El id_token de los tests esta FIRMADO de verdad y pasa por `verificar_token`.
"""
import base64
import time
import uuid
from datetime import datetime, timedelta, timezone
from functools import partial
from urllib.parse import parse_qs, urlsplit

import pytest
import rsa
from google.auth import crypt, jwt
from mcp.shared.auth import OAuthClientInformationFull
from sqlalchemy import text
from starlette.applications import Starlette
from starlette.testclient import TestClient

from autenticacion import ClavesPublicas, ConfiguracionOIDC, verificar_token
from mcp_remoto import almacen
from mcp_remoto.config import ConfiguracionMCP
from mcp_remoto.consentimiento import DepsConsentimiento, rutas_consentimiento
from mcp_remoto.oauth_puro import hash_token
from test_migracion_0001 import _usuario, motor  # noqa: F401

pytestmark = pytest.mark.bd

BASE = "https://cv.example"
CONFIG = ConfiguracionMCP(activo=True, url_publica=BASE, database_url="x", google_secreto="secreto-de-pruebas")
REDIRECT = "https://app.example/cb"
GOOGLE_CLIENT = "cliente-google-123"
EMISOR = "https://accounts.google.com"
OIDC = ConfiguracionOIDC(GOOGLE_CLIENT, (EMISOR,), "https://jwks", frozenset())
COOKIE = "__Host-mcp_login"
CALLBACK_GOOGLE = f"{BASE}/oauth/google/callback"


def _ahora():
    return datetime.now(timezone.utc)


def _b64(n: int) -> str:
    return base64.urlsafe_b64encode(n.to_bytes((n.bit_length() + 7) // 8, "big")).rstrip(b"=").decode()


@pytest.fixture(scope="module")
def par():
    return rsa.newkeys(1024)


def _id_token(par, **cambios):
    ahora = int(time.time())
    carga = {"iss": EMISOR, "aud": GOOGLE_CLIENT, "sub": "sub-" + uuid.uuid4().hex[:8], "email": "ana@ejemplo.es",
             "email_verified": True, "name": "Ana", "iat": ahora, "exp": ahora + 600}
    carga.update(cambios)
    firmante = crypt.RSASigner.from_string(par[1].save_pkcs1().decode(), "k1")
    return jwt.encode(firmante, {k: v for k, v in carga.items() if v is not None}, header={"kid": "k1"}).decode()


class Cliente(OAuthClientInformationFull):
    pass


@pytest.fixture
def mundo(motor, par):
    client_id = "cli-" + uuid.uuid4().hex
    info = Cliente(client_id=client_id, redirect_uris=[REDIRECT], token_endpoint_auth_method="none",
                   client_name="Claude <b>Falso</b>")

    async def buscar(cid):
        return info if cid == client_id else None

    claves = ClavesPublicas("https://jwks", lambda url: {"keys": [
        {"kty": "RSA", "kid": "k1", "n": _b64(par[0].n), "e": _b64(par[0].e)}]})

    class M:
        pass

    m = M()
    m.motor, m.client_id, m.par = motor, client_id, par
    m.llamadas_google = []
    m.id_token = lambda: _id_token(par)
    m.invitada = True
    m.resuelve = True
    with motor.begin() as c:
        m.uid = _usuario(c)

    def canjear(code, verifier, redirect_uri):
        m.llamadas_google.append((code, verifier, redirect_uri))
        if isinstance(m.id_token, Exception):
            raise m.id_token
        return m.id_token() if callable(m.id_token) else m.id_token

    def resolver(identidad):
        if isinstance(m.resuelve, Exception):
            raise m.resuelve
        return m.uid if m.resuelve else None

    deps = DepsConsentimiento(
        config=CONFIG, motor=motor, buscar_cliente=buscar, google_client_id=GOOGLE_CLIENT, canjear_google=canjear,
        verificar=partial(verificar_token, config=OIDC, claves=claves),
        autorizar=lambda identidad: m.invitada, resolver_usuario=resolver)
    m.http = TestClient(Starlette(routes=rutas_consentimiento(deps)), base_url=BASE, follow_redirects=False)
    yield m
    with motor.begin() as c:
        c.execute(text("DELETE FROM mcp_codigos WHERE client_id=:c"), {"c": client_id})
        c.execute(text("DELETE FROM usuarios WHERE id=:u"), {"u": m.uid})


def _solicitud(m, caduca=None):
    """Una solicitud pendiente, como la deja /authorize."""
    s = "sol-" + uuid.uuid4().hex
    with m.motor.begin() as c:
        almacen.guardar_solicitud(c, solicitud_hash=hash_token(s), client_id=m.client_id, redirect_uri=REDIRECT,
                                  redirect_explicito=True, code_challenge="c" * 43, state_cliente="estado-cliente",
                                  alcances=["cv"], recurso=f"{BASE}/mcp", caduca_en=caduca or _ahora() + timedelta(minutes=10))
    return s


def _fila(m, solicitud):
    with m.motor.connect() as c:
        return c.execute(text("SELECT estado, codigo_hash, usuario_id FROM mcp_codigos WHERE solicitud_hash=:h"),
                         {"h": hash_token(solicitud)}).one()


def _consentir(m, solicitud):
    """GET de la pantalla y POST del boton. Devuelve la respuesta del POST (redireccion a Google)."""
    m.http.get("/oauth/consentimiento", params={"solicitud": solicitud})
    return m.http.post("/oauth/consentimiento", data={"solicitud": solicitud})


def _estado_google(r):
    return parse_qs(urlsplit(r.headers["location"]).query)["state"][0]


def _volver(m, solicitud, **query):
    """Simula la vuelta de Google tras el consentimiento: devuelve (respuesta del callback, respuesta a Google)."""
    a_google = _consentir(m, solicitud)
    q = {"code": "code-de-google", "state": _estado_google(a_google)}
    q.update(query)
    return m.http.get("/oauth/google/callback", params={k: v for k, v in q.items() if v is not None}), a_google


# ---------------------------------------------------------------- 3.5 consentimiento (R9b, R7)

def test_the_consent_page_names_the_client_and_the_return_host_and_escapes_html(mundo):
    r = mundo.http.get("/oauth/consentimiento", params={"solicitud": _solicitud(mundo)})
    assert r.status_code == 200
    assert "Claude &lt;b&gt;Falso&lt;/b&gt;" in r.text and "<b>Falso" not in r.text
    assert "app.example" in r.text and "Continuar con Google" in r.text


def test_the_consent_page_cannot_be_framed_and_is_not_cached(mundo):
    r = mundo.http.get("/oauth/consentimiento", params={"solicitud": _solicitud(mundo)})
    assert r.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert "no-store" in r.headers["cache-control"]


def test_the_consent_cookie_is_host_prefixed_secure_httponly_and_has_no_domain(mundo):
    r = mundo.http.get("/oauth/consentimiento", params={"solicitud": _solicitud(mundo)})
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(COOKIE + "=")
    flags = cookie.lower()
    assert "secure" in flags and "httponly" in flags and "path=/" in flags and "domain" not in flags
    assert "samesite=lax" in flags


@pytest.mark.parametrize("como", ["inexistente", "caducada", "ya_emitida"])
def test_a_missing_expired_or_used_request_shows_an_error_and_sets_no_cookie(mundo, como):
    s = {"inexistente": "no-existe", "caducada": _solicitud(mundo, _ahora() - timedelta(minutes=1)),
         "ya_emitida": _solicitud(mundo)}[como]
    if como == "ya_emitida":
        with mundo.motor.begin() as c:
            almacen.emitir_codigo(c, hash_token(s), mundo.uid, hash_token("x"), _ahora() + timedelta(minutes=5))
    r = mundo.http.get("/oauth/consentimiento", params={"solicitud": s})
    assert r.status_code == 400 and "set-cookie" not in r.headers


@pytest.mark.parametrize("params", [{}, {"solicitud": ""}])
def test_a_consent_page_without_a_request_id_is_a_clean_400(mundo, params):
    assert mundo.http.get("/oauth/consentimiento", params=params).status_code == 400


def test_a_request_of_a_client_that_no_longer_exists_shows_an_error(mundo):
    s = "sol-" + uuid.uuid4().hex
    with mundo.motor.begin() as c:
        almacen.guardar_solicitud(c, solicitud_hash=hash_token(s), client_id="cli-desconocido", redirect_uri=REDIRECT,
                                  redirect_explicito=True, code_challenge="c" * 43, state_cliente=None,
                                  alcances=["cv"], recurso=f"{BASE}/mcp", caduca_en=_ahora() + timedelta(minutes=10))
    try:
        r = mundo.http.get("/oauth/consentimiento", params={"solicitud": s})
        assert r.status_code == 400 and "set-cookie" not in r.headers
    finally:
        with mundo.motor.begin() as c:
            c.execute(text("DELETE FROM mcp_codigos WHERE solicitud_hash=:h"), {"h": hash_token(s)})


def test_the_button_without_the_consent_cookie_does_not_go_to_google(mundo):
    r = mundo.http.post("/oauth/consentimiento", data={"solicitud": _solicitud(mundo)})
    assert r.status_code == 403 and "location" not in r.headers


def test_the_button_with_a_cookie_of_another_request_does_not_go_to_google(mundo):
    mundo.http.get("/oauth/consentimiento", params={"solicitud": _solicitud(mundo)})  # cookie de la solicitud A
    r = mundo.http.post("/oauth/consentimiento", data={"solicitud": _solicitud(mundo)})  # boton de la B
    assert r.status_code == 403 and "location" not in r.headers


def test_a_tampered_cookie_is_rejected(mundo):
    s = _solicitud(mundo)
    mundo.http.get("/oauth/consentimiento", params={"solicitud": s})
    valor = mundo.http.cookies.get(COOKIE)
    mundo.http.cookies.clear()
    mundo.http.cookies.set(COOKIE, valor[:-2] + ("aa" if not valor.endswith("aa") else "bb"), domain="cv.example")
    r = mundo.http.post("/oauth/consentimiento", data={"solicitud": s})
    assert r.status_code == 403 and "location" not in r.headers


def test_the_button_sends_to_google_with_pkce_our_own_state_and_our_callback(mundo):
    s = _solicitud(mundo)
    r = _consentir(mundo, s)
    destino = urlsplit(r.headers["location"])
    q = {k: v[0] for k, v in parse_qs(destino.query).items()}
    assert r.status_code == 302 and f"{destino.scheme}://{destino.netloc}{destino.path}" == \
        "https://accounts.google.com/o/oauth2/v2/auth"
    assert (q["client_id"], q["redirect_uri"], q["response_type"], q["code_challenge_method"]) == (
        GOOGLE_CLIENT, CALLBACK_GOOGLE, "code", "S256")
    assert "openid" in q["scope"].split() and "email" in q["scope"].split()
    assert len(q["state"]) >= 32 and q["state"] not in (s, "estado-cliente") and len(q["code_challenge"]) == 43
    assert s not in r.headers["location"] and "estado-cliente" not in r.headers["location"]


def test_each_trip_to_google_uses_a_fresh_state(mundo):
    s = _solicitud(mundo)
    assert _estado_google(_consentir(mundo, s)) != _estado_google(_consentir(mundo, s))


def test_a_state_that_does_not_match_aborts_the_login_and_issues_nothing(mundo):
    s = _solicitud(mundo)
    r, _ = _volver(mundo, s, state="otro-estado")
    assert r.status_code == 400 and "location" not in r.headers
    assert mundo.llamadas_google == []  # ni siquiera se pide el canje a Google
    assert _fila(mundo, s).estado == "pendiente" and _fila(mundo, s).codigo_hash is None


def test_a_callback_without_state_or_without_cookie_aborts(mundo):
    s = _solicitud(mundo)
    r, _ = _volver(mundo, s, state=None)
    assert r.status_code == 400
    mundo.http.cookies.clear()
    r2 = mundo.http.get("/oauth/google/callback", params={"code": "c", "state": "s"})
    assert r2.status_code == 400 and mundo.llamadas_google == []


def test_the_cookie_from_the_first_step_alone_is_not_enough_for_the_callback(mundo):
    s = _solicitud(mundo)
    mundo.http.get("/oauth/consentimiento", params={"solicitud": s})  # sin pulsar el boton: sin state propio
    r = mundo.http.get("/oauth/google/callback", params={"code": "c", "state": "algo"})
    assert r.status_code == 400 and mundo.llamadas_google == []


# ---------------------------------------------------------------- 3.6 callback de Google (R11, R12, R7)

def test_an_invited_person_gets_a_code_bound_to_her_and_the_client_state_is_returned(mundo):
    s = _solicitud(mundo)
    r, a_google = _volver(mundo, s)
    destino = urlsplit(r.headers["location"])
    q = {k: v[0] for k, v in parse_qs(destino.query).items()}
    assert r.status_code == 302 and f"{destino.scheme}://{destino.netloc}{destino.path}" == REDIRECT
    assert q["state"] == "estado-cliente" and len(q["code"]) >= 43
    fila = _fila(mundo, s)
    assert (fila.estado, fila.usuario_id, fila.codigo_hash) == ("emitido", mundo.uid, hash_token(q["code"]))
    ((code, verifier, redirect),) = mundo.llamadas_google
    assert (code, redirect) == ("code-de-google", CALLBACK_GOOGLE) and len(verifier) >= 43
    assert f"{COOKIE}=" in r.headers["set-cookie"] and "max-age=0" in r.headers["set-cookie"].lower()


def test_the_pkce_challenge_sent_to_google_matches_the_verifier_used_for_the_exchange(mundo):
    import hashlib
    _, a_google = _volver(mundo, _solicitud(mundo))
    reto = parse_qs(urlsplit(a_google.headers["location"]).query)["code_challenge"][0]
    verifier = mundo.llamadas_google[0][1]
    assert base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=") == reto


def test_a_person_who_is_not_invited_gets_access_denied_and_no_code(mundo):
    mundo.invitada = False
    s = _solicitud(mundo)
    r, _ = _volver(mundo, s)
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    assert r.status_code == 302 and urlsplit(r.headers["location"]).netloc == "app.example"
    assert q["error"] == "access_denied" and q["state"] == "estado-cliente" and "code" not in q
    assert _fila(mundo, s).estado == "pendiente" and _fila(mundo, s).codigo_hash is None


def test_if_the_user_cannot_be_resolved_there_is_no_code_even_if_the_invitation_check_passed(mundo):
    mundo.resuelve = False
    s = _solicitud(mundo)
    r, _ = _volver(mundo, s)
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["error"] == ["access_denied"] and "code" not in q and _fila(mundo, s).codigo_hash is None


def test_an_unverified_email_is_rejected_without_a_code(mundo):
    mundo.id_token = lambda: _id_token(mundo.par, email_verified=False)
    s = _solicitud(mundo)
    r, _ = _volver(mundo, s)
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["error"] == ["access_denied"] and "code" not in q and _fila(mundo, s).codigo_hash is None


@pytest.mark.parametrize("cambio", [{"aud": "otro-cliente"}, {"iss": "https://evil.example"}, {"exp": 1},
                                    {"email": None}])
def test_a_bad_google_token_is_rejected_without_a_code(mundo, cambio):
    mundo.id_token = lambda: _id_token(mundo.par, **cambio)
    s = _solicitud(mundo)
    r, _ = _volver(mundo, s)
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["error"] == ["access_denied"] and "code" not in q and _fila(mundo, s).codigo_hash is None


def test_a_token_signed_by_someone_else_is_rejected(mundo):
    mundo.id_token = lambda: _id_token(rsa.newkeys(1024), email="ana@ejemplo.es")
    r, _ = _volver(mundo, _solicitud(mundo))
    assert parse_qs(urlsplit(r.headers["location"]).query)["error"] == ["access_denied"]


def test_if_google_reports_an_error_there_is_no_exchange_and_no_code(mundo):
    s = _solicitud(mundo)
    r, _ = _volver(mundo, s, code=None, error="access_denied")
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["error"] == ["access_denied"] and "code" not in q and mundo.llamadas_google == []


def test_if_the_exchange_with_google_fails_the_client_gets_an_error_and_no_code(mundo):
    mundo.id_token = RuntimeError("google caido")
    s = _solicitud(mundo)
    r, _ = _volver(mundo, s)
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["error"] == ["temporarily_unavailable"] and "code" not in q and _fila(mundo, s).codigo_hash is None
    assert "google caido" not in r.headers["location"]


def test_if_the_database_fails_while_resolving_the_person_the_client_gets_an_error_and_no_code(mundo):
    mundo.resuelve = RuntimeError("bd caida")
    s = _solicitud(mundo)
    r, _ = _volver(mundo, s)
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["error"] == ["temporarily_unavailable"] and "code" not in q and _fila(mundo, s).codigo_hash is None


def test_the_callback_cannot_be_replayed_to_get_a_second_code(mundo):
    s = _solicitud(mundo)
    r, a_google = _volver(mundo, s)
    primero = _fila(mundo, s).codigo_hash
    q = {"code": "code-de-google", "state": _estado_google(a_google)}
    segunda = mundo.http.get("/oauth/google/callback", params=q)  # la cookie ya se borro
    assert segunda.status_code == 400 and _fila(mundo, s).codigo_hash == primero


def test_the_callback_replayed_with_the_same_cookie_does_not_issue_a_second_code(mundo):
    s = _solicitud(mundo)
    a_google = _consentir(mundo, s)
    q = {"code": "code-de-google", "state": _estado_google(a_google)}
    cookie = mundo.http.cookies.get(COOKIE)
    assert mundo.http.get("/oauth/google/callback", params=q).status_code == 302
    primero = _fila(mundo, s).codigo_hash
    mundo.http.cookies.set(COOKIE, cookie, domain="cv.example")  # el atacante conserva la cookie vieja
    segunda = mundo.http.get("/oauth/google/callback", params=q)
    assert segunda.status_code == 400 and _fila(mundo, s).codigo_hash == primero and len(mundo.llamadas_google) == 1


def test_the_person_is_resolved_from_the_verified_token_not_from_the_query(mundo):
    s = _solicitud(mundo)
    r, _ = _volver(mundo, s, email="otra@persona.es", usuario_id=str(uuid.uuid4()))
    assert _fila(mundo, s).usuario_id == mundo.uid
