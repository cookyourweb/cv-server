"""The transitions table (F1-6a, D14): every action against every state, no I/O."""
import pytest

from cvserver.dominio import transiciones

ESTADOS = ("Pendiente", "Aprobado", "En proceso", "Enviado", "Enviado a empresa", "Entrevista",
           "Rechazado", "Descartado", "Caducada", "Contactada directamente")
PERMITIDAS = {
    ("aprobar", "Pendiente"): "En proceso",
    ("aprobar", "Aprobado"): "En proceso",
    ("descartar", "Pendiente"): "Descartado",
    ("bloquear-envio", "En proceso"): "Enviado a empresa",
    ("revertir-envio", "Enviado a empresa"): "En proceso",
}
ACCIONES = ("aprobar", "descartar", "bloquear-envio", "revertir-envio")


def test_there_are_exactly_these_actions():
    assert set(transiciones.ACCIONES) == set(ACCIONES)


@pytest.mark.parametrize("estado", ESTADOS)
@pytest.mark.parametrize("accion", ACCIONES)
def test_each_action_on_each_state(accion, estado):
    assert transiciones.destino(accion, estado) == PERMITIDAS.get((accion, estado))


def test_a_state_name_is_not_an_action():
    assert transiciones.destino("Descartado", "Pendiente") is None


LISTO = {"email": "rrhh@acme.test", "carta": "Hola", "cv": "https://cv.test/1"}


def test_with_everything_in_place_it_can_be_sent():
    assert transiciones.motivo_para_no_enviar(**LISTO) is None


@pytest.mark.parametrize("campo, valor, motivo", [
    ("email", None, "email"), ("email", "", "email"), ("email", "sin-arroba", "email"),
    ("email", "a@b", "email"), ("email", "a@b.es, c@d.es", "email"),
    ("carta", None, "carta"), ("carta", "  \n", "carta"),
    ("cv", None, "CV"), ("cv", "http://cv.test/1", "CV"), ("cv", "cv.pdf", "CV"),
])
def test_what_stops_a_send(campo, valor, motivo):
    assert motivo in transiciones.motivo_para_no_enviar(**{**LISTO, campo: valor})
