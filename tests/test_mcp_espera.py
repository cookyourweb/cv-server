"""Espera hibrida de `generar_cv` (J3.8, R26): hasta N segundos, progreso cada 5 s, sin esperar al future.

Reloj y `sleep` de mentira: el tiempo avanza solo cuando se duerme, asi el test no espera de verdad.
"""
import anyio
import pytest

from mcp_remoto.espera import esperar

EN_CURSO = {"estado": "en_curso", "trabajo_id": "t1"}
HECHO = {"estado": "hecho", "trabajo_id": "t1"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Mundo:
    def __init__(self, termina_a=None):
        self.t, self.termina_a = 0.0, termina_a
        self.consultas, self.progresos, self.dormido = 0, [], []

    def reloj(self):
        return self.t

    async def dormir(self, s):
        self.dormido.append(s)
        self.t += s

    async def consultar(self):
        self.consultas += 1
        return HECHO if self.termina_a is not None and self.t >= self.termina_a else EN_CURSO

    async def progreso(self, segundos, mensaje):
        self.progresos.append(segundos)


async def _esperar(m, segundos=20, **extra):
    return await esperar(m.consultar, EN_CURSO, segundos=segundos, progreso=m.progreso,
                         dormir=m.dormir, reloj=m.reloj, **extra)


@pytest.mark.anyio
async def test_a_result_that_is_already_final_is_returned_without_waiting():
    m = Mundo()
    assert await esperar(m.consultar, HECHO, segundos=20, progreso=m.progreso, dormir=m.dormir, reloj=m.reloj) == HECHO
    assert m.consultas == 0 and m.dormido == []


@pytest.mark.anyio
async def test_it_returns_as_soon_as_the_job_finishes():
    m = Mundo(termina_a=7)
    assert await _esperar(m) == HECHO
    assert m.t == 7


@pytest.mark.anyio
async def test_it_gives_up_at_the_cap_and_returns_the_job_still_running():
    m = Mundo()
    assert await _esperar(m, segundos=20) == EN_CURSO
    assert m.t == 20 and m.consultas == 20


@pytest.mark.anyio
async def test_the_cap_is_configurable_and_never_overshot():
    m = Mundo()
    await _esperar(m, segundos=2.5)
    assert m.t == 2.5          # el ultimo sueno se recorta, no se pasa del tope
    m = Mundo()
    await _esperar(m, segundos=0.3)
    assert m.t == 0.3


@pytest.mark.anyio
async def test_a_zero_wait_does_not_sleep_or_ask():
    m = Mundo()
    assert await _esperar(m, segundos=0) == EN_CURSO
    assert m.consultas == 0 and m.dormido == []


@pytest.mark.anyio
async def test_progress_goes_out_every_five_seconds_and_not_before():
    m = Mundo()
    await _esperar(m, segundos=12)
    assert m.progresos == [5, 10]


@pytest.mark.anyio
async def test_no_progress_when_it_finishes_before_the_first_five_seconds():
    m = Mundo(termina_a=4)
    await _esperar(m)
    assert m.progresos == []


@pytest.mark.anyio
async def test_a_failing_progress_notification_does_not_stop_the_wait():
    m = Mundo(termina_a=12)

    async def cae(segundos, mensaje):
        raise RuntimeError("canal cerrado")
    assert await esperar(m.consultar, EN_CURSO, segundos=20, progreso=cae, dormir=m.dormir, reloj=m.reloj) == HECHO


@pytest.mark.anyio
async def test_a_job_that_vanishes_ends_the_wait_with_what_was_known():
    m = Mundo()

    async def nada():
        return None
    assert await esperar(nada, EN_CURSO, segundos=20, progreso=m.progreso, dormir=m.dormir, reloj=m.reloj) == EN_CURSO
    assert m.t < 20


@pytest.mark.anyio
async def test_cancelling_the_wait_stops_it_at_once():
    """Si el cliente corta, la espera se cancela y no sigue consultando (el trabajo, aparte, sigue)."""
    consultas = []

    async def consultar():
        consultas.append(1)
        return EN_CURSO
    with anyio.move_on_after(0.05):
        await esperar(consultar, EN_CURSO, segundos=60)
    visto = len(consultas)
    await anyio.sleep(0.1)
    assert len(consultas) == visto


@pytest.mark.anyio
async def test_no_progress_is_sent_for_a_job_that_has_just_finished():
    m = Mundo(termina_a=5)
    assert await _esperar(m) == HECHO
    assert m.progresos == []
