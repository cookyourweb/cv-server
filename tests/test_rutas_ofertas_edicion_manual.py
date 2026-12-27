"""What the system fills in by itself she can also edit by hand (F1-8c, D34)."""
import uuid
from datetime import date

import pytest
from sqlalchemy import text

from errores import CVError
from repositorio_candidaturas import RepositorioCandidaturas
from rutas_ofertas import _registro as a_registro
from rutas_ofertas import _validar
from test_autenticacion import par_a  # noqa: F401
from test_migracion_0001 import c, motor  # noqa: F401
from test_rutas_ofertas import _cuenta, bd, cliente, dos  # noqa: F401
from test_rutas_ofertas_editar import _foto, _patch, _registro
from test_rutas_ofertas_estado_manual import _deshacer, _empezar, _fila, _hoy

SUYA = "2026-12-20"  # a day she types, never today in these tests


# --- validation (no database) -------------------------------------------------------------

@pytest.mark.parametrize("campo, enviado, guardado", [
    ("fechaEnvio", " 2026-12-20 ", "2026-12-20"), ("fechaEnvio", None, ""), ("fechaEnvio", "", ""),
    ("fechaEntrevista", None, ""), ("seguimiento", None, ""), ("fechaPublicacion", None, ""),
    ("encaje", 25, 25), ("encaje", -13, -13), ("encaje", 0, 0), ("encaje", None, None),
    ("encaje", 2000, 2000), ("encaje", -2000, -2000),
    ("avisos", [" salario_bajo ", "ojo", "ojo"], ["salario_bajo", "ojo"]), ("avisos", [], []),
    ("avisos", None, []), ("idioma", "es", "es"), ("idioma", "en", "en"), ("idioma", "", ""),
    ("fuente", " Referido ", "Referido"),
])
def test_an_accepted_value(campo, enviado, guardado):
    assert _validar({campo: enviado}) == {campo: guardado}


@pytest.mark.parametrize("campo, valor", [
    ("fechaEnvio", "ayer"), ("fechaEnvio", "2026-02-30"), ("fechaEnvio", "2026-12-20T10:00:00"),
    ("fechaEnvio", "20-12-2026"), ("fechaEnvio", "20261220"), ("fechaEnvio", 20261220), ("fechaEnvio", False),
    ("encaje", True), ("encaje", 1.5), ("encaje", "25"), ("encaje", ""), ("encaje", 2001), ("encaje", -2001),
    ("avisos", "ojo"), ("avisos", [1]), ("avisos", [" "]), ("avisos", ["x" * 201]),
    ("avisos", [str(i) for i in range(51)]),
    ("idioma", "fr"), ("idioma", None), ("fuente", None), ("notas", None),
])
def test_a_rejected_value_is_400(campo, valor):
    with pytest.raises(CVError) as error:
        _validar({campo: valor})
    assert error.value.status == 400


@pytest.mark.parametrize("campo", ["id", "creada", "usuario_id", "oferta_id", "intento_envio",
                                   "actualizado_en", "url_normalizada", "eventos", "_fecha_envio",
                                   "_historial_estado", "correcciones"])
def test_what_only_the_system_writes_is_not_editable(campo):
    with pytest.raises(CVError):
        _validar({campo: "2026-01-01"})


@pytest.mark.parametrize("correcciones, mostrada", [
    ({}, "2026-10-03"), ({"_fecha_envio": SUYA}, SUYA), ({"_fecha_envio": None}, "2026-10-03"),
])
def test_the_date_she_typed_is_shown_over_the_send_event(correcciones, mostrada):
    fila = {"fecha_envio": date(2026, 10, 1), "enviado_empresa": date(2026, 10, 3), "correcciones": correcciones}
    assert a_registro(fila)["fechaEnvio"] == mostrada


def test_a_score_of_zero_is_shown_and_empty_warnings_are_not():
    assert a_registro({"encaje": 0, "avisos": [], "verificada": False}) == {"encaje": 0}


# --- send date -----------------------------------------------------------------------------

def _eventos(bd, cuenta):
    return bd.execute(text("SELECT to_jsonb(e) FROM eventos e WHERE usuario_id = :u ORDER BY 1"),
                      {"u": cuenta["uid"]}).scalars().all()


@pytest.mark.bd
def test_her_send_date_is_shown_and_the_event_is_not_touched(cliente, dos, bd):
    antes = _eventos(bd, dos["a"])  # the fixture row already reached the company on 2026-10-03
    r = _patch(cliente, dos["a"], {"fechaEnvio": SUYA})
    assert (r.status_code, r.json()) == (200, {"ok": True, "campos": ["fechaEnvio"]})
    assert _registro(cliente, dos["a"])["fechaEnvio"] == SUYA
    assert (_fila(bd, dos["a"])["envio"], _eventos(bd, dos["a"])) == (SUYA, antes)


@pytest.mark.bd
def test_clearing_it_goes_back_to_the_automatic_one(cliente, dos, bd):
    antes = _eventos(bd, dos["a"])
    _patch(cliente, dos["a"], {"fechaEnvio": SUYA})
    assert _patch(cliente, dos["a"], {"fechaEnvio": None}).status_code == 200
    assert _registro(cliente, dos["a"])["fechaEnvio"] == "2026-10-03"  # the event still says so
    assert (_fila(bd, dos["a"])["envio"], _eventos(bd, dos["a"])) == (None, antes)
    bd.execute(text("DELETE FROM eventos WHERE usuario_id = :u"), {"u": dos["a"]["uid"]})
    assert "fechaEnvio" not in _registro(cliente, dos["a"])


@pytest.mark.bd
def test_it_can_be_typed_on_a_row_without_an_application(cliente, dos, bd):
    bd.execute(text("DELETE FROM candidaturas WHERE usuario_id = :u"), {"u": dos["a"]["uid"]})
    assert _patch(cliente, dos["a"], {"fechaEnvio": SUYA}).status_code == 200
    assert _registro(cliente, dos["a"])["fechaEnvio"] == SUYA


@pytest.mark.bd
def test_a_bad_send_date_writes_nothing(cliente, dos, bd):
    antes = _foto(bd, dos["a"]["uid"])
    assert _patch(cliente, dos["a"], {"notas": "no", "fechaEnvio": "mañana"}).status_code == 400
    assert _foto(bd, dos["a"]["uid"]) == antes


@pytest.mark.parametrize("cuando", ["same_patch", "same_patch_date_first", "later_patch", "before"])
@pytest.mark.parametrize("a", ["Enviado", "Enviado a empresa"])
@pytest.mark.bd
def test_a_send_date_she_typed_survives_the_undo(cliente, dos, bd, a, cuando):
    _empezar(bd, dos["a"], "En proceso")
    estado, fecha = {"estado": a}, {"fechaEnvio": SUYA}
    cuerpos = {"same_patch": [{**estado, **fecha}], "same_patch_date_first": [{**fecha, **estado}],
               "later_patch": [estado, fecha], "before": [fecha, estado]}[cuando]
    for cuerpo in cuerpos:
        assert _patch(cliente, dos["a"], cuerpo).status_code == 200
    assert _registro(cliente, dos["a"])["fechaEnvio"] == SUYA
    assert _deshacer(cliente, dos["a"]).status_code == 200
    fila = _fila(bd, dos["a"])
    # the date stays hers; the event the state change added goes with it
    assert (fila["estado"], fila["envio"], fila["enviado"]) == ("En proceso", SUYA, None)
    assert _registro(cliente, dos["a"])["fechaEnvio"] == SUYA


@pytest.mark.bd
def test_a_send_date_she_typed_survives_the_undo_also_when_it_is_today(cliente, dos, bd):
    _empezar(bd, dos["a"], "En proceso")
    _patch(cliente, dos["a"], {"estado": "Enviado"})
    _patch(cliente, dos["a"], {"fechaEnvio": _hoy(bd)})
    _deshacer(cliente, dos["a"])
    assert _fila(bd, dos["a"])["envio"] == _hoy(bd)


@pytest.mark.parametrize("a", ["Enviado", "Enviado a empresa"])
@pytest.mark.bd
def test_the_filled_send_date_is_still_removed_by_the_undo(cliente, dos, bd, a):
    _empezar(bd, dos["a"], "En proceso")
    _patch(cliente, dos["a"], {"estado": a})
    _patch(cliente, dos["a"], {"notas": "n", "encaje": 7})  # other edits do not make the date hers
    assert _deshacer(cliente, dos["a"]).status_code == 200
    fila = _fila(bd, dos["a"])
    assert (fila["envio"], fila["enviado"]) == (None, None)
    assert _registro(cliente, dos["a"])["encaje"] == 7  # what she typed is never undone


@pytest.mark.bd
def test_a_cleared_date_does_not_hide_the_one_a_later_state_fills(cliente, dos, bd):
    _empezar(bd, dos["a"], "En proceso")
    _patch(cliente, dos["a"], {"fechaEnvio": None})
    _patch(cliente, dos["a"], {"estado": "Enviado"})
    assert _registro(cliente, dos["a"])["fechaEnvio"] == _hoy(bd)


@pytest.mark.parametrize("fecha", [SUYA, None])
@pytest.mark.bd
def test_editing_the_date_does_not_allow_sending_it_again(cliente, dos, bd, fecha):
    _patch(cliente, dos["a"], {"fechaEnvio": fecha})
    assert _patch(cliente, dos["a"], {"estado": "En proceso"}).status_code == 409


@pytest.mark.bd
def test_the_deleted_list_shows_her_send_date(cliente, dos, bd):
    _patch(cliente, dos["a"], {"fechaEnvio": SUYA, "encaje": 3, "avisos": ["ojo"], "fuente": "Referido"})
    cliente.post("/candidaturas/eliminar", json={"ids": [dos["a"]["fila"]]}, headers=dos["a"]["auth"])
    registro = next(e["registro"] for e in cliente.get(
        "/candidaturas/eliminadas", headers=dos["a"]["auth"]).json() if e["registro"]["id"] == dos["a"]["fila"])
    assert [registro[k] for k in ("fechaEnvio", "encaje", "avisos", "fuente")] == [SUYA, 3, ["ojo"], "Referido"]


# --- score, warnings, language, source ------------------------------------------------------

def _catalogo(bd, cuenta):
    return bd.execute(text("SELECT o.idioma, o.fuente FROM ofertas o JOIN ofertas_usuaria ou "
                           "ON ou.oferta_id = o.id WHERE ou.id = :i"), {"i": cuenta["fila"]}).one()


@pytest.mark.bd
def test_the_score_warnings_language_and_source_are_hers_to_edit(cliente, dos, bd):
    bd.execute(text("UPDATE ofertas SET fuente = 'remotive'"))
    assert _registro(cliente, dos["a"])["fuente"] == "remotive"
    cambios = {"encaje": 0, "avisos": ["ojo"], "idioma": "es", "fuente": "Referido"}
    assert _patch(cliente, dos["a"], cambios).status_code == 200
    registro = _registro(cliente, dos["a"])
    assert {k: registro.get(k) for k in cambios} == cambios
    assert tuple(_catalogo(bd, dos["a"])) == ("en", "remotive")  # the shared offer is never touched
    otra = _registro(cliente, dos["b"])
    assert (otra["idioma"], otra["fuente"], "encaje" in otra, "avisos" in otra) == ("en", "remotive", False, False)


@pytest.mark.bd
def test_clearing_them(cliente, dos, bd):
    _patch(cliente, dos["a"], {"encaje": 9, "avisos": ["ojo"], "idioma": "es", "fuente": "x"})
    assert _patch(cliente, dos["a"], {"encaje": None, "avisos": [], "idioma": "", "fuente": ""}).status_code == 200
    assert not {"encaje", "avisos", "idioma", "fuente"} & set(_registro(cliente, dos["a"]))


@pytest.mark.bd
def test_a_score_typed_by_hand_is_not_scored_again_and_a_cleared_one_is(cliente, dos, bd):
    _empezar(bd, dos["a"], "Pendiente")
    repo = RepositorioCandidaturas(bd, dos["a"]["uid"])
    _patch(cliente, dos["a"], {"encaje": 500})
    assert repo.por_puntuar() == []
    _patch(cliente, dos["a"], {"encaje": None})
    assert [f["id"] for f in repo.por_puntuar()] == [dos["a"]["fila"]]


@pytest.mark.parametrize("cambios", [{"fechaEnvio": SUYA}, {"fechaEnvio": None}, {"encaje": 1},
                                     {"avisos": ["intrusa"]}, {"idioma": "es"}, {"fuente": "intrusa"}])
@pytest.mark.bd
def test_someone_elses_row_stays_the_same_404(cliente, dos, bd, cambios):
    antes = _foto(bd, dos["b"]["uid"])
    ajena = _patch(cliente, dos["a"], cambios, fila=dos["b"]["fila"])
    inexistente = _patch(cliente, dos["a"], cambios, fila=uuid.uuid4())
    assert (ajena.status_code, ajena.text) == (404, inexistente.text)
    assert _foto(bd, dos["b"]["uid"]) == antes
