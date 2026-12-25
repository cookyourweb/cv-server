"""Machine API (F1-6a): key only, id resolution, named actions, deep health. R20/R22/R36/R37/R39."""
import contextlib
import uuid

import pytest
import requests
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

import api
import base_de_datos
import notion
import server
from test_acciones_oferta import _oferta_lista
from test_migracion_0001 import c, motor  # noqa: F401
from test_repositorio_candidaturas import _volcado
from test_transiciones import ACCIONES, ESTADOS, PERMITIDAS

CLAVE = {"X-Clave-Maquina": "clave-de-prueba"}
INTENTO = "00000000-0000-4000-8000-000000000001"
ID = "0" * 32
RUTAS = (("GET", "/maquina/salud"), ("GET", f"/maquina/ofertas/{ID}"),
         ("POST", f"/maquina/ofertas/{ID}/acciones/aprobar"))
CAIDO = {"ok": False, "error": "servicio no disponible"}
SECRETO = "postgresql://user:password@host"


@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setattr(server, "CLAVE_MAQUINA", CLAVE["X-Clave-Maquina"])
    monkeypatch.setenv("FUENTE_DATOS", "postgres")
    return TestClient(api.app)


def _rota(error=None):
    def _transaccion():
        raise error or OperationalError("SELECT secret", {}, Exception(SECRETO))
    return _transaccion


@pytest.fixture
def bd(c, monkeypatch):  # noqa: F811
    monkeypatch.setattr(base_de_datos, "transaccion", lambda: contextlib.nullcontext(c))
    return c


def _enlazar(c, repo, fila, pagina=None, ambigua=False):  # noqa: F811
    pagina = pagina or uuid.uuid4().hex
    c.execute(text("INSERT INTO ofertas_notion (notion_page_id, usuario_id, oferta_usuaria_id, ambigua) "
                   "VALUES (:p, :u, :f, :a)"),
              {"p": pagina, "u": repo and repo._u, "f": fila, "a": ambigua})
    return pagina


def _accion(cliente, id_opaco, accion, **kw):
    return cliente.post(f"/maquina/ofertas/{id_opaco}/acciones/{accion}", headers=CLAVE, **kw)


@pytest.mark.parametrize("cabeceras", [{}, {"X-Clave-Maquina": "otra"}, {"Authorization": "Bearer jwt.de.google"},
                                       {"Authorization": "Bearer mcp_at_token"}])
@pytest.mark.parametrize("metodo, ruta", RUTAS)
def test_only_the_machine_key_opens_these_routes(cliente, monkeypatch, metodo, ruta, cabeceras):
    monkeypatch.setattr(base_de_datos, "transaccion", _rota(AssertionError("touched the database")))
    assert cliente.request(metodo, ruta, headers=cabeceras).status_code == 401


# --- the table through the API (R36) -----------------------------------------------------------

@pytest.mark.bd
@pytest.mark.parametrize("estado", ESTADOS)
@pytest.mark.parametrize("accion", ACCIONES)
def test_each_action_on_each_state_is_200_or_409(cliente, bd, accion, estado):
    repo, fila = _oferta_lista(bd)
    bd.execute(text("UPDATE ofertas_usuaria SET estado = :e, intento_envio = :t WHERE usuario_id = :u AND id = :i"),
               {"e": estado, "t": INTENTO if estado == "Enviado a empresa" else None, "u": repo._u, "i": fila})
    cuerpo = {"intento": INTENTO} if accion == "revertir-envio" else None
    r = _accion(cliente, fila, accion, json=cuerpo)
    destino = PERMITIDAS.get((accion, estado))
    if destino is None:
        assert r.status_code == 409
        assert (r.json()["cambiado"], r.json()["estado_actual"], r.json()["motivo"]) == (False, estado, "estado")
        assert repo.leer(fila)["estado"] == estado
    else:
        assert r.status_code == 200 and r.json()["cambiado"]
        assert r.json()["oferta"]["estado"] == repo.leer(fila)["estado"] == destino


@pytest.mark.bd
def test_the_send_lock_returns_the_attempt_and_only_it_reverts(cliente, bd):
    repo, fila = _oferta_lista(bd)
    hecho = _accion(cliente, fila, "bloquear-envio").json()
    assert hecho["intento"] == repo.leer(fila)["intento_envio"]
    assert _accion(cliente, fila, "bloquear-envio").status_code == 409
    assert _accion(cliente, fila, "revertir-envio", json={"intento": INTENTO}).status_code == 409
    assert repo.leer(fila)["estado"] == "Enviado a empresa"
    assert _accion(cliente, fila, "revertir-envio", json={"intento": hecho["intento"]}).status_code == 200
    assert (repo.leer(fila)["estado"], repo.leer(fila)["intento_envio"]) == ("En proceso", None)


@pytest.mark.bd
def test_a_missing_precondition_is_409_with_the_reason(cliente, bd):
    repo, fila = _oferta_lista(bd, carta="")
    r = _accion(cliente, fila, "bloquear-envio")
    assert r.status_code == 409 and "carta" in r.json()["motivo"]
    assert repo.leer(fila)["estado"] == "En proceso"


@pytest.mark.bd
@pytest.mark.parametrize("accion, cuerpo", [("Descartado", None), ("aprobar", {"estado": "Enviado"}),
                                            ("revertir-envio", None), ("revertir-envio", {})])
def test_a_free_state_or_a_bad_request_is_rejected_without_changes(cliente, bd, accion, cuerpo):
    repo, fila = _oferta_lista(bd)
    assert _accion(cliente, fila, accion, json=cuerpo).status_code == 422
    assert repo.leer(fila)["estado"] == "En proceso"


# --- ids (R20, R22) ----------------------------------------------------------------------------

@pytest.mark.bd
@pytest.mark.parametrize("forma", [str, lambda p: str(uuid.UUID(p)), str.upper])
def test_an_old_notion_id_reaches_the_row_of_its_owner(cliente, bd, forma):
    repo, fila = _oferta_lista(bd)
    otra, otra_fila = _oferta_lista(bd)
    pagina = _enlazar(bd, repo, fila)
    r = cliente.get(f"/maquina/ofertas/{forma(pagina)}", headers=CLAVE)
    assert r.status_code == 200 and r.json()["oferta"]["id"] == fila
    assert _accion(cliente, forma(pagina), "bloquear-envio").status_code == 200
    assert (repo.leer(fila)["estado"], otra.leer(otra_fila)["estado"]) == ("Enviado a empresa", "En proceso")


@pytest.mark.bd
def test_missing_deleted_and_malformed_ids_give_the_same_404(cliente, bd):
    repo, _ = _oferta_lista(bd)
    lapida = _enlazar(bd, None, None)
    ids = (lapida, uuid.uuid4().hex, str(uuid.uuid4()), "no-es-un-id")
    respuestas = [cliente.get(f"/maquina/ofertas/{i}", headers=CLAVE) for i in ids]
    respuestas += [_accion(cliente, i, "aprobar") for i in ids]
    assert {(r.status_code, r.text) for r in respuestas} == {(404, respuestas[0].text)}


@pytest.mark.bd
def test_an_ambiguous_page_is_409_and_nothing_is_written(cliente, bd):
    repo, fila = _oferta_lista(bd)
    pagina = _enlazar(bd, None, None, ambigua=True)
    antes = _volcado(bd, repo._u)
    for r in (cliente.get(f"/maquina/ofertas/{pagina}", headers=CLAVE), _accion(cliente, pagina, "bloquear-envio")):
        assert r.status_code == 409 and r.json()["motivo"] == "ambigua"
    assert _volcado(bd, repo._u) == antes


# --- confirmation page (R20) -------------------------------------------------------------------

@pytest.mark.bd
def test_reading_changes_nothing_and_says_whether_it_can_be_sent(cliente, bd):
    repo, fila = _oferta_lista(bd)
    antes = _volcado(bd, repo._u)
    primera, segunda = (cliente.get(f"/maquina/ofertas/{fila}", headers=CLAVE).json() for _ in range(2))
    assert primera == segunda and _volcado(bd, repo._u) == antes
    assert (primera["puede_enviar"], primera["motivo"]) == (True, None)
    oferta = primera["oferta"]
    assert (oferta["estado"], oferta["emailEmpresa"], oferta["carta"], oferta["cv"]) == (
        "En proceso", "rrhh@acme.test", "Hola", "https://cv.test/1")


@pytest.mark.bd
@pytest.mark.parametrize("cambio, motivo", [({"email": None}, "falta un email de empresa valido"),
                                            ({}, "estado")])
def test_reading_explains_why_it_cannot_be_sent(cliente, bd, cambio, motivo):
    repo, fila = _oferta_lista(bd, **cambio)
    if motivo == "estado":
        repo.aplicar_accion(fila, "bloquear-envio")
    r = cliente.get(f"/maquina/ofertas/{fila}", headers=CLAVE).json()
    assert (r["puede_enviar"], r["motivo"]) == (False, motivo)


@pytest.mark.bd
def test_the_same_link_twice_does_not_repeat_the_effect(cliente, bd):
    repo, fila = _oferta_lista(bd)
    pagina = _enlazar(bd, repo, fila)
    assert [_accion(cliente, pagina, "bloquear-envio").status_code for _ in range(2)] == [200, 409]


# --- failures and health (D17, R39) ------------------------------------------------------------

@pytest.mark.parametrize("error", [None, RuntimeError(SECRETO)])
@pytest.mark.parametrize("metodo, ruta", RUTAS)
def test_a_failure_is_a_generic_503(cliente, monkeypatch, metodo, ruta, error):
    monkeypatch.setattr(base_de_datos, "transaccion", _rota(error))
    r = cliente.request(metodo, ruta, headers=CLAVE)
    assert r.status_code == 503
    assert {k: v for k, v in r.json().items() if k != "fuente_datos"} == CAIDO
    assert "password" not in r.text


@pytest.mark.bd
def test_health_touches_postgres_and_never_notion(cliente, bd, monkeypatch):
    monkeypatch.setattr(notion.requests, "post", _rota(AssertionError("called Notion")))
    r = cliente.get("/maquina/salud", headers=CLAVE)
    assert (r.status_code, r.json()) == (200, {"ok": True, "fuente_datos": "postgres"})


@pytest.mark.parametrize("respuesta, status", [(200, 200), (401, 503), (None, 503)])
def test_health_with_notion_asks_notion_for_one_page(cliente, monkeypatch, respuesta, status):
    pedidas = []

    def _post(url, headers, json, timeout):
        pedidas.append((url, json))
        if respuesta is None:
            raise requests.ConnectionError("secret-token")
        r = requests.Response()
        r.status_code = respuesta
        return r

    monkeypatch.setenv("FUENTE_DATOS", "notion")
    monkeypatch.setattr(notion, "NOTION_TOKEN", "t")
    monkeypatch.setattr(notion, "NOTION_DB_OFERTAS", "a" * 32)
    monkeypatch.setattr(notion.requests, "post", _post)
    r = cliente.get("/maquina/salud", headers=CLAVE)
    assert (r.status_code, r.json()["fuente_datos"]) == (status, "notion")
    assert pedidas == [(f"https://api.notion.com/v1/databases/{'a' * 32}/query", {"page_size": 1})]


def test_the_source_is_read_on_every_call_and_an_unknown_one_fails(cliente, monkeypatch):
    monkeypatch.setenv("FUENTE_DATOS", "sqlite")
    r = cliente.get("/maquina/salud", headers=CLAVE)
    assert (r.status_code, r.json()) == (503, CAIDO)


@pytest.mark.parametrize("valor", ["notion", ""])
@pytest.mark.parametrize("metodo, ruta", RUTAS[1:])
def test_with_notion_live_it_refuses_instead_of_acting_on_the_copy(cliente, monkeypatch, metodo, ruta, valor):
    monkeypatch.setenv("FUENTE_DATOS", valor)
    monkeypatch.setattr(base_de_datos, "transaccion", _rota(AssertionError("touched the database")))
    r = cliente.request(metodo, ruta, headers=CLAVE)
    assert r.status_code == 501 and r.json()["ok"] is False
