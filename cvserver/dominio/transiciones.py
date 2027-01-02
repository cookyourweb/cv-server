"""State transitions of an offer (F1-6a, D14/D15): the single source of truth, no I/O.

n8n and the panel (F1-8b) never send a state: they name an action, and this table says from which
states it may run and where it leads. Anything else is a 409 with the current state.
"""
import re
from typing import NamedTuple


class Transicion(NamedTuple):
    desde: tuple[str, ...]
    a: str


ACCIONES = {
    "aprobar": Transicion(("Pendiente", "Aprobado"), "En proceso"),
    "descartar": Transicion(("Pendiente",), "Descartado"),
    "bloquear-envio": Transicion(("En proceso",), "Enviado a empresa"),
    "revertir-envio": Transicion(("Enviado a empresa",), "En proceso"),
}

# States she may set BY HAND from the panel (F1-8c, D33). Not actions: they only record what
# happened. "Aprobado" stays out: the 15-minute cron would generate a CV for it (D20).
ESTADOS_MANUALES = ("Pendiente", "En proceso", "Enviado", "Enviado a empresa", "Entrevista",
                    "Rechazado", "Descartado", "Caducada", "Contactada directamente")
# From these an application can still be sent, so one that already reached the company may not go back.
ESTADOS_SIN_ENVIAR = ("Pendiente", "Aprobado", "En proceso")

_EMAIL = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")


def destino(accion: str, estado: str) -> str | None:
    """Where `accion` leads from `estado`, or None if it may not run."""
    regla = ACCIONES.get(accion)
    return regla.a if regla and estado in regla.desde else None


def motivo_para_no_enviar(email: str | None, carta: str | None, cv: str | None) -> str | None:
    """Why the application cannot be sent to the company, or None if it can (R37)."""
    if not _EMAIL.match((email or "").strip()):
        return "falta un email de empresa valido"
    if not (carta or "").strip():
        return "falta la carta"
    if not (cv or "").startswith("https://"):
        return "falta el enlace https del CV"
    return None
