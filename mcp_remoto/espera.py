"""Espera hibrida de `generar_cv` (R26, D10): consulta el estado, nunca espera al future del ejecutor.

Si el handler hiciera `await` del future, al desconectarse el cliente se cancelaria la espera Y el trabajo
encolado. Aqui solo se duerme y se lee la base: cancelar la espera no toca el trabajo, que sigue en su hilo.
"""
import logging
import time
from collections.abc import Awaitable, Callable

import anyio

logger = logging.getLogger(__name__)

SONDEO = 1.0
CADA_PROGRESO = 5.0
MENSAJE_PROGRESO = "Generando tu CV..."


async def esperar(consultar: Callable[[], Awaitable[dict | None]], inicial: dict, *, segundos: float,
                  progreso: Callable[[float, str], Awaitable[None]] | None = None,
                  dormir: Callable[[float], Awaitable[None]] = anyio.sleep,
                  reloj: Callable[[], float] = time.monotonic) -> dict:
    """Espera hasta `segundos` a que el resultado deje de estar `en_curso`. Devuelve el ultimo conocido."""
    actual = inicial
    inicio = reloj()
    ultimo_aviso = inicio
    while actual["estado"] == "en_curso":
        restante = segundos - (reloj() - inicio)
        if restante <= 0:
            break
        await dormir(min(SONDEO, restante))
        nuevo = await consultar()
        if nuevo is None:  # el trabajo desaparecio (caducado o borrado): no hay mas que esperar
            break
        actual = nuevo
        transcurrido = reloj() - inicio
        if actual["estado"] == "en_curso" and progreso and reloj() - ultimo_aviso >= CADA_PROGRESO:
            ultimo_aviso = reloj()
            await _avisar(progreso, transcurrido)
    return actual


async def _avisar(progreso, transcurrido: float) -> None:
    try:
        await progreso(transcurrido, MENSAJE_PROGRESO)
    except Exception as error:  # un aviso que falla no puede romper la espera (R29b: solo el tipo)
        logger.info("no se pudo enviar el progreso: %s", type(error).__name__)
