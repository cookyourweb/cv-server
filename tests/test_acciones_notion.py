"""F1-6b (6a.6): the machine actions while Notion is the source, "read, then PATCH" (D14/D15/D26)."""
import contextlib
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
import requests
from fastapi.testclient import TestClient

import api
import base_de_datos
import server
from notion_falso import NotionFalso
from test_rutas_maquina import CAIDO, CLAVE, INTENTO, _accion, _rota
from test_transiciones import ACCIONES, ESTADOS, PERMITIDAS


@pytest.fixture(params=["notion", ""])
def cliente(monkeypatch, request):
    monkeypatch.setattr(server, "CLAVE_MAQUINA", CLAVE["X-Clave-Maquina"])
    monkeypatch.setenv("FUENTE_DATOS", request.param)
    monkeypatch.setattr(base_de_datos, "transaccion", _rota(AssertionError("touched the database")))
    return TestClient(api.app)


@pytest.fixture
def falso(monkeypatch):
    return NotionFalso(monkeypatch)


def _envio(falso, pagina):
    return (falso.props(pagina).get("Fecha Envio Empresa") or {}).get("date")


@pytest.mark.parametrize("estado", ESTADOS)
@pytest.mark.parametrize("accion", ACCIONES)
def test_each_action_on_each_state_is_200_or_409(cliente, falso, accion, estado):
    pagina = falso.nueva(estado=estado)
    cuerpo = {"intento": INTENTO} if accion == "revertir-envio" else None
    r = _accion(cliente, pagina, accion, json=cuerpo)
    destino = PERMITIDAS.get((accion, estado))
    if accion == "revertir-envio" and destino:  # allowed by state, but it is not the stored attempt
        assert (r.status_code, r.json()["motivo"]) == (409, "intento")
    elif destino is None:
        assert r.status_code == 409
        assert (r.json()["cambiado"], r.json()["estado_actual"], r.json()["motivo"]) == (False, estado, "estado")
    else:
        assert r.status_code == 200 and r.json()["cambiado"]
        assert r.json()["oferta"]["estado"] == falso.estado(pagina) == destino
        return
    assert falso.parches == [] and falso.estado(pagina) == estado


def test_the_send_lock_writes_the_day_and_only_its_attempt_reverts(cliente, falso):
    pagina, otra = falso.nueva(), falso.nueva()
    hecho = _accion(cliente, str(uuid.UUID(pagina)), "bloquear-envio").json()
    assert str(uuid.UUID(hecho["intento"])) == hecho["intento"]
    assert falso.estado(pagina) == "Enviado a empresa" and _envio(falso, pagina)["start"]
    assert _accion(cliente, pagina, "bloquear-envio").status_code == 409
    assert _accion(cliente, pagina, "revertir-envio", json={"intento": INTENTO}).status_code == 409
    assert falso.estado(pagina) == "Enviado a empresa"
    r = _accion(cliente, pagina, "revertir-envio", json={"intento": hecho["intento"]})
    assert r.status_code == 200 and (falso.estado(pagina), _envio(falso, pagina)) == ("En proceso", None)
    assert [p for p, _ in falso.parches] == [pagina, pagina] and falso.estado(otra) == "En proceso"


def test_the_attempt_of_one_offer_never_reverts_another(cliente, falso):
    una, otra = falso.nueva(), falso.nueva()
    intento = _accion(cliente, una, "bloquear-envio").json()["intento"]
    _accion(cliente, otra, "bloquear-envio")
    assert _accion(cliente, otra, "revertir-envio", json={"intento": intento}).status_code == 409
    assert falso.estado(otra) == "Enviado a empresa"


def test_two_clicks_at_once_lock_only_once(cliente, falso, monkeypatch):
    pagina = falso.nueva()
    juntas = threading.Barrier(2, timeout=0.5)

    def _a_la_vez(url, **kw):
        respuesta = falso._get(url, **kw)
        with contextlib.suppress(threading.BrokenBarrierError):
            juntas.wait()  # unserialised, both hold `En proceso` here before either writes
        return respuesta

    monkeypatch.setattr("notion.requests.get", _a_la_vez)
    with ThreadPoolExecutor(2) as pool:
        codigos = list(pool.map(lambda _: _accion(cliente, pagina, "bloquear-envio").status_code, range(2)))
    assert sorted(codigos) == [200, 409] and len(falso.parches) == 1


@pytest.mark.parametrize("falta, motivo", [({"email": None}, "email"), ({"carta": ""}, "carta"),
                                           ({"cv": None}, "CV"), ({"cv": "http://sin.tls"}, "CV")])
def test_a_missing_precondition_is_409_and_writes_nothing(cliente, falso, falta, motivo):
    pagina = falso.nueva(**falta)
    r = _accion(cliente, pagina, "bloquear-envio")
    assert r.status_code == 409 and motivo in r.json()["motivo"] and falso.parches == []


def test_reading_returns_the_panel_record_and_changes_nothing(cliente, falso):
    pagina = falso.nueva(**{"Nombre Contacto": {"type": "rich_text", "rich_text": [{"plain_text": "Grace"}]},
                            "Email Enviado": {"type": "email", "email": "ada@example.com"}})
    r = cliente.get(f"/maquina/ofertas/{pagina}", headers=CLAVE).json()
    assert (r["puede_enviar"], r["motivo"], falso.parches) == (True, None, [])
    assert {k: r["oferta"][k] for k in ("id", "empresa", "puesto", "estado", "emailEmpresa", "carta", "cv",
                                        "nombreContacto", "emailEnviado")} == {
        "id": pagina, "empresa": "Acme", "puesto": "Dev", "estado": "En proceso",
        "emailEmpresa": "rrhh@acme.test", "carta": "Hola", "cv": "https://cv.test/1",
        "nombreContacto": "Grace", "emailEnviado": "ada@example.com"}


def test_reading_says_why_it_cannot_be_sent(cliente, falso):
    pagina = falso.nueva(estado="Pendiente")
    r = cliente.get(f"/maquina/ofertas/{pagina}", headers=CLAVE).json()
    assert (r["puede_enviar"], r["motivo"]) == (False, "estado")


def test_missing_foreign_and_malformed_ids_give_the_same_404(cliente, falso):
    ajena = falso.nueva(base="c" * 32)  # a page of another database
    ids = (ajena, uuid.uuid4().hex, str(uuid.uuid4()), "no-es-un-id")
    respuestas = [cliente.get(f"/maquina/ofertas/{i}", headers=CLAVE) for i in ids]
    respuestas += [_accion(cliente, i, "aprobar") for i in ids]
    assert {(r.status_code, r.text) for r in respuestas} == {(404, respuestas[0].text)}
    assert falso.parches == []


def test_a_page_with_several_owners_is_409_and_nothing_is_written(cliente, falso):
    pagina = falso.nueva(duenas=("d" * 32, "e" * 32))
    for r in (cliente.get(f"/maquina/ofertas/{pagina}", headers=CLAVE), _accion(cliente, pagina, "bloquear-envio")):
        assert r.status_code == 409 and r.json()["motivo"] == "ambigua"
    assert falso.parches == []


def test_a_page_without_owner_can_still_be_acted_on(cliente, falso):
    """Old pages have no relation and today's buttons work on them (D26)."""
    pagina = falso.nueva(duenas=(), estado="Pendiente")
    assert _accion(cliente, pagina, "descartar").status_code == 200


@pytest.mark.parametrize("metodo", ["get", "patch"])
def test_a_notion_failure_is_a_generic_503(cliente, falso, monkeypatch, metodo):
    pagina = falso.nueva(estado="Pendiente")

    def _caido(*a, **kw):
        raise requests.ConnectionError("secret-token")

    monkeypatch.setattr(f"notion.requests.{metodo}", _caido)
    r = _accion(cliente, pagina, "aprobar")
    assert (r.status_code, r.json()) == (503, CAIDO)
