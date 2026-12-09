"""4.2: busqueda de clientes con prioridad prerregistro > CIMD > DCR (R13). Sin red ni BD: todo inyectado."""
import json

import pytest

from mcp_remoto import clientes
from mcp_remoto.oauth_puro import DocumentoCIMD, ErrorCIMD
from mcp_remoto.proveedor import ClienteCV

URL_CIMD = "https://app.example.com/oauth/client.json"
DOC = DocumentoCIMD(URL_CIMD, "App CIMD", ("https://app.example.com/cb",))


class DescargadorFalso:
    def __init__(self, doc=DOC, error=None):
        self.doc, self.error, self.pedidas = doc, error, []

    def descargar(self, url):
        self.pedidas.append(url)
        if self.error:
            raise self.error
        return self.doc


class DcrFalso:
    def __init__(self, cliente=None):
        self.cliente, self.pedidos = cliente, []

    async def __call__(self, client_id):
        self.pedidos.append(client_id)
        return self.cliente


def _buscador(descargador=None, dcr=None, entorno=None):
    return clientes.BuscadorClientes(descargador=descargador or DescargadorFalso(), leer_dcr=dcr or DcrFalso(),
                                     entorno={} if entorno is None else entorno)


def _entorno_con(*entradas):
    return {"MCP_CLIENTES": json.dumps(list(entradas))}


def _dcr_cliente():
    return ClienteCV(client_id=URL_CIMD, redirect_uris=["https://dcr.example/cb"], token_endpoint_auth_method="none")


# ---------------------------------------------------------------- prerregistrados de fabrica

def test_claude_ai_esta_prerregistrado_como_cliente_publico():
    c = clientes.prerregistrados({})["claude-ai"]
    assert [str(u) for u in c.redirect_uris] == ["https://claude.ai/api/mcp/auth_callback"]
    assert c.token_endpoint_auth_method == "none" and c.client_secret is None


def test_claude_code_y_opencode_son_publicos_y_de_loopback():
    for client_id in ("claude-code", "opencode"):
        c = clientes.prerregistrados({})[client_id]
        assert c.token_endpoint_auth_method == "none" and c.client_secret is None
        assert all(str(u).startswith(("http://localhost", "http://127.0.0.1")) for u in c.redirect_uris)


def test_claude_code_acepta_cualquier_puerto_de_loopback_pero_no_otra_ruta():
    c = ClienteCV.model_validate(clientes.prerregistrados({})["claude-code"].model_dump())
    assert str(c.validate_redirect_uri("http://localhost:54321/callback")) == "http://localhost:54321/callback"
    for mala in ("http://localhost:54321/otra", "http://evil.example/callback", "https://localhost:54321/callback"):
        with pytest.raises(Exception):
            c.validate_redirect_uri(mala)


def test_claude_ai_solo_acepta_su_redirect_exacta():
    c = ClienteCV.model_validate(clientes.prerregistrados({})["claude-ai"].model_dump())
    with pytest.raises(Exception):
        c.validate_redirect_uri("https://claude.ai/api/mcp/auth_callback/x")


# ---------------------------------------------------------------- prerregistrados por entorno (secreto por NOMBRE de variable)

ENTRADA = {"client_id": "mi-cliente", "client_name": "Mio", "redirect_uris": ["https://mio.example/cb"]}


def test_un_cliente_del_entorno_sin_secreto_es_publico():
    c = clientes.prerregistrados(_entorno_con(ENTRADA))["mi-cliente"]
    assert c.token_endpoint_auth_method == "none" and c.client_secret is None


def test_el_secreto_se_lee_de_la_variable_nombrada_al_buscar_y_no_se_guarda():
    entorno = _entorno_con({**ENTRADA, "secreto_var": "SECRETO_MIO"}) | {"SECRETO_MIO": "uno"}
    assert clientes.prerregistrados(entorno)["mi-cliente"].client_secret == "uno"
    entorno["SECRETO_MIO"] = "dos"
    assert clientes.prerregistrados(entorno)["mi-cliente"].client_secret == "dos"
    assert clientes.prerregistrados(entorno)["mi-cliente"].token_endpoint_auth_method == "client_secret_post"


def test_variable_del_secreto_ausente_o_vacia_descarta_el_cliente():
    entrada = {**ENTRADA, "secreto_var": "SECRETO_MIO"}
    assert "mi-cliente" not in clientes.prerregistrados(_entorno_con(entrada))
    assert "mi-cliente" not in clientes.prerregistrados(_entorno_con(entrada) | {"SECRETO_MIO": ""})


def test_un_secreto_escrito_en_el_json_se_rechaza_y_no_llega_a_ninguna_parte():
    c = clientes.prerregistrados(_entorno_con({**ENTRADA, "client_secret": "en-claro"}))
    assert "mi-cliente" not in c
    assert "en-claro" not in repr(c)


def test_json_roto_o_entradas_invalidas_no_tiran_los_de_fabrica():
    for crudo in ("{no es json", "[1, 2]", "5", "null", "true", '{"client_id": "x"}', json.dumps([{"client_id": "x"}])):
        assert "claude-ai" in clientes.prerregistrados({"MCP_CLIENTES": crudo})
    assert "x" not in clientes.prerregistrados({"MCP_CLIENTES": json.dumps([{"client_id": "x"}])})


def test_redirect_inseguro_en_el_entorno_descarta_el_cliente():
    mala = {**ENTRADA, "redirect_uris": ["http://evil.example/cb"]}
    assert "mi-cliente" not in clientes.prerregistrados(_entorno_con(mala))


def test_el_entorno_puede_sustituir_uno_de_fabrica():
    c = clientes.prerregistrados(_entorno_con({**ENTRADA, "client_id": "claude-ai"}))["claude-ai"]
    assert [str(u) for u in c.redirect_uris] == ["https://mio.example/cb"]


# ---------------------------------------------------------------- prioridad prerregistro > CIMD > DCR

@pytest.mark.anyio
async def test_prerregistro_gana_a_cimd_y_a_dcr_y_no_descarga_nada():
    d, dcr = DescargadorFalso(), DcrFalso(_dcr_cliente())
    entrada = {"client_id": URL_CIMD, "client_name": "Prerregistrado", "redirect_uris": ["https://pre.example/cb"]}
    c = await _buscador(d, dcr, _entorno_con(entrada)).buscar(URL_CIMD)
    assert c.client_name == "Prerregistrado"
    assert d.pedidas == [] and dcr.pedidos == []


@pytest.mark.anyio
async def test_cimd_gana_a_dcr():
    d, dcr = DescargadorFalso(), DcrFalso(_dcr_cliente())
    c = await _buscador(d, dcr).buscar(URL_CIMD)
    assert c.client_name == "App CIMD" and [str(u) for u in c.redirect_uris] == ["https://app.example.com/cb"]
    assert d.pedidas == [URL_CIMD] and dcr.pedidos == []


@pytest.mark.anyio
async def test_cliente_cimd_es_publico_y_valido_para_el_proveedor():
    c = await _buscador().buscar(URL_CIMD)
    assert isinstance(c, ClienteCV) or c.model_dump()
    assert c.client_id == URL_CIMD and c.token_endpoint_auth_method == "none" and c.client_secret is None
    assert c.scope == "cv"


@pytest.mark.anyio
async def test_si_el_cimd_no_vale_se_cae_a_dcr():
    d, dcr = DescargadorFalso(error=ErrorCIMD("mal")), DcrFalso(_dcr_cliente())
    c = await _buscador(d, dcr).buscar(URL_CIMD)
    assert [str(u) for u in c.redirect_uris] == ["https://dcr.example/cb"]
    assert d.pedidas == [URL_CIMD] and dcr.pedidos == [URL_CIMD]


@pytest.mark.anyio
async def test_cimd_roto_y_sin_dcr_es_desconocido():
    assert await _buscador(DescargadorFalso(error=ErrorCIMD("mal"))).buscar(URL_CIMD) is None


@pytest.mark.anyio
async def test_un_id_que_no_es_url_https_nunca_se_descarga():
    for client_id in ("abc-123", "http://app.example.com/c.json", "ftp://x/y", "", "claude-ai-no"):
        d, dcr = DescargadorFalso(), DcrFalso()
        assert await _buscador(d, dcr).buscar(client_id) is None
        assert d.pedidas == [] and dcr.pedidos == [client_id]


@pytest.mark.anyio
async def test_un_id_desconocido_no_prerregistrado_va_a_dcr():
    dcr = DcrFalso(_dcr_cliente())
    assert await _buscador(dcr=dcr).buscar("uuid-dcr") is dcr.cliente


@pytest.mark.anyio
async def test_prerregistrado_de_fabrica_se_encuentra_sin_red():
    d = DescargadorFalso()
    c = await _buscador(d).buscar("claude-ai")
    assert c.client_id == "claude-ai" and d.pedidas == []


@pytest.fixture
def anyio_backend():
    return "asyncio"
