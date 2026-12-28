"""Migration 0008_mcp_oauth: tables for the remote MCP's OAuth (clients, codes, tokens).

Schema tests run in a rolled-back transaction; the round trip is destructive (bd_destructiva).
Secrets are only ever stored as hashes: no column may hold a plaintext token or code.
"""
import uuid

import pytest
from alembic import command
from sqlalchemy import inspect, text

from test_migracion_0001 import _alembic, _rechaza, _usuario, c, motor  # noqa: F401

pytestmark = pytest.mark.bd

NUEVAS = {"mcp_clientes", "mcp_codigos", "mcp_tokens"}


def _codigo(c, uid=None, **extra):  # noqa: F811
    datos = {"s": uuid.uuid4().hex, "u": uid, "estado": "pendiente", **extra}
    c.execute(text(
        "INSERT INTO mcp_codigos (solicitud_hash, client_id, redirect_uri, code_challenge, recurso, "
        "usuario_id, estado, caduca_en) VALUES (:s, 'cli', 'http://127.0.0.1/cb', 'ch', 'https://x/mcp', "
        ":u, :estado, now() + interval '10 minutes')"), datos)
    return datos["s"]


def _token(c, uid, **extra):  # noqa: F811
    datos = {"h": uuid.uuid4().hex, "u": uid, "tipo": "acceso", **extra}
    c.execute(text(
        "INSERT INTO mcp_tokens (hash, tipo, familia_id, usuario_id, client_id, recurso, caduca_en) "
        "VALUES (:h, :tipo, gen_random_uuid(), :u, 'cli', 'https://x/mcp', now() + interval '1 hour')"), datos)
    return datos["h"]


def _cuenta(c, tabla):  # noqa: F811
    return c.execute(text(f"SELECT count(*) FROM {tabla}")).scalar_one()


def _foto_de_lo_existente(motor, tablas=None):  # noqa: F811
    """Columns, constraints and indexes of the tables that existed at 0007 (`tablas`; every table if None).

    The set is NOT hardcoded: later migrations (0009 `trabajos_cv`, ...) add tables that come back after the
    round trip, and a fixed exclusion list went stale when 0009 landed. The caller passes the tables seen at 0007.
    """
    insp = inspect(motor)
    foto = {}
    for t in sorted(set(insp.get_table_names()) - NUEVAS - {"alembic_version"}):
        if tablas is not None and t not in tablas:
            continue
        foto[t] = (
            [(x["name"], str(x["type"]), x["nullable"], str(x["default"])) for x in insp.get_columns(t)],
            sorted(str(x) for x in insp.get_check_constraints(t)),
            sorted(str(x) for x in insp.get_foreign_keys(t)),
            sorted(str(x) for x in insp.get_indexes(t)),
        )
    return foto


@pytest.mark.bd_destructiva
def test_downgrade_to_0007_and_back_is_clean_and_touches_nothing_else(motor, url_de_pruebas):  # noqa: F811
    try:
        _alembic(command.downgrade, "0007_stack_lowercase", url_de_pruebas)
        assert not NUEVAS & set(inspect(motor).get_table_names())
        antes = _foto_de_lo_existente(motor)
        assert antes, "at 0007 there must be existing tables to protect"
        # Up to 0008 only: later migrations may alter existing tables on purpose (0014 does).
        _alembic(command.upgrade, "0008_mcp_oauth", url_de_pruebas)
        assert NUEVAS <= set(inspect(motor).get_table_names())
        # Every table that existed at 0007 must be identical; tables added later are not "existing" ones.
        assert _foto_de_lo_existente(motor, set(antes)) == antes
    finally:
        _alembic(command.upgrade, "head", url_de_pruebas)


def test_a_client_origin_must_be_cimd_or_dcr(c):  # noqa: F811
    c.execute(text("INSERT INTO mcp_clientes (client_id, origen, metadatos) VALUES ('a', 'cimd', '{}')"))
    c.execute(text("INSERT INTO mcp_clientes (client_id, origen, metadatos) VALUES ('b', 'dcr', '{}')"))
    _rechaza(c, "INSERT INTO mcp_clientes (client_id, origen, metadatos) VALUES ('x', 'otro', '{}')")


def test_a_request_state_must_be_pendiente_emitido_or_canjeado(c):  # noqa: F811
    uid = _usuario(c)
    for estado in ("pendiente", "emitido", "canjeado"):
        _codigo(c, uid, estado=estado)
    with pytest.raises(Exception):
        with c.begin_nested():
            _codigo(c, uid, estado="robado")


def test_a_token_type_must_be_acceso_or_refresco(c):  # noqa: F811
    uid = _usuario(c)
    _token(c, uid, tipo="acceso")
    _token(c, uid, tipo="refresco")
    with pytest.raises(Exception):
        with c.begin_nested():
            _token(c, uid, tipo="jwt")


def test_a_code_hash_is_unique_but_may_be_absent(c):  # noqa: F811
    uid = _usuario(c)
    _codigo(c, uid)
    _codigo(c, uid)  # two rows without code yet: NULLs do not collide
    c.execute(text("UPDATE mcp_codigos SET codigo_hash = 'h1' WHERE solicitud_hash = "
                   "(SELECT solicitud_hash FROM mcp_codigos LIMIT 1)"))
    with pytest.raises(Exception):
        with c.begin_nested():
            c.execute(text("UPDATE mcp_codigos SET codigo_hash = 'h1' WHERE codigo_hash IS NULL"))


def test_a_token_needs_an_owner(c):  # noqa: F811
    _token(c, _usuario(c))  # the table exists
    _rechaza(c, "INSERT INTO mcp_tokens (hash, tipo, familia_id, usuario_id, client_id, recurso, caduca_en) "
                "VALUES ('h', 'acceso', gen_random_uuid(), NULL, 'cli', 'r', now())")


def test_deleting_the_user_cascades_to_codes_and_tokens(c):  # noqa: F811
    uid, otra = _usuario(c), _usuario(c)
    _codigo(c, uid)
    _token(c, uid)
    _token(c, uid, tipo="refresco")
    _token(c, otra)
    c.execute(text("DELETE FROM usuarios WHERE id = :u"), {"u": uid})
    assert _cuenta(c, "mcp_codigos") == 0
    assert _cuenta(c, "mcp_tokens") == 1  # only hers went


def test_the_foreign_keys_cascade_and_the_expiry_indexes_exist(motor):  # noqa: F811
    insp = inspect(motor)
    for tabla in ("mcp_codigos", "mcp_tokens"):
        fks = insp.get_foreign_keys(tabla)
        assert any(f["referred_table"] == "usuarios" and f["options"].get("ondelete") == "CASCADE" for f in fks)
        assert any(i["column_names"] == ["caduca_en"] for i in insp.get_indexes(tabla))
    assert any(i["column_names"] == ["familia_id"] for i in insp.get_indexes("mcp_tokens"))
    assert any(i["column_names"] == ["usuario_id"] for i in insp.get_indexes("mcp_tokens"))


def test_no_column_can_hold_a_plaintext_secret(motor):  # noqa: F811
    insp = inspect(motor)
    columnas = {col["name"] for t in NUEVAS for col in insp.get_columns(t)}
    for prohibido in ("token", "codigo", "access_token", "refresh_token", "secreto", "client_secret"):
        assert prohibido not in columnas
    assert {"hash"} <= {x["name"] for x in insp.get_columns("mcp_tokens")}
    assert {"solicitud_hash", "codigo_hash"} <= {x["name"] for x in insp.get_columns("mcp_codigos")}
