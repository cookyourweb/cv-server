"""2.5: validacion pura del documento CIMD ya descargado (R13). Sin red."""
import json

import pytest

from mcp_remoto import oauth_puro as op

URL = "https://app.example.com/oauth/client.json"


def doc(**cambios):
    d = {
        "client_id": URL,
        "client_name": "App de ejemplo",
        "redirect_uris": ["https://app.example.com/callback"],
        "token_endpoint_auth_method": "none",
    }
    d.update(cambios)
    return {k: v for k, v in d.items() if v is not None}


def validar(d, url=URL):
    cuerpo = d if isinstance(d, bytes) else json.dumps(d).encode()
    return op.validar_documento_cimd(url, cuerpo)


def falla(d, url=URL):
    with pytest.raises(op.ErrorCIMD):
        validar(d, url)


def test_documento_valido():
    r = validar(doc())
    assert r.client_id == URL
    assert r.nombre == "App de ejemplo"
    assert r.redirect_uris == ("https://app.example.com/callback",)


def test_acepta_loopback_http_y_varias_redirect():
    r = validar(doc(redirect_uris=["http://localhost/cb", "http://127.0.0.1/cb", "https://a.example/x?y=1"]))
    assert len(r.redirect_uris) == 3


def test_sin_nombre_usa_el_host_y_el_nombre_se_limpia():
    assert validar(doc(client_name=None)).nombre == "app.example.com"
    assert validar(doc(client_name="  ")).nombre == "app.example.com"
    n = validar(doc(client_name="Bue\x00n\nom" + "x" * 500)).nombre
    assert "\x00" not in n and "\n" not in n and len(n) <= 100


# --- client_id ------------------------------------------------------------
def test_client_id_distinto_de_la_url():
    falla(doc(client_id="https://evil.example.com/client.json"))
    falla(doc(client_id=URL + "/"))
    falla(doc(client_id=None))
    falla(doc(client_id=123))
    falla(doc(client_id=[URL]))


@pytest.mark.parametrize("url", [
    "http://app.example.com/client.json",       # sin https
    "https://app.example.com/",                 # sin ruta util
    "https://app.example.com",
    "https://app.example.com:8443/client.json",
    "https://user@app.example.com/client.json",
    "https://app.example.com/client.json#x",
    "https://app.example.com/a/../client.json",
    "https://APP.example.com/client.json",      # no canonica
    "ftp://app.example.com/client.json",
    "",
])
def test_url_de_cliente_no_aceptable(url):
    falla(doc(client_id=url), url)


# --- redirect_uris ----------------------------------------------------------
@pytest.mark.parametrize("uris", [
    None, [], "https://app.example.com/cb", [123], [None], [""],
    ["http://evil.example/cb"],
    ["https://app.example.com/cb", "http://evil.example/cb"],
    ["https://*.example.com/cb"],
    ["https://app.example.com/cb#f"],
    ["https://user@app.example.com/cb"],
    ["https://app.example.com\\@evil.com/cb"],
    ["javascript:alert(1)"],
    ["https://app.example.com/ cb"],
    ["https:///cb"],
    ["http://localhost.evil.com/cb"],
    ["https://app.example.com/cb"] * 11,
])
def test_redirect_uris_invalidas(uris):
    falla(doc(redirect_uris=uris))


# --- tamano y formato -------------------------------------------------------
def test_tamano_maximo():
    base = json.dumps(doc(client_name="x")).encode()
    relleno = b" " * (op.CIMD_TAMANO_MAXIMO - len(base))
    assert validar(base + relleno).client_id == URL            # justo 64 KB
    falla(base + relleno + b" ")                                # 64 KB + 1


@pytest.mark.parametrize("cuerpo", [
    b"", b"no es json", b"[]", b'"texto"', b"null", b"123",
    b"\xff\xfe\x00", b'{"client_id": ',
    b"[" * 50000,
])
def test_no_es_un_objeto_json(cuerpo):
    falla(cuerpo)


# --- autenticacion del cliente ----------------------------------------------
@pytest.mark.parametrize("metodo", ["client_secret_basic", "client_secret_post", "private_key_jwt", 1])
def test_solo_cliente_publico(metodo):
    falla(doc(token_endpoint_auth_method=metodo))


def test_sin_metodo_se_toma_como_publico():
    assert validar(doc(token_endpoint_auth_method=None)).client_id == URL


@pytest.mark.parametrize("campo", ["client_secret", "client_secret_expires_at"])
def test_documento_que_trae_secreto_se_rechaza(campo):
    falla(doc(**{campo: "algo"}))
