"""2.2: canonicalizacion de `resource` y audiencia (RFC 8707, R5, R6)."""
import pytest

from mcp_remoto import oauth_puro as op

PROPIO = "https://mcp.example.com/mcp"


@pytest.mark.parametrize("valor", [
    "https://mcp.example.com/mcp",
    "https://MCP.Example.COM/mcp",
    "HTTPS://mcp.example.com/mcp",
    "https://mcp.example.com:443/mcp",
    "https://mcp.example.com/mcp/",
])
def test_formas_equivalentes_dan_la_misma_canonica(valor):
    assert op.canonicalizar_recurso(valor) == PROPIO


@pytest.mark.parametrize("valor", [
    "https://mcp.example.com/mcp#frag",          # fragmento prohibido (RFC 8707)
    "https://mcp.example.com/mcp?x=1",           # query
    "https://mcp.example.com/mcp?",              # query vacia
    "https://user@mcp.example.com/mcp",          # userinfo
    "https://mcp.example.com:443@evil.com/mcp",  # userinfo que imita puerto
    "https://evil.com/mcp?u=https://mcp.example.com/mcp",
    " https://mcp.example.com/mcp",              # espacios
    "https://mcp.example.com/mcp\n",
    "https://mcp.example.com/m%63p",             # porcentaje
    "https://mcp.example.com/mcp/../mcp",        # segmentos punto
    "https://mcp.example.com//mcp",              # segmento vacio
    "https://mcp.example.com/./mcp",
    "https:\\\\mcp.example.com\\mcp",            # barras invertidas
    "https://mcp.example.com./mcp",              # punto final del host
    "https://mcp.example.com:abc/mcp",           # puerto no numerico
    "https://mcp.example.com:0/mcp",
    "https://mcp.example.com:99999/mcp",
    "ftp://mcp.example.com/mcp",
    "https:///mcp",
    "/mcp",
    "mcp.example.com/mcp",
    "",
    None,
    123,
    ["https://mcp.example.com/mcp"],
    "https://mcp.example.com/mсp",          # cirilica en la ruta
])
def test_formas_invalidas_no_tienen_canonica(valor):
    assert op.canonicalizar_recurso(valor) is None


def test_el_host_unicode_pasa_a_punycode_y_no_se_confunde():
    falso = "https://mcp.exаmple.com/mcp"   # 'a' cirilica
    canon = op.canonicalizar_recurso(falso)
    assert canon is not None and canon.startswith("https://mcp.xn--")
    assert canon != PROPIO


@pytest.mark.parametrize("ajeno", [
    "https://evil.com/mcp",
    "https://mcp.example.com.evil.com/mcp",
    "https://mcp.example.com:8443/mcp",
    "http://mcp.example.com/mcp",
    "https://mcp.example.com/MCP",
    "https://mcp.example.com/",
    "https://mcp.example.com/mcp/otro",
    "https://mcp.exаmple.com/mcp",
    "https://mcp.example.com/mcp#x",
    "",
])
def test_resource_ajeno_es_invalid_target(ajeno):
    with pytest.raises(op.ErrorOAuth) as e:
        op.resolver_recurso(ajeno, PROPIO)
    assert e.value.codigo == "invalid_target"


def test_resource_propio_o_ausente_se_liga_a_nuestro_recurso():
    assert op.resolver_recurso(None, PROPIO) == PROPIO
    assert op.resolver_recurso("https://MCP.example.com:443/mcp/", PROPIO) == PROPIO


def test_el_propio_se_canonicaliza_tambien():
    assert op.resolver_recurso(PROPIO, "https://MCP.example.com/mcp/") == PROPIO


@pytest.mark.parametrize("aud,esperado", [
    (PROPIO, True),
    ("https://MCP.example.com:443/mcp/", True),
    ("https://evil.com/mcp", False),
    ("https://accounts.google.com", False),
    ("", False),
    (None, False),
    ([PROPIO], False),
    ([PROPIO, "https://evil.com"], False),
    (PROPIO + "?x=1", False),
])
def test_audiencia_valida(aud, esperado):
    assert op.audiencia_valida(aud, PROPIO) is esperado
