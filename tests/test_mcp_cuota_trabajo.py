"""R24, R31 (J2.2, J2.3): el trabajo guarda su reserva; si se interrumpe, las unidades vuelven.

Hermético: usa el libro en memoria de `test_cuota_devolucion`.
"""
from decimal import Decimal

import pytest

import base_de_datos
import cuota
import server as srv
from mcp_remoto.reserva_trabajo import ErrorDobleReserva, ReservaUnica
from test_cuota_devolucion import (DATOS, EMAIL, _drive_cae, _Libro, entorno, libro)  # noqa: F401


def _core(**extra):
    return srv.generar_cv_core(DATOS["email"], DATOS["empresa"], DATOS["puesto"],
                               DATOS["descripcion"], "es", **extra)


# --- J2.2: generar_cv_core entrega el id de la reserva ----------------------------------------------------
def test_the_core_hands_the_reservation_id_to_the_job(libro):
    visto = []
    resultado = _core(al_reservar=visto.append)
    assert resultado["ok"] is True
    assert visto == [1]


def test_the_core_reports_the_id_even_when_the_delivery_then_fails(libro, monkeypatch):
    _drive_cae(monkeypatch)
    visto = []
    with pytest.raises(srv.CVError):
        _core(al_reservar=visto.append)
    assert visto == [1]
    assert libro.estados() == ["fallida"]          # d4782c3 sigue devolviendo por su cuenta


def test_the_core_works_without_the_hook(libro):
    assert _core()["ok"] is True
    assert libro.estados() == ["completada"]


def test_a_user_not_subject_never_reports_a_reservation(monkeypatch):
    monkeypatch.setattr(cuota, "_usuaria_sujeta", lambda email: None)
    monkeypatch.setattr(srv, "call_llm_calidad",
                        lambda p, **kw: srv.call_llm_invitada(p))
    monkeypatch.setattr(base_de_datos, "transaccion", lambda: pytest.fail("no ledger"))
    visto = []
    assert _core(al_reservar=visto.append)["ok"] is True
    assert visto == []


def test_the_owner_legacy_route_still_works_without_the_hook(monkeypatch):
    monkeypatch.setattr(cuota, "_usuaria_sujeta", lambda email: None)
    monkeypatch.setattr(srv, "call_llm_calidad", lambda p, **kw: srv.call_llm_invitada(p))
    assert _core()["ok"] is True


def test_a_failing_hook_does_not_leave_a_charged_reservation(libro):
    def cae(_id):
        raise ValueError("no se pudo guardar el id")
    with pytest.raises(ValueError):
        _core(al_reservar=cae)
    assert libro.estados() == ["fallida"] and libro.unidades_usadas() == 0


# --- J2.2: a lo sumo una reserva por trabajo -------------------------------------------------------------------
def test_a_job_keeps_the_first_reservation_id():
    gancho = ReservaUnica()
    gancho("r-1")
    assert gancho.id == "r-1"


def test_a_job_that_already_has_a_reservation_refuses_a_second_one():
    gancho = ReservaUnica("r-1")
    with pytest.raises(ErrorDobleReserva):
        gancho("r-2")
    assert gancho.id == "r-1"


def test_a_second_call_on_a_fresh_hook_is_also_refused():
    gancho = ReservaUnica()
    gancho("r-1")
    with pytest.raises(ErrorDobleReserva):
        gancho("r-2")
    assert gancho.id == "r-1"


# --- J2.3: cuota.cerrar_interrumpida ---------------------------------------------------------------------------
def test_an_interrupted_job_with_an_open_reservation_closes_it_as_failed(libro):
    r = libro.reservar("u", "cv", 10, max_tokens=1, modelo="m")
    assert cuota.cerrar_interrumpida(r.id) is True
    assert libro.estados() == ["fallida"] and libro.unidades_usadas() == 0
    assert libro.gasto() == Decimal("0.2000")      # sin coste real: el estimado sigue contando en el tope


def test_an_interrupted_job_with_a_completed_row_gets_its_units_back_and_keeps_the_cost(libro):
    r = libro.reservar("u", "cv", 10, max_tokens=1, modelo="m")
    cuota.marcar_completada(r.id, Decimal("0.0150"), 1000, 500)
    assert cuota.cerrar_interrumpida(r.id) is True
    assert libro.estados() == ["fallida"] and libro.unidades_usadas() == 0
    assert libro.gasto() == Decimal("0.0150")


def test_closing_an_already_returned_reservation_is_harmless_and_reports_false(libro):
    r = libro.reservar("u", "cv", 10, max_tokens=1, modelo="m")
    assert cuota.cerrar_interrumpida(r.id) is True
    assert cuota.cerrar_interrumpida(r.id) is False
    assert libro.estados() == ["fallida"]


def test_a_job_without_reservation_closes_nothing(libro, monkeypatch):
    monkeypatch.setattr(base_de_datos, "transaccion", lambda: pytest.fail("no ledger"))
    assert cuota.cerrar_interrumpida(None) is False


def test_an_unknown_reservation_reports_false(libro):
    assert cuota.cerrar_interrumpida(999) is False


def test_a_database_error_is_not_hidden_so_nobody_says_not_charged_by_mistake(monkeypatch):
    from sqlalchemy.exc import OperationalError

    def cae():
        raise OperationalError("x", {}, Exception("bd caída"))
    monkeypatch.setattr(base_de_datos, "transaccion", cae)
    with pytest.raises(OperationalError):
        cuota.cerrar_interrumpida("r")


# --- J2.3: escenarios completos ---------------------------------------------------------------------------
def test_drive_fails_after_the_model_then_a_retry_costs_one_unit_net(libro, monkeypatch):
    primero = ReservaUnica()
    _drive_cae(monkeypatch)
    with pytest.raises(srv.CVError):
        _core(al_reservar=primero)
    assert libro.filas[primero.id]["estado"] == "fallida"      # el trabajo queda fallido, unidades devueltas
    assert cuota.cerrar_interrumpida(primero.id) is False       # cerrar otra vez no devuelve de más
    monkeypatch.setattr(srv, "subir_cv_a_drive", lambda b, n, **k: "https://drive/cv")
    segundo = ReservaUnica()
    assert _core(al_reservar=segundo)["ok"] is True
    assert segundo.id != primero.id
    assert libro.unidades_usadas() == cuota.UNIDADES["cv"]      # 1 unidad neta en total


def test_a_notion_failure_after_delivery_is_not_refunded(libro, monkeypatch):
    monkeypatch.setattr(srv, "guardar_link_cv_en_notion", lambda *a, **k: False)
    gancho = ReservaUnica()
    resultado = _core(al_reservar=gancho)
    assert resultado["link_anotado_en_notion"] is False
    assert libro.filas[gancho.id]["estado"] == "completada"
    assert libro.unidades_usadas() == cuota.UNIDADES["cv"]


def test_an_interruption_after_the_model_returns_the_units_through_the_stored_id(libro, monkeypatch):
    gancho = ReservaUnica()
    monkeypatch.setattr(srv, "generar_docx_con_cabecera", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    # Un proceso que muere tras el modelo deja la fila completada; el barrido usa el id guardado.
    with pytest.raises(KeyboardInterrupt):
        _core(al_reservar=gancho)
    libro.filas[gancho.id]["estado"] = "completada"             # como si el proceso hubiera muerto antes de devolver
    assert cuota.cerrar_interrumpida(gancho.id) is True
    assert libro.unidades_usadas() == 0
