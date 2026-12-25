"""F1-6b (6b.3, R23): with `FUENTE_DATOS=postgres` the API never writes to Notion. Every write route
runs against a Notion that explodes, including `/crear-oferta`, which now goes through the port."""
import uuid

import pytest
import requests
from fastapi.testclient import TestClient
from sqlalchemy import text

import api
import embeddings
import notion
import server
from repositorio_candidaturas import RepositorioCandidaturas
from test_migracion_0001 import _usuario, c, motor  # noqa: F401
from test_rutas_maquina import CLAVE, bd  # noqa: F401


@pytest.fixture
def llamadas_notion(monkeypatch):
    hechas = []

    def _explota(*a, **kw):
        hechas.append(a[0] if a else kw.get("url"))
        raise AssertionError("called Notion")

    for metodo in ("get", "post", "patch", "put", "delete", "request"):
        monkeypatch.setattr(requests, metodo, _explota)
    return hechas


@pytest.fixture
def cliente(monkeypatch, llamadas_notion):
    monkeypatch.setattr(server, "CLAVE_MAQUINA", CLAVE["X-Clave-Maquina"])
    monkeypatch.setenv("FUENTE_DATOS", "postgres")
    monkeypatch.setattr(embeddings, "embeddings", lambda textos: [[1.0] + [0.0] * 767 for _ in textos])
    return TestClient(api.app)


def _cuenta(c, email):  # noqa: F811
    uid = _usuario(c)
    c.execute(text("INSERT INTO usuario_emails (email, usuario_id, principal) VALUES (:e, :u, true)"),
              {"e": email, "u": uid})
    return RepositorioCandidaturas(c, uid)


def _crear(cliente, **campos):
    return cliente.post("/crear-oferta", headers=CLAVE, json={
        "empresa": "Acme", "puesto": "Dev", "link": f"https://acme.test/{uuid.uuid4().hex}", **campos})


@pytest.mark.bd
def test_creating_an_offer_writes_her_row_in_postgres_and_nothing_in_notion(cliente, bd, llamadas_notion):
    ada, otra = _cuenta(bd, "ada@x.test"), _cuenta(bd, "bea@x.test")
    r = _crear(cliente, email="ada@x.test")
    assert r.status_code == 200 and r.json()["ok"]
    [fila] = ada.listar()
    assert (r.json()["id"], fila["empresa"]) == (fila["id"], "Acme")
    assert otra.listar() == [] and llamadas_notion == []


@pytest.mark.bd
@pytest.mark.parametrize("email", ["", "nadie@x.test"])
def test_without_a_known_owner_nothing_is_created(cliente, bd, email):
    antes = bd.execute(text("SELECT count(*) FROM ofertas")).scalar_one()
    assert _crear(cliente, email=email).status_code == 422
    assert bd.execute(text("SELECT count(*) FROM ofertas")).scalar_one() == antes


@pytest.mark.bd
def test_the_whole_life_of_an_offer_never_reaches_notion(cliente, bd, llamadas_notion):
    ada = _cuenta(bd, "ada@x.test")
    id_opaco = _crear(cliente, email="ada@x.test").json()["id"]
    bd.execute(text("UPDATE ofertas SET contacto_email = 'rrhh@acme.test' WHERE empresa = 'Acme'"))
    base = f"/maquina/ofertas/{id_opaco}"
    pasos = [cliente.get("/maquina/salud", headers=CLAVE),
             cliente.get("/maquina/usuarias/activas", headers=CLAVE),
             cliente.post(base + "/acciones/aprobar", headers=CLAVE),
             cliente.put(base + "/documentos", headers=CLAVE, json={"carta": "Hola", "link_cv": "https://cv.test/1"}),
             cliente.get(base, headers=CLAVE),
             cliente.post(base + "/acciones/bloquear-envio", headers=CLAVE),
             cliente.get("/maquina/ofertas?estado=Aprobado", headers=CLAVE)]
    assert [p.status_code for p in pasos] == [200, 200, 200, 204, 200, 200, 200]
    assert ada.leer(id_opaco)["estado"] == "Enviado a empresa" and llamadas_notion == []


def test_with_notion_the_response_of_crear_oferta_is_unchanged(cliente, monkeypatch):
    """n8n-facing shape and behaviour while FUENTE_DATOS is unset."""
    monkeypatch.delenv("FUENTE_DATOS")
    creadas = []
    monkeypatch.setattr(server, "perfil_de", lambda email: {"notion_id": "n1"})
    monkeypatch.setattr(server, "crear_oferta_en_notion",
                        lambda oferta, idioma, duena: creadas.append((oferta["empresa"], duena)) or {"id": "p1"})
    r = _crear(cliente, email="ada@x.test")
    assert (r.status_code, set(r.json())) == (200, {"ok", "notion_page_id", "idioma"})
    assert r.json()["notion_page_id"] == "p1" and creadas == [("Acme", "n1")]
