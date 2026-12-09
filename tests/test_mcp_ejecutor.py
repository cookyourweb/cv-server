"""Ejecutor desacoplado (R25, R27): un hilo, cola corta, latido y parada.

Sin base de datos: el trabajo es una funcion cualquiera. La espera del handler nunca
hace `await` del future; esta prueba fija ese contrato en el ejecutor.
"""
import asyncio
import threading
import time

import pytest

from mcp_remoto.ejecutor import COLA_MAXIMA, Ejecutor, Latido, Ocupado, Parado


def _bloqueado():
    liberar = threading.Event()
    hecho = threading.Event()
    return liberar, hecho


def test_un_solo_trabajo_a_la_vez_y_en_orden():
    liberar, hecho = _bloqueado()
    vistos, dentro, maximo = [], [], []

    def ejecutar(trabajo_id):
        dentro.append(trabajo_id)
        maximo.append(len(dentro))
        if trabajo_id == 1:
            liberar.wait(2)
        vistos.append(trabajo_id)
        dentro.remove(trabajo_id)
        if trabajo_id == 2:
            hecho.set()

    e = Ejecutor(ejecutar)
    f1, f2 = e.encolar(1), e.encolar(2)
    time.sleep(0.05)
    liberar.set()
    assert hecho.wait(2)
    f1.result(2), f2.result(2)
    assert vistos == [1, 2] and maximo == [1, 1]
    e.parar()


def test_la_cola_llena_responde_ocupado():
    liberar, _ = _bloqueado()
    e = Ejecutor(lambda _id: liberar.wait(2))
    futuros = [e.encolar(i) for i in range(COLA_MAXIMA)]
    with pytest.raises(Ocupado):
        e.encolar(99)
    liberar.set()
    for f in futuros:
        f.result(2)
    e.parar()


def test_cancelar_la_espera_no_cancela_el_trabajo():
    """D10: el handler consulta `done()`; cancelar su espera no mata lo encolado."""
    liberar, hecho = _bloqueado()
    corrio = []

    def ejecutar(trabajo_id):
        liberar.wait(2)
        corrio.append(trabajo_id)
        hecho.set()

    e = Ejecutor(ejecutar)
    future = e.encolar(1)

    async def esperar_sin_await():
        while not future.done():  # nunca `await` del future
            await asyncio.sleep(0.01)

    tarea = asyncio.run(_cancelar_a_medias(esperar_sin_await))
    liberar.set()
    assert hecho.wait(2) and corrio == [1]
    future.result(2)
    assert tarea.cancelled()
    e.parar()


async def _cancelar_a_medias(esperar):
    tarea = asyncio.create_task(esperar())
    await asyncio.sleep(0.02)
    tarea.cancel()
    with pytest.raises(asyncio.CancelledError):
        await tarea
    return tarea


def test_un_trabajo_que_falla_no_rompe_al_siguiente():
    hecho = threading.Event()

    def ejecutar(trabajo_id):
        if trabajo_id == 1:
            raise RuntimeError("boom")
        hecho.set()

    e = Ejecutor(ejecutar)
    f1, f2 = e.encolar(1), e.encolar(2)
    with pytest.raises(RuntimeError):
        f1.result(2)
    assert hecho.wait(2)
    f2.result(2)
    e.parar()


def test_tras_parar_no_se_aceptan_mas_trabajos():
    e = Ejecutor(lambda _id: None)
    e.parar()
    with pytest.raises(Parado):
        e.encolar(1)


def test_el_latido_llama_periodicamente_y_se_detiene():
    llamadas = threading.Event()
    veces = []

    def paso():
        veces.append(1)
        if len(veces) >= 3:
            llamadas.set()

    latido = Latido(paso, intervalo=0.01)
    latido.arrancar()
    assert llamadas.wait(2)
    latido.parar()
    assert len(veces) >= 3


SECRETO = "sk-secreto-w3-123456"


def test_el_fallo_del_latido_se_registra_sin_traceback_ni_mensaje_de_la_excepcion(caplog):
    """R29b: solo el TIPO de la excepcion. Un traceback de SQLAlchemy puede traer parametros de la consulta."""
    visto = threading.Event()

    def paso():
        visto.set()
        raise RuntimeError(f"INSERT ... parameters: {SECRETO}")

    caplog.set_level("WARNING")
    latido = Latido(paso, intervalo=0.01)
    latido.arrancar()
    assert visto.wait(2)
    latido.parar()
    registros = [r for r in caplog.records if "latido" in r.getMessage()]
    assert registros, "el fallo del latido tiene que quedar registrado"
    assert SECRETO not in caplog.text
    assert all(r.exc_info is None for r in registros)
    assert any("RuntimeError" in r.getMessage() for r in registros)
