"""Cableado de `api.py` con el MCP remoto: apagado por defecto y sin tocar ninguna ruta existente (R17)."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

import api

RUTAS_MCP = ("/authorize", "/token", "/register", "/revoke", "/.well-known/oauth-authorization-server",
             "/.well-known/oauth-protected-resource/mcp", "/oauth/consentimiento", "/oauth/google/callback")


def test_the_real_app_mounts_nothing_when_the_flag_is_off():
    rutas = {getattr(r, "path", None) for r in api.app.routes}
    assert not rutas & set(RUTAS_MCP)
    assert not [r for r in api.app.routes if r.__class__.__name__ == "Mount" and r.path in ("", "/")]


def test_montar_mcp_with_the_flag_off_changes_nothing():
    destino = FastAPI()
    antes = list(destino.routes)
    assert api.montar_mcp(destino, entorno={"MCP_REMOTO_ACTIVO": "0"}) is False
    assert list(destino.routes) == antes


@pytest.mark.bd
def test_montar_mcp_with_the_flag_on_mounts_the_oauth_routes_and_keeps_ours(url_de_pruebas, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", url_de_pruebas)
    destino = FastAPI()

    @destino.get("/propia")
    def propia():
        return {"ok": True}

    entorno = {"MCP_REMOTO_ACTIVO": "1", "MCP_URL_PUBLICA": "https://cv.example", "DATABASE_URL": url_de_pruebas,
               "GOOGLE_OAUTH_CLIENT_SECRET": "secreto-de-pruebas", "MCP_HUELLA_SECRETO": "huella-de-pruebas"}
    assert api.montar_mcp(destino, entorno=entorno) is True
    http = TestClient(destino, base_url="https://cv.example")
    assert http.get("/.well-known/oauth-authorization-server").status_code == 200
    assert http.get("/propia").json() == {"ok": True}
    assert http.post("/register").status_code == 404


def test_the_mcp_is_wired_with_the_panels_guest_check_and_the_google_audience(monkeypatch):
    from mcp_remoto import montaje
    vistos = {}
    monkeypatch.setattr(montaje, "montar", lambda destino, **kw: vistos.update(kw) or False)
    api.montar_mcp(FastAPI(), entorno={})
    assert vistos["autorizar"] is api._autorizar_invitada
    assert vistos["google_client_id"] == api.server.CONFIG_OIDC.audiencia


def test_the_mcp_is_wired_with_a_lazy_factory_of_the_real_services(monkeypatch):
    """`servicios` es una fabrica: con el flag apagado no se construye nada (ni ejecutor ni hilos)."""
    from mcp_remoto import montaje, servicios
    vistos, construidos = {}, []
    monkeypatch.setattr(montaje, "montar", lambda destino, **kw: vistos.update(kw) or False)
    monkeypatch.setattr(servicios, "construir_servicios", lambda *a, **k: construidos.append((a, k)) or "S")
    api.montar_mcp(FastAPI(), entorno={})
    assert construidos == []
    assert vistos["servicios"]() == "S"
    assert construidos[0][0][0] is api.base_de_datos.motor


def _estado_del_arranque(entorno_extra: dict, ruta: str = "/.well-known/oauth-authorization-server") -> str:
    """Importa `api` en un proceso NUEVO (el flag se lee al importar) y pregunta por los metadatos OAuth."""
    codigo = ("from starlette.testclient import TestClient; import api; "
              f"print(TestClient(api.app, base_url='https://cv.example').get({ruta!r}).status_code)")
    entorno = {**os.environ, **entorno_extra}
    r = subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True, env=entorno,
                       cwd=Path(__file__).resolve().parent.parent, timeout=60)
    assert r.returncode == 0, r.stderr[-500:]
    return r.stdout.strip().splitlines()[-1]


@pytest.mark.bd
def test_importing_api_mounts_the_mcp_only_when_the_flag_is_on(url_de_pruebas):
    base = {"MCP_URL_PUBLICA": "https://cv.example", "DATABASE_URL": url_de_pruebas,
            "GOOGLE_OAUTH_CLIENT_SECRET": "secreto-de-pruebas", "MCP_HUELLA_SECRETO": "huella-de-pruebas"}
    assert _estado_del_arranque({**base, "MCP_REMOTO_ACTIVO": "0"}) == "404"
    assert _estado_del_arranque({**base, "MCP_REMOTO_ACTIVO": "1"}) == "200"


@pytest.mark.bd
def test_importing_api_with_the_flag_on_serves_mcp_behind_a_token_and_with_it_off_there_is_no_mcp(url_de_pruebas):
    base = {"MCP_URL_PUBLICA": "https://cv.example", "DATABASE_URL": url_de_pruebas,
            "GOOGLE_OAUTH_CLIENT_SECRET": "secreto-de-pruebas", "MCP_HUELLA_SECRETO": "huella-de-pruebas"}
    assert _estado_del_arranque({**base, "MCP_REMOTO_ACTIVO": "0"}, "/mcp") == "404"
    assert _estado_del_arranque({**base, "MCP_REMOTO_ACTIVO": "1"}, "/mcp") == "401"


def test_the_mcp_looks_clients_up_with_the_priority_lookup_not_an_empty_stub(monkeypatch):
    import anyio
    from mcp_remoto import montaje
    vistos = {}
    monkeypatch.setattr(montaje, "montar", lambda destino, **kw: vistos.update(kw) or False)
    api.montar_mcp(FastAPI(), entorno={"MCP_CLIENTES": "[]"})
    claude = anyio.run(vistos["buscar_cliente"], "claude-ai")
    assert claude is not None and claude.client_id == "claude-ai"
    assert anyio.run(vistos["buscar_cliente"], "no-existe") is None


def test_the_clients_are_read_from_the_environment_of_the_call(monkeypatch):
    import anyio
    from mcp_remoto import montaje
    vistos = {}
    monkeypatch.setattr(montaje, "montar", lambda destino, **kw: vistos.update(kw) or False)
    entorno = {"MCP_CLIENTES": '[{"client_id": "otro", "redirect_uris": ["https://o.example/cb"]}]'}
    api.montar_mcp(FastAPI(), entorno=entorno)
    assert anyio.run(vistos["buscar_cliente"], "otro").client_id == "otro"


def test_unknown_ids_only_reach_the_database_when_dynamic_registration_is_on(monkeypatch):
    import anyio
    from mcp_remoto import clientes, montaje
    consultados = []

    def falso_leer_dcr_de_bd(motor):
        async def leer(client_id):
            consultados.append(client_id)
        return leer

    monkeypatch.setattr(clientes, "leer_dcr_de_bd", falso_leer_dcr_de_bd)
    vistos = {}
    monkeypatch.setattr(montaje, "montar", lambda destino, **kw: vistos.update(kw) or False)
    api.montar_mcp(FastAPI(), entorno={})
    assert anyio.run(vistos["buscar_cliente"], "uuid-x") is None
    assert consultados == []
    api.montar_mcp(FastAPI(), entorno={"MCP_DCR_ACTIVO": "1"})
    assert anyio.run(vistos["buscar_cliente"], "uuid-x") is None
    assert consultados == ["uuid-x"]
