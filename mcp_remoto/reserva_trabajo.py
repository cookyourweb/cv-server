"""Un trabajo guarda a lo sumo UN id de reserva de cuota (R24)."""


class ErrorDobleReserva(RuntimeError):
    """Un trabajo que ya tiene reserva intentó reservar otra: sería cobrar dos veces."""


class ReservaUnica:
    """Gancho `al_reservar` de un trabajo: guarda el id y se niega a guardar un segundo."""

    def __init__(self, id_previo=None):
        self.id = id_previo

    def __call__(self, reserva_id) -> None:
        if self.id is not None:
            raise ErrorDobleReserva("el trabajo ya tiene una reserva de cuota")
        self.id = reserva_id
