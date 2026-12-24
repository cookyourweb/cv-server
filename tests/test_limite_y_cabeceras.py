"""Per-IP request limits and security headers, the same on Flask (production) and FastAPI.

Before this, nothing stopped one client from sending thousands of requests a minute: enough to
take the single worker down. Two traps the tests pin down:

- Behind Render every request comes from the proxy, so the socket address is useless. And
  Render's proxy APPENDS to a caller-supplied X-Forwarded-For, so that header can be forged.
  The client IP comes from CF-Connecting-IP, which Cloudflare (in front of Render) overwrites.
- n8n calls from one IP with the machine key, many times in a row. A valid machine key is
  exempt, or the daily run would lock itself out.
"""
import pytest
from fastapi.testclient import TestClient

import api
import limite_peticiones as lp
import server as srv

CLAVE = "clave-maquina-de-prueba"


class Reloj:
    def __init__(self):
        self.ahora = 0.0

    def __call__(self):
        return self.ahora


@pytest.fixture
def reloj(monkeypatch):
    r = Reloj()
    monkeypatch.setattr(lp, "_ahora", r)
    lp.reiniciar()
    yield r
    lp.reiniciar()


@pytest.fixture(params=["flask", "fastapi"])
def cliente(request, monkeypatch, reloj):
    monkeypatch.setattr(srv, "CLAVE_MAQUINA", CLAVE)
    if request.param == "flask":
        with srv.app.test_client() as c:
            yield lambda ruta, **kw: c.post(ruta, **kw) if kw.pop("post", False) else c.get(ruta, **kw)
    else:
        c = TestClient(api.app, raise_server_exceptions=False)
        yield lambda ruta, **kw: c.post(ruta, **kw) if kw.pop("post", False) else c.get(ruta, **kw)


def _desde(ip, **extra):
    return {"CF-Connecting-IP": ip, **extra}


# ── Request limits ────────────────────────────────────────────────────────────

def test_past_the_general_limit_the_client_gets_a_429_with_retry_after(cliente):
    for _ in range(lp.MAXIMO_GENERAL):
        assert cliente("/usuarios", headers=_desde("1.1.1.1")).status_code != 429

    r = cliente("/usuarios", headers=_desde("1.1.1.1"))

    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) > 0


def test_one_noisy_client_does_not_block_another(cliente):
    for _ in range(lp.MAXIMO_GENERAL + 1):
        cliente("/usuarios", headers=_desde("1.1.1.1"))

    assert cliente("/usuarios", headers=_desde("2.2.2.2")).status_code != 429


def test_a_forged_x_forwarded_for_does_not_buy_a_fresh_quota(cliente):
    for i in range(lp.MAXIMO_GENERAL):
        cliente("/usuarios", headers=_desde("1.1.1.1", **{"X-Forwarded-For": f"9.9.9.{i}"}))

    r = cliente("/usuarios", headers=_desde("1.1.1.1", **{"X-Forwarded-For": "8.8.8.8"}))

    assert r.status_code == 429


def test_the_window_slides_and_the_client_can_come_back(cliente, reloj):
    for _ in range(lp.MAXIMO_GENERAL + 1):
        cliente("/usuarios", headers=_desde("1.1.1.1"))

    reloj.ahora += lp.VENTANA_S + 1

    assert cliente("/usuarios", headers=_desde("1.1.1.1")).status_code != 429


def test_ai_routes_have_a_much_lower_limit(cliente):
    for _ in range(lp.MAXIMO_IA):
        cliente("/generar-cv", headers=_desde("3.3.3.3"), post=True)

    assert cliente("/generar-cv", headers=_desde("3.3.3.3"), post=True).status_code == 429
    assert lp.MAXIMO_IA < lp.MAXIMO_GENERAL


def test_a_valid_machine_key_is_never_limited(cliente):
    for _ in range(lp.MAXIMO_GENERAL + 5):
        r = cliente("/usuarios", headers=_desde("4.4.4.4", **{"X-Clave-Maquina": CLAVE}))
        assert r.status_code != 429


def test_a_wrong_machine_key_is_limited_like_anyone_else(cliente):
    for _ in range(lp.MAXIMO_GENERAL + 1):
        r = cliente("/usuarios", headers=_desde("5.5.5.5", **{"X-Clave-Maquina": "mala"}))

    assert r.status_code == 429


def test_health_is_never_limited(cliente):
    """Render's health check and the keep-alive ping hit it constantly."""
    for _ in range(lp.MAXIMO_GENERAL + 5):
        assert cliente("/health", headers=_desde("6.6.6.6")).status_code != 429


# ── Security headers ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("ruta", ["/health", "/usuarios", "/no-existe"])
def test_every_response_carries_the_security_headers(cliente, ruta):
    r = cliente(ruta, headers=_desde("7.7.7.7"))

    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    assert "max-age=" in r.headers["Strict-Transport-Security"]
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]


def test_json_responses_get_the_strictest_csp(cliente):
    r = cliente("/health", headers=_desde("7.7.7.7"))

    assert "default-src 'none'" in r.headers["Content-Security-Policy"]


def test_the_landing_page_keeps_its_inline_style_working(cliente):
    """inicio.html has an inline <style>: default-src 'none' would leave it unstyled."""
    r = cliente("/", headers=_desde("7.7.7.7"))

    assert "default-src 'none'" not in r.headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]


def test_rotating_forged_client_ips_still_hit_a_global_ceiling_on_ai_routes(cliente):
    """If someone reached Render without Cloudflare, they could forge a new CF-Connecting-IP per
    request. The per-IP limit cannot stop that; a ceiling for ALL clients together on the
    routes that spend money can."""
    for i in range(lp.MAXIMO_IA_GLOBAL):
        cliente("/generar-cv", headers=_desde(f"10.0.{i // 250}.{i % 250}"), post=True)

    r = cliente("/generar-cv", headers=_desde("10.9.9.9"), post=True)

    assert r.status_code == 429
    assert lp.MAXIMO_IA < lp.MAXIMO_IA_GLOBAL


# ── A 429 the panel can read ──────────────────────────────────────────────────
# The browser hides any cross-origin response without Access-Control-Allow-Origin, so a 429
# without it reaches the panel as a bare network error instead of "too many requests".
PANEL = "https://panel.example"


def _hasta_el_429(cliente, origen):
    respuesta = None
    for _ in range(lp.MAXIMO_GENERAL + 1):
        respuesta = cliente("/yo", headers=_desde("203.0.113.7", Origin=origen))
    assert respuesta.status_code == 429
    return respuesta


def test_a_429_to_the_panel_carries_its_cors_headers(cliente, monkeypatch):
    monkeypatch.setattr(srv, "ORIGENES_PERMITIDOS", [PANEL])

    respuesta = _hasta_el_429(cliente, PANEL)

    assert respuesta.headers.get("Access-Control-Allow-Origin") == PANEL
    assert "Origin" in respuesta.headers.get("Vary", "")
    assert respuesta.headers.get("X-Content-Type-Options") == "nosniff"


def test_a_429_to_an_unknown_origin_gets_no_cors_headers(cliente, monkeypatch):
    monkeypatch.setattr(srv, "ORIGENES_PERMITIDOS", [PANEL])

    respuesta = _hasta_el_429(cliente, "https://otra-web.example")

    assert "Access-Control-Allow-Origin" not in respuesta.headers
