"""2.3: redirect URI exacta; loopback con cualquier puerto (RFC 8252 7.3) (R9b, R13)."""
import pytest

from mcp_remoto import oauth_puro as op

CLAUDE_AI = "https://claude.ai/api/mcp/auth_callback"


def ok(solicitada, *registradas):
    return op.redirect_uri_valida(solicitada, registradas)


def test_coincidencia_exacta():
    assert ok(CLAUDE_AI, CLAUDE_AI)
    assert ok(CLAUDE_AI, "https://otra.example/cb", CLAUDE_AI)


@pytest.mark.parametrize("solicitada", [
    "http://evil.example/cb",
    "http://claude.ai/api/mcp/auth_callback",             # esquema
    "https://claude.ai.evil.com/api/mcp/auth_callback",   # sufijo en el host
    "https://evil.com/https://claude.ai/api/mcp/auth_callback",
    "https://claude.ai@evil.com/api/mcp/auth_callback",
    "https://claude.ai:8443/api/mcp/auth_callback",
    "https://claude.ai/api/mcp/auth_callback/",           # barra extra
    "https://claude.ai/api/mcp/auth_callback?x=1",
    "https://claude.ai/api/mcp/auth_callback#f",
    "https://claude.ai/api/mcp/auth_callback.evil",       # prefijo
    "https://claude.ai/api/mcp/auth_callback/../x",
    "https://CLAUDE.AI/api/mcp/auth_callback",            # mayusculas: exacto es exacto
    "https://claude.ai/api/mcp/auth_callbac",
    "https://claude.ai\\@evil.com/api/mcp/auth_callback",
    " " + CLAUDE_AI,
    CLAUDE_AI + "\n",
    "",
    None,
    42,
])
def test_no_exacta_se_rechaza(solicitada):
    assert not ok(solicitada, CLAUDE_AI)


def test_sin_registradas_no_hay_nada_valido():
    assert not ok("", "")
    assert not ok(CLAUDE_AI)
    assert not ok(CLAUDE_AI, "")


def test_registrada_no_loopback_no_admite_otro_puerto():
    assert not ok("https://app.example:9000/cb", "https://app.example/cb")
    assert not ok("https://app.example:9000/cb", "https://app.example:8000/cb")


@pytest.mark.parametrize("registrada,solicitada", [
    ("http://localhost/callback", "http://localhost:54321/callback"),
    ("http://localhost:3000/callback", "http://localhost:3000/callback"),
    ("http://localhost:3000/callback", "http://localhost:54321/callback"),
    ("http://127.0.0.1/cb", "http://127.0.0.1:8123/cb"),
    ("http://[::1]/cb", "http://[::1]:8123/cb"),
    ("http://localhost/cb", "http://localhost/cb"),
    ("http://localhost/cb", "http://LOCALHOST:5000/cb"),
])
def test_loopback_acepta_cualquier_puerto(registrada, solicitada):
    assert ok(solicitada, registrada)


@pytest.mark.parametrize("solicitada", [
    "http://localhost:5000/otro",                  # otro path
    "http://localhost:5000/callback/",
    "http://localhost:5000/callback?x=1",
    "http://localhost:5000/callback#f",
    "https://localhost:5000/callback",             # esquema distinto
    "http://127.0.0.1:5000/callback",              # otro host literal
    "http://[::1]:5000/callback",
    "http://localhost.evil.com/callback",
    "http://localhost.evil.com:5000/callback",
    "http://localhost@evil.com/callback",
    "http://localhost:5000@evil.com/callback",
    "http://evil.com/callback",
    "http://localhost:0/callback",
    "http://localhost:65536/callback",
    "http://localhost:abc/callback",
    "http://localhost:/callback",
    "http://localhost:+80/callback",
    "http://localhost:5000\\@evil.com/callback",
    "http://user:pw@localhost:5000/callback",
    "http://localhost:5000/callback\n",
    "http://localhost:5000/Callback",              # la ruta distingue mayusculas
    "http:///callback",                            # sin host
    "http://:5000/callback",
])
def test_loopback_rechaza_lo_que_no_sea_solo_el_puerto(solicitada):
    assert not ok(solicitada, "http://localhost/callback")


def test_loopback_ipv4_literal_y_lookalikes():
    reg = "http://127.0.0.1/cb"
    assert not ok("http://127.0.0.1.evil.com/cb", reg)
    assert not ok("http://127.0.0.1.evil.com:5000/cb", reg)
    assert not ok("http://127.0.0.2:5000/cb", reg)
    assert not ok("http://localhost:5000/cb", reg)


def test_puerto_variable_solo_si_la_registrada_es_loopback():
    assert not ok("http://localhost:5000/cb", "https://localhost/cb")  # https no es la excepcion RFC 8252
    assert not ok("http://evil.example:5000/cb", "http://evil.example/cb")
