"""Panel write API, delete and restore (F1-8b, R25): footprint, nothing lost, owner isolation."""
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from rutas_ofertas import _eliminada
from test_autenticacion import par_a  # noqa: F401
from test_migracion_0001 import c, motor  # noqa: F401
from test_rutas_ofertas import bd, cliente, dos  # noqa: F401
from test_rutas_ofertas_editar import _foto

RUTAS = ("/candidaturas/eliminar", "/candidaturas/restaurar")


def _post(cliente, accion, cuenta, *ids):
    return cliente.post(f"/candidaturas/{accion}", json={"ids": [str(i) for i in ids]}, headers=cuenta["auth"])


def _huellas(c, uid):
    return c.execute(text("SELECT url_normalizada FROM huellas_eliminadas WHERE usuario_id = :u ORDER BY 1"),
                     {"u": uid}).scalars().all()


def _sin_borradas(cliente, cuenta):
    return [e["registro"]["id"] for e in cliente.get("/candidaturas/eliminadas", headers=cuenta["auth"]).json()]


def _pagina(c, cuenta, pagina="a" * 32):
    """The link of an old Notion page to her row, as the copy left it."""
    c.execute(text("INSERT INTO ofertas_notion (notion_page_id, usuario_id, oferta_usuaria_id) VALUES (:p, :u, :f)"),
              {"p": pagina, "u": cuenta["uid"], "f": cuenta["fila"]})


def _enlace(c, pagina="a" * 32):
    return c.execute(text("SELECT oferta_usuaria_id::text FROM ofertas_notion WHERE notion_page_id = :p"),
                     {"p": pagina}).scalar_one()


@pytest.mark.parametrize("ruta", RUTAS)
def test_without_a_token_it_is_401(cliente, ruta):
    assert cliente.post(ruta, json={"ids": [str(uuid.uuid4())]}).status_code == 401


@pytest.mark.parametrize("cuerpo", [{}, {"ids": []}, {"ids": "x"}, {"ids": [1]}, {"ids": ["x"] * 501}])
@pytest.mark.parametrize("ruta", RUTAS)
def test_a_malformed_body_is_rejected(cliente, ruta, cuerpo, dos):
    assert cliente.post(ruta, json=cuerpo, headers=dos["a"]["auth"]).status_code == 422


@pytest.mark.bd
def test_delete_leaves_a_footprint_and_removes_only_her_row(cliente, dos, bd):
    antes_b, huellas = _foto(bd, dos["b"]["uid"]), _huellas(bd, dos["a"]["uid"])
    r = _post(cliente, "eliminar", dos["a"], dos["a"]["fila"])
    assert (r.status_code, r.json()) == (200, {"hechas": [dos["a"]["fila"]], "fallidas": []})
    assert cliente.get("/candidaturas", headers=dos["a"]["auth"]).json() == []
    assert len(_huellas(bd, dos["a"]["uid"])) == len(huellas) + 1
    assert dos["a"]["fila"] in _sin_borradas(cliente, dos["a"])
    assert _foto(bd, dos["b"]["uid"]) == antes_b


@pytest.mark.bd
def test_restore_brings_back_the_row_with_its_application_documents_and_events(cliente, dos, bd):
    _pagina(bd, dos["a"])
    antes = _foto(bd, dos["a"]["uid"])
    huellas = _huellas(bd, dos["a"]["uid"])
    _post(cliente, "eliminar", dos["a"], dos["a"]["fila"])
    r = _post(cliente, "restaurar", dos["a"], dos["a"]["fila"])
    assert (r.status_code, r.json()) == (200, {"hechas": [dos["a"]["fila"]], "fallidas": []})
    assert _foto(bd, dos["a"]["uid"]) == antes
    assert _huellas(bd, dos["a"]["uid"]) == huellas
    assert _enlace(bd) == dos["a"]["fila"]  # the old e-mail buttons work again


@pytest.mark.bd
def test_restoring_a_row_without_application_creates_none(cliente, dos, bd):
    _post(cliente, "restaurar", dos["a"], dos["a"]["borrada"])
    filas, candidaturas, documentos, _ = _foto(bd, dos["a"]["uid"])
    assert (len(filas), len(candidaturas), len(documentos)) == (2, 1, 2)


@pytest.mark.parametrize("accion, cual", [("eliminar", "fila"), ("restaurar", "borrada")])
@pytest.mark.bd
def test_someone_elses_id_is_the_same_404_as_a_missing_one(cliente, dos, bd, accion, cual):
    antes, huellas = _foto(bd, dos["b"]["uid"]), _huellas(bd, dos["b"]["uid"])
    ajena = _post(cliente, accion, dos["a"], dos["b"][cual])
    otra = uuid.uuid4()
    inexistente = _post(cliente, accion, dos["a"], otra)
    assert ajena.status_code == inexistente.status_code == 404
    assert ajena.text.replace(dos["b"][cual], "ID") == inexistente.text.replace(str(otra), "ID")
    assert (_foto(bd, dos["b"]["uid"]), _huellas(bd, dos["b"]["uid"])) == (antes, huellas)


@pytest.mark.bd
def test_in_a_batch_only_hers_are_done_and_the_rest_are_reported(cliente, dos):
    r = _post(cliente, "eliminar", dos["a"], dos["a"]["fila"], dos["b"]["fila"])
    assert (r.status_code, r.json()) == (207, {"hechas": [dos["a"]["fila"]],
                                              "fallidas": [{"id": dos["b"]["fila"], "error": 404}]})


@pytest.mark.bd
def test_a_footprint_imported_from_notion_cannot_be_restored_and_stays(cliente, dos, bd):
    bd.execute(text("INSERT INTO huellas_eliminadas (usuario_id, url_normalizada, copia) "
                    "VALUES (:u, 'vieja.test/x', '{\"id\": \"viejo\", \"empresa\": \"Vieja\"}')"), {"u": dos["a"]["uid"]})
    assert _post(cliente, "restaurar", dos["a"], "viejo").status_code == 404
    assert "vieja.test/x" in _huellas(bd, dos["a"]["uid"])


@pytest.mark.bd
def test_the_deleted_list_shows_the_record_as_it_was(cliente, dos):
    """The panel puts this record back in the table on restore: nothing may be missing."""
    [antes] = cliente.get("/candidaturas", headers=dos["a"]["auth"]).json()
    _post(cliente, "eliminar", dos["a"], dos["a"]["fila"])
    registros = [e["registro"] for e in cliente.get("/candidaturas/eliminadas", headers=dos["a"]["auth"]).json()]
    assert antes in registros


@pytest.mark.parametrize("copia", [
    {"id": "1", "oferta_id": "2", "creado_en": "2026-12-27T11:44:08.28595+00:00"},  # a row, as jsonb writes it
    {"id": "1", "creada": "2026-12-27T11:44:08.28595Z"},  # a panel record imported from Notion
], ids=["deleted here", "imported"])
def test_the_deleted_record_writes_the_creation_time_like_the_list(copia):
    """Postgres JSON drops the trailing zeros of the microseconds; the live list does not."""
    cuando = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
    assert _eliminada({"copia": copia, "eliminada_en": cuando})["registro"]["creada"] == \
        "2026-12-27T11:44:08.285950+00:00"


@pytest.mark.bd
def test_the_creation_time_is_the_same_before_and_after_deleting(cliente, dos, bd):
    bd.execute(text("UPDATE ofertas_usuaria SET creado_en = '2026-12-27T11:44:08.285950+00:00' WHERE id = :i"),
               {"i": dos["a"]["fila"]})
    [antes] = cliente.get("/candidaturas", headers=dos["a"]["auth"]).json()
    _post(cliente, "eliminar", dos["a"], dos["a"]["fila"])
    borradas = cliente.get("/candidaturas/eliminadas", headers=dos["a"]["auth"]).json()
    [despues] = [e["registro"] for e in borradas if e["registro"]["id"] == dos["a"]["fila"]]
    assert despues["creada"] == antes["creada"]
