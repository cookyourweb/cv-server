"""F1-5c: `/resumen-pendientes` reads the live store, one user at a time (R17, R21)."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import api
import notion_resumen
from test_busqueda_catalogo import _crear, _oferta
from test_fuente_datos import CLAVE, _cuenta, sin_notion  # noqa: F401
from test_migracion_0001 import c, motor  # noqa: F401
from usuarias import BaseDeDatosNoDisponible


@pytest.fixture
def bd(c, monkeypatch, sin_notion):  # noqa: F811
    monkeypatch.setattr("base_de_datos.transaccion", lambda: __import__("contextlib").nullcontext(c))
    monkeypatch.setattr("embeddings.embeddings", lambda textos: [[1.0] + [0.0] * 767 for _ in textos])
    monkeypatch.setattr(notion_resumen, "listar_ofertas_pendientes", lambda: pytest.fail("Notion was read"))
    return c


def _pedir(**params):
    return TestClient(api.app, raise_server_exceptions=False).get("/resumen-pendientes", headers=CLAVE, params=params)


@pytest.mark.bd
def test_the_summary_holds_only_the_pending_offers_of_the_mailbox_asked(bd):
    (a, _, alias_a), (b, _, _) = _cuenta(bd), _cuenta(bd)
    _crear(a, _oferta(empresa="DeAna", salario="50k"))
    descartada = _crear(a, _oferta(empresa="Descartada"))[0]
    _crear(b, _oferta(empresa="DeBea"))
    bd.execute(text("UPDATE ofertas_usuaria SET estado = 'Descartado' WHERE id = :i"), {"i": descartada})
    cuerpo = _pedir(email=alias_a).json()
    assert (cuerpo["total"], cuerpo["incompletas"]) == (1, 0)
    assert "DeAna" in cuerpo["markdown"] and "salario: 50k" in cuerpo["markdown"]
    assert "DeBea" not in cuerpo["markdown"] and "Descartada" not in cuerpo["markdown"]


@pytest.mark.bd
def test_her_corrections_are_what_the_summary_shows(bd):
    a, email, _ = _cuenta(bd)
    fila = _crear(a, _oferta())[0]
    bd.execute(text("UPDATE ofertas_usuaria SET correcciones = CAST(:c AS jsonb) WHERE id = :i"),
               {"c": '{"empresa": "Corregida"}', "i": fila})
    assert "Corregida" in _pedir(email=email).json()["markdown"]


@pytest.mark.bd
def test_without_a_mailbox_it_answers_only_while_there_is_one_account(bd):
    bd.execute(text("DELETE FROM usuario_emails"))
    a = _cuenta(bd)[0]
    _crear(a, _oferta(empresa="Unica"))
    assert "Unica" in _pedir().json()["markdown"]
    _cuenta(bd)
    r = _pedir()
    assert r.status_code == 422 and "Unica" not in r.text


@pytest.mark.bd
def test_an_unknown_mailbox_is_not_found(bd):
    assert _pedir(email="nadie@ejemplo.es").status_code == 404


def test_a_database_failure_is_a_generic_503(monkeypatch, sin_notion):  # noqa: F811
    def cae():
        raise BaseDeDatosNoDisponible()
    monkeypatch.setattr("base_de_datos.transaccion", cae)
    r = _pedir(email="a@ejemplo.es")
    assert r.status_code == 503 and "Notion" not in r.text


def test_on_notion_the_mailbox_changes_nothing(monkeypatch):
    monkeypatch.delenv("FUENTE_DATOS", raising=False)
    monkeypatch.setattr("server.CLAVE_MAQUINA", CLAVE["X-Clave-Maquina"])
    monkeypatch.setattr(notion_resumen, "listar_ofertas_pendientes",
                        lambda: [{"empresa": "DeNotion", "puesto": "Dev"}])
    assert "DeNotion" in _pedir(email="cualquiera@ejemplo.es").json()["markdown"]
