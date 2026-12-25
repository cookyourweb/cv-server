"""F1-7 (D28): what n8n needs about the owner that it used to read from Notion.

`GET /maquina/ofertas/{id}` carries the account e-mail of the OWNER of that offer (n8n uses it as
`replyTo`), and a Notion offer without «Descripción» still generates from its «Notas».
"""
import contextlib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import api
import base_de_datos
import fuente_notion
import notion
import server
from notion_falso import NotionFalso, texto
from test_migracion_0001 import c, motor  # noqa: F401
from test_rutas_maquina import CLAVE, _oferta_lista, _rota

DUENA, OTRA = "d" * 32, "e" * 32


def _cliente(monkeypatch, fuente):
    monkeypatch.setattr(server, "CLAVE_MAQUINA", CLAVE["X-Clave-Maquina"])
    monkeypatch.setenv("FUENTE_DATOS", fuente)
    return TestClient(api.app)


@pytest.fixture
def falso(monkeypatch):
    return NotionFalso(monkeypatch)


def _leer(cliente, id_opaco):
    return cliente.get(f"/maquina/ofertas/{id_opaco}", headers=CLAVE)


@pytest.mark.parametrize("duena", [DUENA, OTRA])
def test_notion_reads_the_account_email_of_the_owner_of_that_page(monkeypatch, falso, duena):
    monkeypatch.setattr(base_de_datos, "transaccion", _rota(AssertionError("touched the database")))
    pagina = falso.nueva(duenas=(duena,))
    r = _leer(_cliente(monkeypatch, "notion"), pagina)
    assert r.status_code == 200
    assert r.json()["email_usuaria"] == falso.usuarias[duena]
    assert "email_usuaria" not in r.json()["oferta"] and falso.parches == []


def test_notion_page_without_owner_has_no_account_email(monkeypatch, falso):
    r = _leer(_cliente(monkeypatch, "notion"), falso.nueva(duenas=()))
    assert r.status_code == 200 and r.json()["email_usuaria"] is None


def test_notion_owner_page_that_cannot_be_read_is_a_generic_503(monkeypatch, falso):
    r = _leer(_cliente(monkeypatch, "notion"), falso.nueva(duenas=("f" * 32,)))
    assert r.status_code == 503 and "email_usuaria" not in r.text


@pytest.mark.bd
def test_postgres_reads_the_principal_mailbox_of_the_owner(monkeypatch, c):  # noqa: F811
    monkeypatch.setattr(base_de_datos, "transaccion", lambda: contextlib.nullcontext(c))
    cliente = _cliente(monkeypatch, "postgres")
    filas = [_oferta_lista(c), _oferta_lista(c)]
    for repo, fila in filas:
        principal = f"principal-{repo._u}@acme.test"
        for email, es_principal in (("alias-" + principal, False), (principal, True)):
            c.execute(text("INSERT INTO usuario_emails (email, usuario_id, principal) VALUES (:e, :u, :p)"),
                      {"e": email, "u": repo._u, "p": es_principal})
        assert _leer(cliente, fila).json()["email_usuaria"] == principal


@pytest.mark.parametrize("descripcion, esperada", [("La descripcion", "La descripcion"), ("", "Las notas")])
def test_generation_falls_back_to_the_notes_as_n8n_did(monkeypatch, falso, descripcion, esperada):
    pagina = falso.nueva(duenas=(DUENA,),
                         **{"Descripción": {"type": "rich_text", "rich_text": texto(descripcion)},
                            "Notas": {"type": "rich_text", "rich_text": texto("Las notas")}})
    email, oferta = fuente_notion.OfertasNotion().leer_por_id(pagina)
    assert (email, oferta["descripcion"]) == (falso.usuarias[DUENA], esperada)
