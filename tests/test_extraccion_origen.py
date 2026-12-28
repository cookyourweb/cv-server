"""The ledger of D38 on a real PostgreSQL: only the welcome use is one-per-user and capped."""
from datetime import timedelta
from decimal import Decimal

import pytest

import extraccion
from extraccion import Rechazo, Reserva
from test_extraccion import (MARZO, MODELO, PROMPT, _gasto, _usuaria, bd, migrado)  # noqa: F401

pytestmark = pytest.mark.bd


def _reservar(usuario_id, origen, ahora=MARZO):
    return extraccion.reservar(usuario_id, PROMPT, modelo=MODELO, origen=origen, ahora=ahora)


def _gasto_de_marzo():
    import base_de_datos
    with base_de_datos.transaccion() as c:
        return extraccion.gasto_del_mes(c, MARZO)


@pytest.mark.parametrize("origen", ["propia", "exenta"])
def test_outside_the_welcome_use_she_can_repeat_and_the_cap_does_not_apply(bd, monkeypatch, origen):
    monkeypatch.setattr(extraccion, "TOPE_EUR", Decimal("0"))
    u = _usuaria()
    assert isinstance(_reservar(u, origen), Reserva)
    assert isinstance(_reservar(u, origen), Reserva)
    assert _gasto_de_marzo() == 0


def test_her_own_runs_do_not_use_up_the_welcome_one(bd):
    u = _usuaria()
    assert isinstance(_reservar(u, "propia"), Reserva)
    assert isinstance(_reservar(u, "bienvenida"), Reserva)
    assert _reservar(u, "bienvenida") == Rechazo("ya_usada")
    assert isinstance(_reservar(u, "propia"), Reserva)


def test_her_own_runs_are_limited_per_hour_and_per_user(bd):
    u, otra = _usuaria(), _usuaria("u2")
    for _ in range(extraccion.MAXIMO_PROPIAS_POR_HORA):
        reserva = _reservar(u, "propia")
        assert isinstance(reserva, Reserva)
        extraccion.marcar_fallida(reserva.id)  # failed runs count too
    assert _reservar(u, "propia") == Rechazo("demasiadas_lecturas")
    assert isinstance(_reservar(otra, "propia"), Reserva)
    assert isinstance(_reservar(u, "propia", MARZO + timedelta(hours=1, seconds=1)), Reserva)


def test_the_kill_switch_stops_every_origin(bd, monkeypatch):
    monkeypatch.setenv("EXTRACCION_ACTIVA", "false")
    for origen in ("bienvenida", "propia", "exenta"):
        assert _reservar(_usuaria(), origen) == Rechazo("desactivada")


def test_the_welcome_cap_ignores_what_others_paid_or_ran_exempt(bd, monkeypatch):
    monkeypatch.setattr(extraccion, "TOPE_EUR", extraccion.estimar_eur(PROMPT))
    assert isinstance(_reservar(_usuaria(), "propia"), Reserva)
    assert isinstance(_reservar(_usuaria("u2"), "exenta"), Reserva)
    assert isinstance(_reservar(_usuaria("u3"), "bienvenida"), Reserva)
    assert _reservar(_usuaria("u4"), "bienvenida") == Rechazo("tope")
