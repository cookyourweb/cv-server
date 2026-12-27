"""Panel write API, PATCH /candidaturas/{id} (F1-8b, R25/R36): whitelist, `correcciones`,
the transitions table for the state and owner isolation."""
import uuid

import pytest
from sqlalchemy import text

from test_autenticacion import par_a  # noqa: F401
from test_migracion_0001 import c, motor  # noqa: F401
from test_rutas_ofertas import PANEL, _cuenta, bd, cliente, dos  # noqa: F401


def _registro(cliente, cuenta):
    [registro] = cliente.get("/candidaturas", headers=cuenta["auth"]).json()
    return registro


def _foto(c, uid):
    """Everything stored for one user, to prove that nothing changed."""
    return [c.execute(text(f"SELECT to_jsonb(t) FROM {tabla} t WHERE usuario_id = :u ORDER BY 1"), {"u": uid}).scalars().all()
            for tabla in ("ofertas_usuaria", "candidaturas", "documentos", "eventos")]


def _patch(cliente, cuenta, cambios, fila=None):
    return cliente.patch(f"/candidaturas/{fila or cuenta['fila']}", json=cambios, headers=cuenta["auth"])


def _poner_estado(c, fila, estado):
    c.execute(text("UPDATE ofertas_usuaria SET estado = :e, intento_envio = NULL WHERE id = :i"),
              {"e": estado, "i": fila})


def test_without_a_token_it_is_401(cliente):
    assert cliente.patch(f"/candidaturas/{uuid.uuid4()}", json={"notas": "x"}).status_code == 401


def test_the_panel_origin_may_patch(cliente):
    r = cliente.options("/candidaturas/abc", headers={"Origin": PANEL, "Access-Control-Request-Method": "PATCH"})
    assert "PATCH" in r.headers["Access-Control-Allow-Methods"].split(", ")


@pytest.mark.bd
def test_catalogue_fields_go_to_correcciones_and_the_catalogue_is_untouched(cliente, dos, bd):
    cambios = {"empresa": "Acme SL", "puesto": "Lead", "enlace": "https://otra.test/x", "modalidad": "Hibrido",
               "ubicacion": "", "salario": "60k", "fechaPublicacion": "2026-09-15", "tipoContrato": "Temporal",
               "descripcion": "Otra", "nombreContacto": "Ana", "emailEmpresa": "ana@acme.test",
               "telefonoContacto": "700"}
    r = _patch(cliente, dos["a"], cambios)
    assert (r.status_code, r.json()) == (200, {"ok": True, "campos": sorted(cambios)})
    registro = _registro(cliente, dos["a"])
    assert {k: registro.get(k) for k in cambios} == {**cambios, "ubicacion": None}
    guardadas = bd.execute(text("SELECT correcciones FROM ofertas_usuaria WHERE id = :i"),
                           {"i": dos["a"]["fila"]}).scalar_one()
    assert guardadas["salario_publicado"] == "60k" and guardadas["url"] == "https://otra.test/x"
    otra = _registro(cliente, dos["b"])  # same catalogue offer
    assert (otra["empresa"], otra["puesto"], otra["ubicacion"]) == ("Acme", "Dev", "Madrid")


@pytest.mark.bd
def test_a_second_edit_keeps_the_earlier_corrections(cliente, dos):
    _patch(cliente, dos["a"], {"puesto": "Lead"})
    _patch(cliente, dos["a"], {"salario": "60k"})
    registro = _registro(cliente, dos["a"])
    assert (registro["puesto"], registro["salario"]) == ("Lead", "60k")


@pytest.mark.bd
def test_personal_application_and_document_fields_are_saved(cliente, dos, bd):
    cambios = {"notas": "nueva", "fase": "Final", "seguimiento": "2026-11-01", "fechaEntrevista": "2026-11-02",
               "formatoTecnico": "Live", "palabrasClave": "python", "verificada": False, "prep": "https://prep.test",
               "viaEnvio": "LinkedIn", "modoContratacion": "Autonoma", "emailEnviado": "rrhh@acme.test",
               "cvUsado": "otro nombre", "carta": "Hola", "avisoAutonoma": False}
    assert _patch(cliente, dos["a"], cambios).status_code == 200
    registro = _registro(cliente, dos["a"])
    assert {k: registro.get(k) for k in cambios} == {**cambios, "verificada": None, "avisoAutonoma": None}
    assert registro["cv"] == "https://cv.test/a"  # renaming the CV keeps its link
    assert bd.execute(text("SELECT correcciones FROM ofertas_usuaria WHERE id = :i"),
                      {"i": dos["a"]["fila"]}).scalar_one() == {}


@pytest.mark.bd
def test_an_empty_value_clears_it(cliente, dos):
    assert _patch(cliente, dos["a"], {"notas": "  ", "cv": "", "viaEnvio": "", "seguimiento": ""}).status_code == 200
    registro = _registro(cliente, dos["a"])
    assert not {"notas", "cv", "viaEnvio", "seguimiento"} & set(registro)
    assert registro["cvUsado"] == "cv-a"


@pytest.mark.bd
def test_documents_can_be_added_to_a_row_without_an_application(cliente, dos, bd):
    bd.execute(text("DELETE FROM candidaturas WHERE usuario_id = :u"), {"u": dos["a"]["uid"]})
    assert _patch(cliente, dos["a"], {"cv": "https://cv.test/nuevo"}).status_code == 200
    assert _registro(cliente, dos["a"])["cv"] == "https://cv.test/nuevo"


@pytest.mark.parametrize("cambios", [
    {}, {"fechaEnvio": "2026-01-01"}, {"idioma": "es"}, {"usuario_id": "x"}, {"correcciones": "x"},
    {"notas": "ok", "intento_envio": "x"}, {"empresa": " "}, {"modalidad": "Luna"}, {"seguimiento": "mañana"},
    {"fechaPublicacion": "2026-02-30"}, {"emailEmpresa": "no-es-email"}, {"cv": "javascript:alert(1)"},
    {"enlace": "ftp://x"}, {"verificada": "si"}, {"notas": True}, {"notas": None}, {"notas": "x" * 20001},
    {"estado": False},
])
@pytest.mark.bd
def test_anything_outside_the_whitelist_or_malformed_is_400_and_writes_nothing(cliente, dos, bd, cambios):
    antes = _foto(bd, dos["a"]["uid"])
    r = _patch(cliente, dos["a"], cambios)
    assert r.status_code == 400 and r.json()["ok"] is False
    assert _foto(bd, dos["a"]["uid"]) == antes


@pytest.mark.parametrize("desde, pedido", [("Pendiente", "En proceso"), ("Aprobado", "En proceso"),
                                           ("Pendiente", "Descartado")])
@pytest.mark.bd
def test_a_state_change_allowed_by_the_transitions_table(cliente, dos, bd, desde, pedido):
    _poner_estado(bd, dos["a"]["fila"], desde)
    assert _patch(cliente, dos["a"], {"estado": pedido}).status_code == 200
    assert _registro(cliente, dos["a"])["estado"] == pedido


@pytest.mark.parametrize("desde, pedido", [
    ("Descartado", "Pendiente"), ("En proceso", "Descartado"), ("En proceso", "Enviado a empresa"),
    ("Enviado a empresa", "En proceso"), ("Pendiente", "Entrevista"), ("Pendiente", "Inventado")])
@pytest.mark.bd
def test_any_other_state_change_is_409_and_writes_nothing(cliente, dos, bd, desde, pedido):
    _poner_estado(bd, dos["a"]["fila"], desde)
    antes = _foto(bd, dos["a"]["uid"])
    r = _patch(cliente, dos["a"], {"estado": pedido, "notas": "no debe guardarse"})
    assert (r.status_code, r.json()["estado_actual"]) == (409, desde)
    assert _foto(bd, dos["a"]["uid"]) == antes


@pytest.mark.bd
def test_the_current_state_is_not_a_change(cliente, dos):
    assert _patch(cliente, dos["a"], {"estado": "Enviado a empresa", "notas": "n"}).status_code == 200
    assert _registro(cliente, dos["a"])["notas"] == "n"


@pytest.mark.parametrize("cambios", [{"notas": "intrusa"}, {"puesto": "intrusa"}, {"carta": "intrusa"},
                                     {"viaEnvio": "intrusa"}, {"estado": "Descartado"}])
@pytest.mark.bd
def test_someone_elses_id_is_the_same_404_as_a_missing_one(cliente, dos, bd, cambios):
    _poner_estado(bd, dos["b"]["fila"], "Pendiente")
    antes = _foto(bd, dos["b"]["uid"])
    ajena = _patch(cliente, dos["a"], cambios, fila=dos["b"]["fila"])
    inexistente = _patch(cliente, dos["a"], cambios, fila=uuid.uuid4())
    malformada = _patch(cliente, dos["a"], cambios, fila="0" * 8)
    assert {(r.status_code, r.text) for r in (ajena, inexistente, malformada)} == {(404, ajena.text)}
    assert _foto(bd, dos["b"]["uid"]) == antes


@pytest.mark.bd
def test_the_panel_way_of_saying_unknown_modality_clears_it(cliente, dos):
    assert _patch(cliente, dos["a"], {"modalidad": "Sin confirmar"}).status_code == 200
    assert "modalidad" not in _registro(cliente, dos["a"])
