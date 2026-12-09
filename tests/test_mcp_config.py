"""2.6: configuracion leida al llamar; con el flag activo y faltas, no se monta nada (R17, R37, R38)."""
import pytest

from mcp_remoto import config as cfg

COMPLETO = {
    "MCP_REMOTO_ACTIVO": "1",
    "MCP_URL_PUBLICA": "https://cv.example.com",
    "DATABASE_URL": "postgresql://usuario:CLAVE-BD-SECRETA@host/db",
    "GOOGLE_OAUTH_CLIENT_SECRET": "SECRETO-GOOGLE-XYZ",
}


def montaje(**cambios):
    e = {**COMPLETO, **cambios}
    return cfg.decidir_montaje(cfg.ConfiguracionMCP.desde_entorno({k: v for k, v in e.items() if v is not None}))


def test_completo_y_activo_se_monta():
    m = montaje()
    assert m.montar is True and m.faltantes == ()


@pytest.mark.parametrize("valor", [None, "", "0", "false", "no", "off", " ", "maybe", "2", "si "])
def test_flag_apagado_o_dudoso_no_monta_y_no_se_queja(valor):
    m = montaje(MCP_REMOTO_ACTIVO=valor)
    assert m.montar is False and m.faltantes == ()


@pytest.mark.parametrize("valor", ["1", "true", "TRUE", "yes", "on", " 1 "])
def test_flag_activo(valor):
    assert montaje(MCP_REMOTO_ACTIVO=valor).montar is True


@pytest.mark.parametrize("variable", ["MCP_URL_PUBLICA", "DATABASE_URL", "GOOGLE_OAUTH_CLIENT_SECRET"])
@pytest.mark.parametrize("valor", [None, "", "   "])
def test_falla_cerrado_si_falta_algo(variable, valor):
    m = montaje(**{variable: valor})
    assert m.montar is False
    assert m.faltantes == (variable,)
    assert variable in m.mensaje


def test_faltan_varias_se_listan_todas():
    m = montaje(DATABASE_URL=None, GOOGLE_OAUTH_CLIENT_SECRET=None)
    assert set(m.faltantes) == {"DATABASE_URL", "GOOGLE_OAUTH_CLIENT_SECRET"}


@pytest.mark.parametrize("url", [
    "http://cv.example.com", "ftp://cv.example.com", "https://cv.example.com?x=1",
    "https://cv.example.com#x", "cv.example.com", "https://u@cv.example.com",
])
def test_url_publica_no_aceptable_cuenta_como_falta(url):
    m = montaje(MCP_URL_PUBLICA=url)
    assert m.montar is False and m.faltantes == ("MCP_URL_PUBLICA",)


def test_url_publica_http_solo_en_loopback():
    assert montaje(MCP_URL_PUBLICA="http://localhost:8000").montar is True
    assert montaje(MCP_URL_PUBLICA="http://127.0.0.1:8000").montar is True


def test_el_recurso_se_deriva_de_la_url_publica():
    c = cfg.ConfiguracionMCP.desde_entorno(COMPLETO)
    assert c.recurso() == "https://cv.example.com/mcp"
    c2 = cfg.ConfiguracionMCP.desde_entorno({**COMPLETO, "MCP_URL_PUBLICA": "HTTPS://CV.example.com:443/"})
    assert c2.recurso() == "https://cv.example.com/mcp"


def test_ni_repr_ni_mensaje_filtran_secretos():
    c = cfg.ConfiguracionMCP.desde_entorno(COMPLETO)
    visible = repr(c) + str(c)
    for secreto in ("CLAVE-BD-SECRETA", "SECRETO-GOOGLE-XYZ", "usuario"):
        assert secreto not in visible
    m = montaje(MCP_URL_PUBLICA=None)
    for secreto in ("CLAVE-BD-SECRETA", "SECRETO-GOOGLE-XYZ"):
        assert secreto not in repr(m) + m.mensaje


def test_se_lee_al_llamar_no_al_importar(monkeypatch):
    for k in COMPLETO:
        monkeypatch.delenv(k, raising=False)
    assert cfg.decidir_montaje(cfg.ConfiguracionMCP.desde_entorno()).montar is False
    for k, v in COMPLETO.items():
        monkeypatch.setenv(k, v)
    assert cfg.decidir_montaje(cfg.ConfiguracionMCP.desde_entorno()).montar is True
    monkeypatch.setenv("MCP_REMOTO_ACTIVO", "0")
    assert cfg.decidir_montaje(cfg.ConfiguracionMCP.desde_entorno()).montar is False
