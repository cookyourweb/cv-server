"""States set and undone by hand from the panel (F1-8c, D33). They only record: no send lock,
no e-mail, no generation."""
import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import text

import transiciones
from scripts.migrar_notion import ESTADOS
from test_autenticacion import par_a  # noqa: F401
from test_migracion_0001 import c, motor  # noqa: F401
from test_rutas_ofertas import _cuenta, bd, cliente, dos  # noqa: F401
from test_rutas_ofertas_editar import _foto, _patch, _poner_estado, _registro


def _deshacer(cliente, cuenta, fila=None):
    return cliente.post(f"/candidaturas/{fila or cuenta['fila']}/deshacer-estado", headers=cuenta["auth"])


def _fila(bd, cuenta):
    return bd.execute(text(
        "SELECT ou.estado, ou.intento_envio, ou.fecha_entrevista::text AS entrevista, ca.fecha_envio::text AS envio, "
        "(SELECT array_agg(e.fecha::text) FROM eventos e WHERE e.candidatura_id = ca.id "
        " AND e.tipo = 'enviado_empresa') AS enviado, ou.correcciones->'_historial_estado' AS historial "
        "FROM ofertas_usuaria ou LEFT JOIN candidaturas ca ON ca.oferta_usuaria_id = ou.id WHERE ou.id = :i"),
        {"i": cuenta["fila"]}).mappings().one()


def _empezar(bd, cuenta, estado):
    """A row in `estado` that never reached the company and has no dates."""
    _poner_estado(bd, cuenta["fila"], estado)
    bd.execute(text("DELETE FROM eventos WHERE usuario_id = :u"), {"u": cuenta["uid"]})
    bd.execute(text("UPDATE candidaturas SET fecha_envio = NULL WHERE usuario_id = :u"), {"u": cuenta["uid"]})
    bd.execute(text("UPDATE ofertas_usuaria SET fecha_entrevista = NULL WHERE id = :i"), {"i": cuenta["fila"]})


def _hoy(bd):
    return bd.execute(text("SELECT ((now() AT TIME ZONE 'Europe/Madrid')::date)::text")).scalar_one()


def test_the_manual_states_are_the_real_ones_except_the_one_the_cron_picks_up():
    assert set(transiciones.ESTADOS_MANUALES) == set(ESTADOS) - {"Aprobado"}


def test_undo_without_a_token_is_401(cliente):
    assert cliente.post(f"/candidaturas/{uuid.uuid4()}/deshacer-estado").status_code == 401


@pytest.mark.parametrize("a", transiciones.ESTADOS_MANUALES)
@pytest.mark.bd
def test_each_manual_state_is_recorded_and_can_be_undone(cliente, dos, bd, a):
    desde = "Entrevista" if a != "Entrevista" else "Rechazado"
    _empezar(bd, dos["a"], desde)
    assert _patch(cliente, dos["a"], {"estado": a}).status_code == 200
    fila = _fila(bd, dos["a"])
    assert (fila["estado"], fila["intento_envio"]) == (a, None)  # never takes the send lock
    assert [(h["de"], h["a"]) for h in fila["historial"]] == [(desde, a)]
    r = _deshacer(cliente, dos["a"])
    if a in ("Pendiente", "En proceso", "Descartado", "Caducada"):
        assert (r.status_code, r.json()) == (200, {"ok": True, "estado": desde})
    fila = _fila(bd, dos["a"])
    assert (fila["estado"], fila["envio"], fila["enviado"], fila["entrevista"]) == (desde, None, None, None)
    assert fila["historial"][0]["deshecho"] is True  # kept for the record


@pytest.mark.parametrize("a, campo", [("Enviado", "envio"), ("Enviado a empresa", "enviado"),
                                      ("Entrevista", "entrevista")])
@pytest.mark.bd
def test_the_date_of_the_state_is_filled(cliente, dos, bd, a, campo):
    _empezar(bd, dos["a"], "En proceso")
    bd.execute(text("DELETE FROM candidaturas WHERE usuario_id = :u"), {"u": dos["a"]["uid"]})
    assert _patch(cliente, dos["a"], {"estado": a}).status_code == 200
    assert _fila(bd, dos["a"])[campo] == ([_hoy(bd)] if campo == "enviado" else _hoy(bd))


@pytest.mark.bd
def test_a_date_already_there_is_kept_also_by_the_undo(cliente, dos, bd):
    antes = _fila(bd, dos["a"])  # the fixture row already reached the company
    bd.execute(text("UPDATE ofertas_usuaria SET fecha_entrevista = '2026-01-05' WHERE id = :i"),
               {"i": dos["a"]["fila"]})
    for estado in ("Entrevista", "Enviado a empresa"):
        _patch(cliente, dos["a"], {"estado": estado})
    _deshacer(cliente, dos["a"])
    _deshacer(cliente, dos["a"])
    fila = _fila(bd, dos["a"])
    assert (fila["entrevista"], fila["envio"], fila["enviado"]) == ("2026-01-05", antes["envio"], antes["enviado"])
    assert fila["enviado"]


@pytest.mark.bd
def test_an_interview_date_typed_afterwards_survives_the_undo(cliente, dos, bd):
    _empezar(bd, dos["a"], "En proceso")
    _patch(cliente, dos["a"], {"estado": "Entrevista"})
    _patch(cliente, dos["a"], {"fechaEntrevista": "2027-01-15"})
    assert _deshacer(cliente, dos["a"]).status_code == 200
    assert _fila(bd, dos["a"])["entrevista"] == "2027-01-15"


@pytest.mark.parametrize("claves", [("estado", "fechaEntrevista"), ("fechaEntrevista", "estado")])
@pytest.mark.bd
def test_her_interview_date_wins_over_today_in_the_same_patch(cliente, dos, bd, claves):
    _empezar(bd, dos["a"], "En proceso")
    suya = (date.fromisoformat(_hoy(bd)) + timedelta(days=10)).isoformat()
    cuerpo = {"estado": "Entrevista", "fechaEntrevista": suya}
    assert _patch(cliente, dos["a"], {k: cuerpo[k] for k in claves}).status_code == 200
    assert _fila(bd, dos["a"])["entrevista"] == suya
    assert _deshacer(cliente, dos["a"]).status_code == 200
    fila = _fila(bd, dos["a"])
    assert (fila["estado"], fila["entrevista"]) == ("En proceso", suya)


@pytest.mark.parametrize("en_el_mismo", [True, False], ids=["same_patch", "later_patch"])
@pytest.mark.bd
def test_an_interview_date_she_typed_survives_the_undo_also_when_it_is_today(cliente, dos, bd, en_el_mismo):
    _empezar(bd, dos["a"], "En proceso")
    fecha = {"fechaEntrevista": _hoy(bd)}
    _patch(cliente, dos["a"], {"estado": "Entrevista", **(fecha if en_el_mismo else {})})
    if not en_el_mismo:
        _patch(cliente, dos["a"], fecha)
    assert _deshacer(cliente, dos["a"]).status_code == 200
    assert _fila(bd, dos["a"])["entrevista"] == fecha["fechaEntrevista"]


@pytest.mark.bd
def test_editing_the_interview_date_alone_is_not_a_state_change(cliente, dos, bd):
    _empezar(bd, dos["a"], "En proceso")
    _patch(cliente, dos["a"], {"estado": "Entrevista"})
    antes = _fila(bd, dos["a"])
    assert _patch(cliente, dos["a"], {"fechaEntrevista": "2027-02-01"}).status_code == 200
    fila = _fila(bd, dos["a"])
    assert (fila["estado"], fila["entrevista"]) == ("Entrevista", "2027-02-01")
    assert [(h["de"], h["a"]) for h in fila["historial"]] == [(h["de"], h["a"]) for h in antes["historial"]]


@pytest.mark.parametrize("a", ["Enviado", "Enviado a empresa"])
@pytest.mark.bd
def test_the_send_date_cannot_be_typed_so_the_undo_only_removes_the_filled_one(cliente, dos, bd, a):
    """D33: `fechaEnvio` is not editable (it is also how the send event is shown), so no send date is hers."""
    _empezar(bd, dos["a"], "En proceso")
    suya = {"fechaEnvio": _hoy(bd)}
    antes = _foto(bd, dos["a"]["uid"])
    assert _patch(cliente, dos["a"], {"estado": a, **suya}).status_code == 400  # same PATCH
    assert _foto(bd, dos["a"]["uid"]) == antes
    assert _patch(cliente, dos["a"], {"estado": a}).status_code == 200
    assert _registro(cliente, dos["a"])["fechaEnvio"] == suya["fechaEnvio"]  # filled by the change
    assert _patch(cliente, dos["a"], suya).status_code == 400  # later PATCH
    assert _deshacer(cliente, dos["a"]).status_code == 200
    fila = _fila(bd, dos["a"])
    assert (fila["estado"], fila["envio"], fila["enviado"]) == ("En proceso", None, None)


@pytest.mark.bd
def test_undo_walks_back_one_change_at_a_time_also_after_a_panel_action(cliente, dos, bd):
    _empezar(bd, dos["a"], "Pendiente")
    _patch(cliente, dos["a"], {"estado": "Descartado"})  # the `descartar` action
    _patch(cliente, dos["a"], {"estado": "Caducada"})
    assert [_deshacer(cliente, dos["a"]).json()["estado"] for _ in range(2)] == ["Descartado", "Pendiente"]
    assert _deshacer(cliente, dos["a"]).status_code == 409  # nothing left


@pytest.mark.bd
def test_undo_does_not_step_over_a_later_machine_change(cliente, dos, bd):
    _empezar(bd, dos["a"], "Rechazado")
    _patch(cliente, dos["a"], {"estado": "Pendiente"})
    _poner_estado(bd, dos["a"]["fila"], "En proceso")  # someone else moved it
    antes = _foto(bd, dos["a"]["uid"])
    r = _deshacer(cliente, dos["a"])
    assert (r.status_code, r.json()["estado_actual"]) == (409, "En proceso")
    assert _foto(bd, dos["a"]["uid"]) == antes


@pytest.mark.parametrize("estado", ["Enviado a empresa", "Rechazado"])
@pytest.mark.parametrize("a", ["Pendiente", "En proceso"])
@pytest.mark.bd
def test_what_reached_the_company_cannot_be_reopened_to_be_sent_again(cliente, dos, bd, estado, a):
    _poner_estado(bd, dos["a"]["fila"], estado)  # the fixture keeps its `enviado_empresa` event
    antes = _foto(bd, dos["a"]["uid"])
    r = _patch(cliente, dos["a"], {"estado": a})
    assert (r.status_code, r.json()["estado_actual"]) == (409, estado)
    assert _foto(bd, dos["a"]["uid"]) == antes


@pytest.mark.bd
def test_undo_does_not_reopen_it_either(cliente, dos, bd):
    _empezar(bd, dos["a"], "En proceso")
    _patch(cliente, dos["a"], {"estado": "Rechazado"})
    bd.execute(text("INSERT INTO eventos (usuario_id, candidatura_id, tipo, fecha) SELECT usuario_id, id, "
                    "'enviado_empresa', '2026-02-02' FROM candidaturas WHERE usuario_id = :u"),
               {"u": dos["a"]["uid"]})
    assert _deshacer(cliente, dos["a"]).status_code == 409
    assert _fila(bd, dos["a"])["estado"] == "Rechazado"


@pytest.mark.bd
def test_someone_elses_row_cannot_be_undone_and_is_the_same_404(cliente, dos, bd):
    _empezar(bd, dos["b"], "Pendiente")
    _patch(cliente, dos["b"], {"estado": "Caducada"})
    antes = _foto(bd, dos["b"]["uid"])
    respuestas = [_deshacer(cliente, dos["a"], fila) for fila in (dos["b"]["fila"], uuid.uuid4(), "0" * 8)]
    assert {(r.status_code, r.text) for r in respuestas} == {(404, respuestas[0].text)}
    assert _foto(bd, dos["b"]["uid"]) == antes
