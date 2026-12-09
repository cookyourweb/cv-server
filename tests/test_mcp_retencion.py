"""Retencion de trabajos (J3.9, R28): `listo` 7 dias; `fallido`, `rechazado` e `interrumpido` 24 h.

La limpieza es perezosa: corre dentro de `pedir`, `consultar` y `recientes`, sin tarea aparte.
"""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text

from mcp_remoto import trabajos_almacen as almacen
from mcp_remoto.trabajos import Trabajos
from test_migracion_0001 import _usuario, c, motor  # noqa: F401

pytestmark = pytest.mark.bd

AHORA = datetime(2030, 6, 15, 12, 0, tzinfo=timezone.utc)


def _fila(c, uid, estado, terminado_en):  # noqa: F811
    return c.execute(text(
        "INSERT INTO trabajos_cv (usuario_id, client_id, huella, estado, empresa, puesto, idioma, "
        "creado_en, terminado_en) VALUES (:u, 'cli', :h, :e, 'NIQ', 'Backend', 'es', :t, :t) RETURNING id"),
        {"u": uid, "h": uuid4().hex, "e": estado, "t": terminado_en}).scalar_one()


def _existe(c, trabajo_id):  # noqa: F811
    return c.execute(text("SELECT count(*) FROM trabajos_cv WHERE id=:i"), {"i": trabajo_id}).scalar_one() == 1


def test_a_finished_job_is_kept_for_seven_days_and_a_failed_one_for_24_hours(c):
    uid = _usuario(c)
    listo_6d = _fila(c, uid, "listo", AHORA - timedelta(days=6, hours=23))
    listo_8d = _fila(c, uid, "listo", AHORA - timedelta(days=7, minutes=1))
    fallido_23h = _fila(c, uid, "fallido", AHORA - timedelta(hours=23))
    fallido_25h = _fila(c, uid, "fallido", AHORA - timedelta(hours=24, minutes=1))
    rechazado_25h = _fila(c, uid, "rechazado", AHORA - timedelta(hours=25))
    interrumpido_25h = _fila(c, uid, "interrumpido", AHORA - timedelta(hours=25))

    borrados = almacen.borrar_vencidos(c, AHORA)

    assert borrados == 4
    assert _existe(c, listo_6d) and _existe(c, fallido_23h)
    assert not _existe(c, listo_8d) and not _existe(c, fallido_25h)
    assert not _existe(c, rechazado_25h) and not _existe(c, interrumpido_25h)


def test_a_listo_job_is_not_deleted_after_only_a_day_and_a_failed_one_is(c):
    uid = _usuario(c)
    listo = _fila(c, uid, "listo", AHORA - timedelta(days=2))
    fallido = _fila(c, uid, "fallido", AHORA - timedelta(days=2))
    almacen.borrar_vencidos(c, AHORA)
    assert _existe(c, listo) and not _existe(c, fallido)


def test_jobs_in_flight_are_never_deleted(c):
    uid = _usuario(c)
    antiguo = AHORA - timedelta(days=30)
    en_curso = c.execute(text(
        "INSERT INTO trabajos_cv (usuario_id, client_id, huella, estado, creado_en, terminado_en) "
        "VALUES (:u, 'cli', 'h-vivo', 'generando', :t, :t) RETURNING id"), {"u": uid, "t": antiguo}).scalar_one()
    assert almacen.borrar_vencidos(c, AHORA) == 0
    assert _existe(c, en_curso)


def _servicio(c):  # noqa: F811
    return Trabajos(lambda: nullcontext(c), type("E", (), {"encolar": lambda s, i: None, "parar": lambda s, **k: None})(),
                    ahora=lambda: AHORA, instancia="i1", entorno={"MCP_HUELLA_SECRETO": "k"})


def test_an_expired_job_answers_not_found_when_consulted(c):
    uid = _usuario(c)
    viejo = _fila(c, uid, "listo", AHORA - timedelta(days=8))
    vivo = _fila(c, uid, "listo", AHORA - timedelta(days=1))
    servicio = _servicio(c)
    assert servicio.consultar(uid, viejo) is None
    assert servicio.consultar(uid, vivo).id == vivo


def test_the_recent_list_does_not_resurrect_expired_jobs(c):
    uid = _usuario(c)
    _fila(c, uid, "fallido", AHORA - timedelta(hours=30))
    nuevo = _fila(c, uid, "fallido", AHORA - timedelta(hours=1))
    assert [t.id for t in _servicio(c).recientes(uid)] == [nuevo]


def test_asking_for_a_new_job_cleans_the_expired_ones_lazily(c):
    uid = _usuario(c)
    viejo = _fila(c, uid, "listo", AHORA - timedelta(days=9))
    _servicio(c).pedir(usuario_id=uid, client_id="cli", email="a@b.c", empresa="X", puesto="Y",
                       descripcion="d", idioma="es")
    assert not _existe(c, viejo)
