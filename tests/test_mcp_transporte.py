"""Transporte `/mcp` (J3.6-J3.8, R15, R16, R26): ASGI real, token real de nuestra tabla, sin red ni modelo.

El generador es un doble que inserta una reserva REAL de cuota (como el nucleo) para poder contarlas.
"""
import json
import threading
import time
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import anyio
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from starlette.testclient import TestClient

from mcp_remoto import almacen, errores, espera, montaje
from mcp_remoto.herramientas import Quien
from mcp_remoto.servicios import construir_servicios
from mcp_remoto.transporte import Adaptador
from test_migracion_0001 import _usuario, motor  # noqa: F401

pytestmark = pytest.mark.bd

BASE = "https://cv.example"
RECURSO = f"{BASE}/mcp"
PRM = f"{BASE}/.well-known/oauth-protected-resource/mcp"
ENTORNO = {"MCP_REMOTO_ACTIVO": "1", "MCP_URL_PUBLICA": BASE, "DATABASE_URL": "postgresql://x",
           "GOOGLE_OAUTH_CLIENT_SECRET": "secreto-de-pruebas", "MCP_HUELLA_SECRETO": "huella-de-pruebas",
           "MCP_ESPERA_SEGUNDOS": "3"}
CABECERAS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "MCP-Protocol-Version": "2025-06-18"}
LINK = "https://drive.example/cv-1"


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def _sin_clientes(client_id):
    return None


class Generador:
    """Sustituye a `generar_cv_core`: reserva de verdad, espera si se le pide y devuelve el link."""

    def __init__(self, motor, uid):
        self.motor, self.uid = motor, uid
        self.llamadas, self.reservas, self.entradas = 0, 0, []
        self.bloqueado = threading.Event()   # si esta puesto, el trabajo espera a `soltar`
        self.soltar = threading.Event()
        self.error = None

    def __call__(self, entrada, al_reservar):
        self.llamadas += 1
        self.entradas.append(entrada)
        with self.motor.begin() as c:
            rid = c.execute(text(
                "INSERT INTO gastos_generacion (usuario_id, tipo, modelo, unidades, estado, coste_estimado) "
                "VALUES (:u, 'cv', 'm', 0.7, 'reservada', 0.01) RETURNING id"), {"u": self.uid}).scalar_one()
        self.reservas += 1
        al_reservar(rid)
        if self.bloqueado.is_set():
            assert self.soltar.wait(30), "el test no soltó el generador"
        if self.error:
            raise self.error
        return {"link": LINK, "idioma": entrada.idioma, "avisos": []}


@pytest.fixture
def mundo(motor):
    m = SimpleNamespace(motor=motor, entorno=dict(ENTORNO), email="ana@ejemplo.es", perfil=True)
    with motor.begin() as c:
        m.uid = _usuario(c)
    m.generador = Generador(motor, m.uid)
    m.cerrados = []
    m.email_de = lambda _usuario: m.email

    def notion(email):
        return {"id": "p"} if m.perfil else None

    def fabricar(entorno=None):
        servicios = construir_servicios(lambda: motor, entorno=entorno or m.entorno, generar=m.generador,
                                        buscar_en_notion=notion, email_de=lambda u: m.email_de(u),
                                        cerrar=lambda rid: m.cerrados.append(rid) or True)
        m.servicios = servicios
        return servicios

    def montar(entorno=None, buscar_cliente=None, **extra):
        app = FastAPI()

        @app.get("/propia")
        def propia():
            return {"ok": True}
        entorno = entorno or m.entorno
        montado = montaje.montar(app, entorno=entorno, motor=lambda: motor,
                                 buscar_cliente=buscar_cliente or _sin_clientes, autorizar=lambda i: True, resolver_usuario=lambda i: m.uid,
                                 verificar=lambda t: None, google_client_id="google-cliente",
                                 servicios=lambda: fabricar(entorno), **extra)
        return app, montado

    m.montar, m.fabricar = montar, fabricar
    m.token = lambda: _token(motor, m.uid)
    yield m
    with motor.begin() as c:
        c.execute(text("DELETE FROM usuarios WHERE id=:u"), {"u": m.uid})
        c.execute(text("DELETE FROM gastos_generacion WHERE usuario_id IS NULL AND modelo='m'"))


def _token(motor, uid, recurso=RECURSO):
    with motor.begin() as c:
        acceso, _ = almacen.crear_tokens(c, usuario_id=uid, client_id="cli", alcances=["cv"], recurso=recurso,
                                         familia_id=uuid.uuid4(), ahora=datetime.now(timezone.utc))
    return acceso.token


@pytest.fixture
def http(mundo):
    app, montado = mundo.montar()
    assert montado is True
    with TestClient(app, base_url=BASE, follow_redirects=False) as cliente:
        mundo.http = cliente
        yield cliente


def rpc(http, metodo, params=None, *, token=None, headers=None, ident=1):
    cab = {**CABECERAS, **({"Authorization": f"Bearer {token}"} if token else {}), **(headers or {})}
    return http.post("/mcp", headers=cab, content=json.dumps(
        {"jsonrpc": "2.0", "id": ident, "method": metodo, "params": params or {}}))


def mensajes(respuesta):
    """Mensajes JSON-RPC de una respuesta (SSE o JSON)."""
    if "text/event-stream" in respuesta.headers.get("content-type", ""):
        return [json.loads(l[5:]) for l in respuesta.text.splitlines() if l.startswith("data:")]
    return [respuesta.json()]


def resultado(respuesta):
    """El `result` final de la llamada."""
    finales = [x for x in mensajes(respuesta) if "result" in x or "error" in x]
    assert finales, respuesta.text
    return finales[-1]["result"]


def llamar(http, token, herramienta, argumentos=None, **extra):
    return rpc(http, "tools/call", {"name": herramienta, "arguments": argumentos or {}}, token=token, **extra)


def datos(r):
    """El contenido de texto de una herramienta, ya como JSON."""
    res = resultado(r)
    return json.loads(res["content"][0]["text"])


OFERTA = {"empresa": "NIQ", "puesto": "Backend", "descripcion": "Backend Python con FastAPI"}


# ---------------------------------------------------------------- J3.6 sin sesion y con token (R15, R3)

def test_without_a_token_mcp_answers_401_pointing_to_the_resource_metadata(http):
    r = rpc(http, "tools/list")
    assert r.status_code == 401
    assert f'resource_metadata="{PRM}"' in r.headers["www-authenticate"]


@pytest.mark.parametrize("token", ["cvmcp_at_" + "x" * 43, "no-es-nuestro", "eyJhbGciOiJSUzI1NiJ9.e30.firma"])
def test_a_foreign_or_unknown_token_is_401_with_the_same_pointer(http, token):
    r = rpc(http, "tools/list", token=token)
    assert r.status_code == 401
    assert f'resource_metadata="{PRM}"' in r.headers["www-authenticate"]


def test_a_token_for_another_audience_is_401(http, mundo):
    r = rpc(http, "tools/list", token=_token(mundo.motor, mundo.uid, recurso="https://otro.example/mcp"))
    assert r.status_code == 401


def test_the_transport_has_no_session(http, mundo):
    r = rpc(http, "tools/list", token=mundo.token())
    assert r.status_code == 200
    assert "mcp-session-id" not in {k.lower() for k in r.headers}


def test_the_tools_are_listed_with_annotations_and_the_cold_start_warning(http, mundo):
    herramientas = {t["name"]: t for t in resultado(rpc(http, "tools/list", token=mundo.token()))["tools"]}
    assert set(herramientas) == {"generar_cv", "consultar_cv"}
    generar, consultar = herramientas["generar_cv"], herramientas["consultar_cv"]
    for frase in ("50 s", "1-2 min", "consultar_cv", "no cobra dos veces"):
        assert frase in generar["description"]
    assert generar["annotations"]["readOnlyHint"] is False and generar["annotations"]["idempotentHint"] is True
    assert consultar["annotations"]["readOnlyHint"] is True
    assert set(generar["inputSchema"]["properties"]) == {"empresa", "puesto", "descripcion", "idioma"}
    assert set(generar["inputSchema"]["required"]) == {"empresa", "puesto", "descripcion"}
    assert "email" not in json.dumps(generar["inputSchema"])


# ---------------------------------------------------------------- J3.7 Origin y Host (R16)

def test_a_bad_origin_is_403_even_with_a_valid_token(http, mundo):
    r = rpc(http, "tools/list", token=mundo.token(), headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_no_origin_passes_with_a_valid_token(http, mundo):
    assert rpc(http, "tools/list", token=mundo.token()).status_code == 200


def test_an_origin_from_the_environment_list_passes(mundo):
    mundo.entorno["MCP_ORIGENES_PERMITIDOS"] = "https://claude.ai"
    app, _ = mundo.montar()
    with TestClient(app, base_url=BASE) as cliente:
        permitido = rpc(cliente, "tools/list", token=mundo.token(), headers={"Origin": "https://claude.ai"})
        ajeno = rpc(cliente, "tools/list", token=mundo.token(), headers={"Origin": "https://claude.ai.evil.example"})
    assert permitido.status_code == 200 and ajeno.status_code == 403


def test_a_host_that_is_not_listed_is_rejected_even_with_a_valid_token(http, mundo):
    r = rpc(http, "tools/list", token=mundo.token(), headers={"Host": "evil.example"})
    assert r.status_code == 421


def test_the_public_host_and_the_extra_hosts_are_accepted(mundo):
    mundo.entorno["MCP_HOSTS_PERMITIDOS"] = "alias.example"
    app, _ = mundo.montar()
    with TestClient(app, base_url=BASE) as cliente:
        assert rpc(cliente, "tools/list", token=mundo.token(), headers={"Host": "alias.example"}).status_code == 200
        assert rpc(cliente, "tools/list", token=mundo.token()).status_code == 200


# ---------------------------------------------------------------- las herramientas por el cable

def test_generar_cv_finishes_inside_the_wait_and_returns_the_link(http, mundo):
    r = llamar(http, mundo.token(), "generar_cv", OFERTA)
    assert resultado(r)["isError"] is False
    cuerpo = datos(r)
    assert cuerpo["estado"] == "hecho" and cuerpo["link"] == LINK and cuerpo["idioma"] == "es"


def test_an_email_argument_is_ignored_and_the_identity_comes_from_the_token(http, mundo):
    r = llamar(http, mundo.token(), "generar_cv", {**OFERTA, "email": "otra@ajena.es"})
    assert resultado(r)["isError"] is False and mundo.generador.llamadas == 1
    entrada = mundo.generador.entradas[0]
    assert entrada.email == "ana@ejemplo.es" and entrada.usuario_id == mundo.uid


def test_a_catalogue_error_comes_out_as_a_tool_error_with_its_exact_text(http, mundo):
    r = llamar(http, mundo.token(), "generar_cv", {**OFERTA, "idioma": "fr"})
    res = resultado(r)
    # El SDK 2.3.0 antepone «Error executing tool <nombre>: » a un ToolError; el texto del catalogo va ENTERO detras.
    assert res["isError"] is True and res["content"][0]["text"].endswith(str(errores.validacion("idioma")))
    assert mundo.generador.llamadas == 0


def test_a_strange_exception_does_not_leak_its_text(mundo):
    def email_roto(_u):
        raise RuntimeError("secreto-interno-xyz postgres://user:pass@host")
    mundo.email_de = email_roto
    app, _ = mundo.montar()
    with TestClient(app, base_url=BASE) as cliente:
        r = llamar(cliente, mundo.token(), "generar_cv", OFERTA)
    assert resultado(r)["isError"] is True
    assert resultado(r)["content"][0]["text"].endswith(errores.mensaje("interno"))
    assert "secreto-interno" not in r.text and "postgres://" not in r.text


def test_a_person_without_a_notion_profile_gets_the_catalogue_message_and_nothing_is_reserved(http, mundo):
    mundo.perfil = False
    res = resultado(llamar(http, mundo.token(), "generar_cv", OFERTA))
    assert res["isError"] is True
    assert mundo.generador.llamadas == 0


# ---------------------------------------------------------------- J3.8 espera hibrida (R26)

def test_a_slow_job_returns_en_curso_with_its_id_after_the_configured_wait(mundo):
    mundo.entorno["MCP_ESPERA_SEGUNDOS"] = "1"
    mundo.generador.bloqueado.set()
    app, _ = mundo.montar()
    with TestClient(app, base_url=BASE) as cliente:
        inicio = time.monotonic()
        r = llamar(cliente, mundo.token(), "generar_cv", OFERTA)
        espera_real = time.monotonic() - inicio
        mundo.generador.soltar.set()
    cuerpo = datos(r)
    assert cuerpo["estado"] == "en_curso" and cuerpo["trabajo_id"] and cuerpo["link"] is None
    assert 0.9 <= espera_real < 4          # respeta el tope configurado: ni de menos ni los 20 s por defecto


def test_progress_notifications_are_sent_while_waiting(mundo, monkeypatch):
    monkeypatch.setattr(espera, "CADA_PROGRESO", 0.3)
    monkeypatch.setattr(espera, "SONDEO", 0.1)
    mundo.entorno["MCP_ESPERA_SEGUNDOS"] = "1.5"
    mundo.generador.bloqueado.set()
    app, _ = mundo.montar()
    with TestClient(app, base_url=BASE) as cliente:
        r = rpc(cliente, "tools/call", {"name": "generar_cv", "arguments": OFERTA,
                                        "_meta": {"progressToken": "p-1"}}, token=mundo.token())
        mundo.generador.soltar.set()
    avisos = [x for x in mensajes(r) if x.get("method") == "notifications/progress"]
    assert len(avisos) >= 2
    assert all(a["params"]["progressToken"] == "p-1" for a in avisos)
    assert avisos[0]["params"]["progress"] < avisos[-1]["params"]["progress"]


def test_without_a_progress_token_no_notification_is_sent_and_the_call_still_works(mundo, monkeypatch):
    monkeypatch.setattr(espera, "CADA_PROGRESO", 0.2)
    monkeypatch.setattr(espera, "SONDEO", 0.1)
    mundo.entorno["MCP_ESPERA_SEGUNDOS"] = "0.8"
    mundo.generador.bloqueado.set()
    app, _ = mundo.montar()
    with TestClient(app, base_url=BASE) as cliente:
        r = llamar(cliente, mundo.token(), "generar_cv", OFERTA)
        mundo.generador.soltar.set()
    assert datos(r)["estado"] == "en_curso"
    assert [x for x in mensajes(r) if x.get("method") == "notifications/progress"] == []


def test_a_zero_wait_returns_en_curso_at_once(mundo):
    mundo.entorno["MCP_ESPERA_SEGUNDOS"] = "0"
    mundo.generador.bloqueado.set()
    app, _ = mundo.montar()
    with TestClient(app, base_url=BASE) as cliente:
        inicio = time.monotonic()
        r = llamar(cliente, mundo.token(), "generar_cv", OFERTA)
        rapido = time.monotonic() - inicio
        mundo.generador.soltar.set()
    assert datos(r)["estado"] == "en_curso" and rapido < 1.5


# ---------------------------------------------------------------- el cliente corta, el trabajo sigue (R25, D10)

@pytest.mark.anyio
async def test_cancelling_the_call_does_not_cancel_the_job_and_consultar_cv_finds_it_done(mundo):
    mundo.generador.bloqueado.set()
    servicios = mundo.fabricar()
    servicios.trabajos.arrancar()
    adaptador = Adaptador(servicios, espera=30, quien=lambda: Quien(mundo.uid, "cli"))
    try:
        with anyio.move_on_after(0.7) as alcance:
            await adaptador.generar_cv("NIQ", "Backend", "Backend Python con FastAPI")
        assert alcance.cancelled_caught                    # el "cliente" corto a mitad de la espera
        mundo.generador.soltar.set()
        for _ in range(100):
            lista = await adaptador.consultar_cv()
            if lista and lista[0]["estado"] == "hecho":
                break
            await anyio.sleep(0.1)
        assert lista[0]["estado"] == "hecho" and lista[0]["link"] == LINK
        assert mundo.generador.reservas == 1
    finally:
        mundo.generador.soltar.set()
        servicios.trabajos.parar()


# ---------------------------------------------------------------- flag apagado y ciclo de vida

def test_with_the_flag_off_mcp_does_not_exist_and_nothing_changes(mundo):
    app = FastAPI()
    antes = list(app.routes)
    entorno = {**mundo.entorno, "MCP_REMOTO_ACTIVO": "0"}
    assert montaje.montar(app, entorno=entorno, motor=lambda: mundo.motor, buscar_cliente=_sin_clientes,
                          autorizar=lambda i: True, resolver_usuario=lambda i: None, verificar=lambda t: None,
                          google_client_id="g", servicios=lambda: pytest.fail("no debe construirse")) is False
    assert list(app.routes) == antes
    with TestClient(app, base_url=BASE) as cliente:
        assert rpc(cliente, "tools/list", token="x").status_code == 404


def test_without_the_huella_secret_nothing_is_mounted_and_only_the_name_is_logged(mundo, caplog):
    entorno = {k: v for k, v in mundo.entorno.items() if k != "MCP_HUELLA_SECRETO"}
    app, montado = mundo.montar(entorno)
    assert montado is False
    assert "MCP_HUELLA_SECRETO" in caplog.text and "huella-de-pruebas" not in caplog.text
    with TestClient(app, base_url=BASE) as cliente:
        assert rpc(cliente, "tools/list", token="x").status_code == 404


def test_the_lifespan_starts_the_executor_at_startup_and_stops_it_at_shutdown(mundo):
    app, _ = mundo.montar()
    eventos = []
    trabajos = mundo.servicios.trabajos
    arrancar, parar = trabajos.arrancar, trabajos.parar
    trabajos.arrancar = lambda: eventos.append("arrancar") or arrancar()
    trabajos.parar = lambda: eventos.append("parar") or parar()
    with TestClient(app, base_url=BASE) as cliente:
        assert eventos == ["arrancar"]
        assert cliente.get("/propia").json() == {"ok": True}
    assert eventos == ["arrancar", "parar"]


def test_a_failing_sweep_at_startup_does_not_take_the_api_down(mundo):
    app, _ = mundo.montar()

    def revienta():
        raise RuntimeError("base caida")
    mundo.servicios.trabajos.arrancar = revienta
    with TestClient(app, base_url=BASE) as cliente:
        assert cliente.get("/propia").json() == {"ok": True}
        assert rpc(cliente, "tools/list", token=mundo.token()).status_code == 200


def test_our_own_routes_and_the_oauth_routes_keep_working_next_to_mcp(http):
    assert http.get("/propia").json() == {"ok": True}
    assert http.get("/.well-known/oauth-authorization-server").status_code == 200
    assert http.post("/register").status_code == 404
