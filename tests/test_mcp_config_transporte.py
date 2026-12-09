"""Variables del transporte (J3.7, J3.8): espera, hosts y origenes permitidos. Se leen al llamar (R17)."""
import pytest

from mcp_remoto.config import ConfiguracionMCP

BASE = {"MCP_REMOTO_ACTIVO": "1", "MCP_URL_PUBLICA": "https://cv.example"}


def _config(**extra):
    return ConfiguracionMCP.desde_entorno({**BASE, **extra})


def test_the_wait_defaults_to_20_seconds():
    assert _config().espera_segundos == 20.0


def test_the_wait_is_read_from_the_environment():
    assert _config(MCP_ESPERA_SEGUNDOS="8").espera_segundos == 8.0
    assert _config(MCP_ESPERA_SEGUNDOS="0").espera_segundos == 0.0


@pytest.mark.parametrize("valor", ["", "abc", "-3", "-0.5", "nan", "inf", "1e9"])
def test_a_bad_wait_falls_back_to_a_safe_value_instead_of_breaking_the_start(valor):
    esperado = 120.0 if valor in ("inf", "1e9") else 20.0
    assert _config(MCP_ESPERA_SEGUNDOS=valor).espera_segundos == esperado


def test_the_public_host_is_always_an_allowed_host():
    assert _config().hosts_permitidos == ("cv.example",)


def test_a_public_url_with_a_port_allows_that_host_and_port():
    assert ConfiguracionMCP.desde_entorno({**BASE, "MCP_URL_PUBLICA": "http://127.0.0.1:8000"}).hosts_permitidos == (
        "127.0.0.1:8000",)


def test_extra_hosts_come_from_the_environment_comma_separated():
    assert _config(MCP_HOSTS_PERMITIDOS=" a.example , b.example,,").hosts_permitidos == (
        "cv.example", "a.example", "b.example")


def test_no_origin_is_allowed_by_default_and_the_list_comes_from_the_environment():
    assert _config().origenes_permitidos == ()
    assert _config(MCP_ORIGENES_PERMITIDOS="https://claude.ai, https://x.example").origenes_permitidos == (
        "https://claude.ai", "https://x.example")


def test_without_a_valid_public_url_no_host_is_allowed():
    assert ConfiguracionMCP.desde_entorno({}).hosts_permitidos == ()
