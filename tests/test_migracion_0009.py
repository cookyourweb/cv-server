"""Migration 0009_trabajos_cv: one row per CV generation started from the remote MCP.

Schema tests run in a rolled-back transaction; the round trip is destructive (bd_destructiva).
The offer description is never stored: no column may hold it (nor the CV content).
"""
import uuid

import pytest
from alembic import command
from sqlalchemy import inspect, text

from test_migracion_0001 import _alembic, _rechaza, _usuario, c, motor  # noqa: F401

pytestmark = pytest.mark.bd

NUEVAS = {"trabajos_cv"}
ESTADOS = ("en_cola", "generando", "listo", "fallido", "interrumpido", "rechazado")
ACTIVOS = ("en_cola", "generando")


def _trabajo(c, uid, estado="en_cola", huella="h1", **extra):  # noqa: F811
    datos = {"u": uid, "estado": estado, "huella": huella, "r": None, **extra}
    return c.execute(text(
        "INSERT INTO trabajos_cv (usuario_id, client_id, huella, estado, reserva_id) "
        "VALUES (:u, 'cli', :huella, :estado, :r) RETURNING id"), datos).scalar_one()


def _reserva(c, uid):  # noqa: F811
    return c.execute(text(
        "INSERT INTO gastos_generacion (usuario_id, tipo, modelo, unidades, estado, coste_estimado) "
        "VALUES (:u, 'cv', 'm', 0.7, 'reservada', 0.01) RETURNING id"), {"u": uid}).scalar_one()


def _cuenta(c, tabla="trabajos_cv"):  # noqa: F811
    return c.execute(text(f"SELECT count(*) FROM {tabla}")).scalar_one()


# Tables created by later migrations (0011): absent after the downgrade, present after the upgrade.
POSTERIORES = {"ofertas", "ofertas_embeddings", "ofertas_usuaria", "candidaturas", "documentos",
               "eventos", "huellas_eliminadas", "ofertas_notion", "ficha_usuaria"}


def _foto_de_lo_existente(motor):  # noqa: F811
    """Columns, constraints and indexes of every table that is not new."""
    insp = inspect(motor)
    foto = {}
    for t in sorted(set(insp.get_table_names()) - NUEVAS - POSTERIORES - {"alembic_version"}):
        foto[t] = (
            [(x["name"], str(x["type"]), x["nullable"], str(x["default"])) for x in insp.get_columns(t)],
            sorted(str(x) for x in insp.get_check_constraints(t)),
            sorted(str(x) for x in insp.get_foreign_keys(t)),
            sorted(str(x) for x in insp.get_indexes(t)),
        )
    return foto


@pytest.mark.bd_destructiva
def test_downgrade_to_0008_and_back_is_clean_and_touches_nothing_else(motor, url_de_pruebas):  # noqa: F811
    try:
        _alembic(command.downgrade, "0008_mcp_oauth", url_de_pruebas)
        assert not NUEVAS & set(inspect(motor).get_table_names())
        antes = _foto_de_lo_existente(motor)
        # Up to 0009 only: later migrations may alter existing tables on purpose (0014 does).
        _alembic(command.upgrade, "0009_trabajos_cv", url_de_pruebas)
        assert NUEVAS <= set(inspect(motor).get_table_names())
        assert _foto_de_lo_existente(motor) == antes
    finally:
        _alembic(command.upgrade, "head", url_de_pruebas)


def test_every_state_of_the_spec_is_accepted_and_any_other_is_not(c):  # noqa: F811
    uid = _usuario(c)
    for i, estado in enumerate(ESTADOS):
        _trabajo(c, uid, estado=estado, huella=f"h{i}")
    for viejo in ("pendiente", "en_curso", "hecho", "robado"):  # names of the old design
        with pytest.raises(Exception):
            with c.begin_nested():
                _trabajo(c, uid, estado=viejo, huella="x")


def test_a_new_job_gets_a_random_id_and_starts_queued_with_dates(c):  # noqa: F811
    uid = _usuario(c)
    fila = c.execute(text(
        "INSERT INTO trabajos_cv (usuario_id, client_id, huella) VALUES (:u, 'cli', 'h') "
        "RETURNING id, estado, creado_en, latido, terminado_en, resultado, reserva_id"), {"u": uid}).one()
    assert isinstance(fila.id, uuid.UUID) and fila.estado == "en_cola" and fila.creado_en is not None
    assert fila.latido is None and fila.terminado_en is None and fila.resultado is None and fila.reserva_id is None
    otro = _trabajo(c, uid, estado="listo", huella="otra")
    assert otro != fila.id


def test_only_one_job_in_flight_per_user_and_fingerprint(c):  # noqa: F811
    uid, otra = _usuario(c), _usuario(c)
    _trabajo(c, uid, estado="en_cola", huella="h")
    _rechaza(c, "INSERT INTO trabajos_cv (usuario_id, client_id, huella, estado) VALUES (:u, 'c', 'h', 'en_cola')", u=uid)
    _rechaza(c, "INSERT INTO trabajos_cv (usuario_id, client_id, huella, estado) VALUES (:u, 'c', 'h', 'generando')", u=uid)
    _trabajo(c, otra, estado="en_cola", huella="h")  # another user, same fingerprint: fine
    _trabajo(c, uid, estado="en_cola", huella="distinta")  # same user, another input: fine


def test_finished_jobs_do_not_block_a_new_one_with_the_same_fingerprint(c):  # noqa: F811
    uid = _usuario(c)
    for estado in ("listo", "fallido", "interrumpido", "rechazado"):
        _trabajo(c, uid, estado=estado, huella="h")
        _trabajo(c, uid, estado=estado, huella="h")  # history may repeat
    _trabajo(c, uid, estado="generando", huella="h")  # and an in-flight one is still allowed after them


def test_a_job_that_ends_frees_the_fingerprint_for_a_retry(c):  # noqa: F811
    uid = _usuario(c)
    id_ = _trabajo(c, uid, estado="generando", huella="h")
    c.execute(text("UPDATE trabajos_cv SET estado = 'fallido' WHERE id = :i"), {"i": id_})
    _trabajo(c, uid, estado="en_cola", huella="h")


def test_a_job_needs_an_owner_a_client_and_a_fingerprint(c):  # noqa: F811
    uid = _usuario(c)
    _rechaza(c, "INSERT INTO trabajos_cv (usuario_id, client_id, huella) VALUES (NULL, 'c', 'h')")
    _rechaza(c, "INSERT INTO trabajos_cv (usuario_id, client_id, huella) VALUES (:u, NULL, 'h')", u=uid)
    _rechaza(c, "INSERT INTO trabajos_cv (usuario_id, client_id, huella) VALUES (:u, 'c', NULL)", u=uid)


def test_deleting_the_user_deletes_only_her_jobs(c):  # noqa: F811
    uid, otra = _usuario(c), _usuario(c)
    _trabajo(c, uid, huella="a")
    _trabajo(c, uid, estado="listo", huella="b")
    _trabajo(c, otra)
    c.execute(text("DELETE FROM usuarios WHERE id = :u"), {"u": uid})
    assert _cuenta(c) == 1


def test_deleting_the_quota_row_keeps_the_job_and_clears_the_link(c):  # noqa: F811
    uid = _usuario(c)
    reserva = _reserva(c, uid)
    id_ = _trabajo(c, uid, r=reserva)
    assert c.execute(text("SELECT reserva_id FROM trabajos_cv WHERE id = :i"), {"i": id_}).scalar_one() == reserva
    c.execute(text("DELETE FROM gastos_generacion WHERE id = :r"), {"r": reserva})
    assert c.execute(text("SELECT reserva_id FROM trabajos_cv WHERE id = :i"), {"i": id_}).scalar_one() is None


def test_a_job_cannot_point_to_a_quota_row_that_does_not_exist(c):  # noqa: F811
    uid = _usuario(c)
    _rechaza(c, "INSERT INTO trabajos_cv (usuario_id, client_id, huella, reserva_id) "
                "VALUES (:u, 'c', 'h', gen_random_uuid())", u=uid)


def test_the_foreign_keys_and_the_lookup_indexes_exist(motor):  # noqa: F811
    insp = inspect(motor)
    fks = {f["referred_table"]: f["options"].get("ondelete") for f in insp.get_foreign_keys("trabajos_cv")}
    assert fks == {"usuarios": "CASCADE", "gastos_generacion": "SET NULL"}
    columnas = [i["column_names"] for i in insp.get_indexes("trabajos_cv")]
    assert ["usuario_id", "creado_en"] in columnas  # "my recent jobs"
    assert ["estado", "latido"] in columnas  # the boot sweep of stale heartbeats


def test_the_result_is_json_and_the_description_is_never_stored(motor):  # noqa: F811
    cols = {x["name"]: str(x["type"]) for x in inspect(motor).get_columns("trabajos_cv")}
    assert cols["resultado"] == "JSONB"
    prohibidas = {"descripcion", "descripcion_oferta", "oferta", "texto", "cv", "contenido", "token", "secreto"}
    assert not prohibidas & set(cols)
    assert {"id", "usuario_id", "client_id", "huella", "estado", "empresa", "puesto", "idioma", "reserva_id",
            "resultado", "error_codigo", "instancia", "latido", "creado_en", "terminado_en"} == set(cols)
