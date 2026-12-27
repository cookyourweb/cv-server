"""Paridad Flask -> FastAPI (PR0 de mcp-remoto-oauth, R33).

Render hoy arranca `gunicorn server:app` (Flask). Para montar `/mcp` hay que pasar a
`uvicorn api:app`. Este test garantiza que el cambio no pierde ninguna ruta ni cambia
el CORS del panel: cada (metodo, ruta) de Flask existe en FastAPI, salvo una lista
EXPLICITA y justificada de excepciones.
"""
import re

import pytest
from fastapi.testclient import TestClient

import api
import server as srv

# Solo existe en Flask: ruta automatica `static` de Flask. No hay carpeta `static/`
# en el repo, asi que siempre respondia 404.
SOLO_EN_FLASK = {("GET", "/static/{filename}")}

# Solo existe en FastAPI: documentacion automatica y rutas nuevas que Flask nunca tuvo.
SOLO_EN_FASTAPI = {
    ("GET", "/docs"),
    ("GET", "/docs/oauth2-redirect"),
    ("GET", "/openapi.json"),
    ("GET", "/redoc"),
    ("GET", "/buscar-para-usuaria/progress"),
    ("GET", "/resumen-pendientes"),
    # Panel read API (F1-8a, D10): FastAPI only.
    ("GET", "/candidaturas"),
    ("GET", "/candidaturas/eliminadas"),
    ("GET", "/opciones"),
    ("GET", "/cuenta/ficha"),  # D35
    ("PATCH", "/cuenta/ficha"),
    ("PATCH", "/candidaturas/{fila_id}"),  # F1-8b
    ("POST", "/candidaturas/eliminar"),
    ("POST", "/candidaturas/restaurar"),
    ("POST", "/candidaturas/{fila_id}/deshacer-estado"),
    # Machine API (F1-6a, D10): FastAPI only.
    ("GET", "/maquina/salud"),
    ("GET", "/maquina/ofertas/{id_opaco}"),
    ("POST", "/maquina/ofertas/{id_opaco}/acciones/{accion}"),
    ("PUT", "/maquina/ofertas/{id_opaco}/documentos"),
    ("GET", "/maquina/ofertas"),  # temporary, F1-11b (D20)
    ("GET", "/maquina/usuarias/activas"),
}

_IGNORADOS = {"HEAD", "OPTIONS"}


def _rutas_flask():
    salida = set()
    for regla in srv.app.url_map.iter_rules():
        ruta = re.sub(r"<(?:[a-z_]+:)?([a-z_]+)>", r"{\1}", regla.rule)
        salida |= {(m, ruta) for m in regla.methods - _IGNORADOS}
    return salida


def _rutas_fastapi():
    salida = set()
    for ruta in api.app.routes:
        for m in getattr(ruta, "methods", None) or []:
            if m not in _IGNORADOS:
                salida.add((m, ruta.path))
    return salida


def test_every_flask_route_exists_in_fastapi_except_the_explicit_list():
    faltan = _rutas_flask() - _rutas_fastapi() - SOLO_EN_FLASK
    assert not faltan, f"Rutas de Flask que FastAPI no sirve: {sorted(faltan)}"


def test_fastapi_has_no_unlisted_extra_routes():
    sobran = _rutas_fastapi() - _rutas_flask() - SOLO_EN_FASTAPI
    assert not sobran, f"Rutas nuevas en FastAPI sin declarar: {sorted(sobran)}"


def test_the_exception_lists_are_not_stale():
    assert SOLO_EN_FLASK <= _rutas_flask() - _rutas_fastapi()
    assert SOLO_EN_FASTAPI <= _rutas_fastapi() - _rutas_flask()


def test_the_landing_page_is_served_without_cache():
    r = TestClient(api.app).get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert r.headers["cache-control"] == "no-store, no-cache, must-revalidate"
    with srv.app.test_client() as c:
        assert r.text.strip() == c.get("/").get_data(as_text=True).strip()


# --- CORS del panel -------------------------------------------------------------------

PANEL = "https://panel.ejemplo"
PREVIEW = "https://panel-empleo-abc123-cookyourwebs-projects.vercel.app"
RUTAS_CON_CORS = ["/yo", "/health", "/perfil", "/consentimientos/almacenar_cv", "/cv/es",
                  "/extraccion", "/cuenta", "/encajes", "/clave-api", "/ofertas/abc-123/encaje"]
RUTAS_SIN_CORS = ["/generar-cv", "/usuarios", "/crear-oferta", "/puntuar-ofertas", "/",
                  "/ofertas/abc", "/ofertas/a/b/encaje", "/no-existe"]
ORIGENES = [PANEL, PREVIEW, "https://evil.example", "http://localhost:4200"]
CABECERAS = ["access-control-allow-origin", "access-control-allow-methods",
             "access-control-allow-headers", "access-control-allow-credentials", "vary"]


def _cors(respuesta):
    h = {k.lower(): v for k, v in respuesta.headers.items()}
    return {k: h.get(k) for k in CABECERAS if k != "vary"} | {
        "vary_origin": "origin" in (h.get("vary") or "").lower()}


@pytest.fixture
def clientes(monkeypatch):
    monkeypatch.setattr(srv, "ORIGENES_PERMITIDOS", [PANEL])
    with srv.app.test_client() as flask_c:
        yield flask_c, TestClient(api.app, raise_server_exceptions=False)


@pytest.mark.parametrize("origen", ORIGENES)
@pytest.mark.parametrize("ruta", RUTAS_CON_CORS + RUTAS_SIN_CORS)
def test_fastapi_cors_matches_flask_on_simple_requests(clientes, ruta, origen):
    flask_c, fast_c = clientes
    esperado = _cors(flask_c.get(ruta, headers={"Origin": origen}))
    assert _cors(fast_c.get(ruta, headers={"Origin": origen})) == esperado


@pytest.mark.parametrize("origen", ORIGENES)
@pytest.mark.parametrize("ruta", RUTAS_CON_CORS + RUTAS_SIN_CORS)
def test_fastapi_cors_matches_flask_on_preflight(clientes, ruta, origen):
    flask_c, fast_c = clientes
    cab = {"Origin": origen, "Access-Control-Request-Method": "PUT"}
    esperado = _cors(flask_c.options(ruta, headers=cab))
    assert _cors(fast_c.options(ruta, headers=cab)) == esperado


def test_the_panel_origin_really_gets_headers_so_the_matrix_is_not_vacuous(clientes):
    _flask_c, fast_c = clientes
    r = fast_c.options("/yo", headers={"Origin": PANEL, "Access-Control-Request-Method": "GET"})
    assert r.headers["access-control-allow-origin"] == PANEL
    assert r.headers["access-control-allow-methods"] == "GET, POST, PUT, PATCH, DELETE, OPTIONS"
