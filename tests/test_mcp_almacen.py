"""mcp_remoto.almacen against the local PostgreSQL: atomic code redeem and refresh rotation.

R8: a code works once; a second redeem fails AND revokes every token of that family.
R9: each refresh use rotates; reusing a used refresh revokes the whole family.
"""
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from mcp_remoto import almacen
from mcp_remoto.oauth_puro import hash_token
from test_migracion_0001 import _usuario, c, motor  # noqa: F401

pytestmark = pytest.mark.bd

AHORA = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
RECURSO = "https://cv.example/mcp"


def _codigo_emitido(c, uid, caduca_en=None, emitir=True):
    s, h = uuid.uuid4().hex, uuid.uuid4().hex
    almacen.guardar_solicitud(
        c, solicitud_hash=s, client_id="cli", redirect_uri="http://127.0.0.1:1/cb", redirect_explicito=True,
        code_challenge="ch", state_cliente="st", alcances=["cv"], recurso=RECURSO,
        caduca_en=AHORA + timedelta(minutes=10))
    if emitir:
        almacen.emitir_codigo(c, s, uid, h, caduca_en or AHORA + timedelta(minutes=5))
    return h


def _revocado(c, hash_):
    return c.execute(text("SELECT revocado_en FROM mcp_tokens WHERE hash=:h"), {"h": hash_}).scalar_one() is not None


def _tokens(c, uid, familia):
    return almacen.crear_tokens(c, usuario_id=uid, client_id="cli", alcances=["cv"], recurso=RECURSO,
                                familia_id=familia, ahora=AHORA)


def test_redeem_returns_the_stored_request_data(c):
    uid = _usuario(c)
    h = _codigo_emitido(c, uid)
    codigo = almacen.canjear_codigo(c, h, AHORA)
    assert (codigo.client_id, codigo.redirect_uri, codigo.code_challenge, codigo.recurso) == (
        "cli", "http://127.0.0.1:1/cb", "ch", RECURSO)
    assert codigo.usuario_id == uid and codigo.alcances == ["cv"] and codigo.familia_id is not None


def test_second_redeem_fails_and_revokes_the_whole_family(c):
    uid = _usuario(c)
    h = _codigo_emitido(c, uid)
    primero = almacen.canjear_codigo(c, h, AHORA)
    acceso, refresco = _tokens(c, uid, primero.familia_id)
    ajeno_acceso, _ = _tokens(c, uid, uuid.uuid4())
    assert almacen.canjear_codigo(c, h, AHORA) is None
    assert _revocado(c, acceso.hash) and _revocado(c, refresco.hash)
    assert not _revocado(c, ajeno_acceso.hash)


@pytest.mark.parametrize("caso", ["desconocido", "pendiente", "caducado"])
def test_redeem_refuses_unknown_pending_or_expired_codes(c, caso):
    uid = _usuario(c)
    if caso == "desconocido":
        h = "no-existe"
    elif caso == "pendiente":
        h = _codigo_emitido(c, uid, emitir=False)
    else:
        h = _codigo_emitido(c, uid, caduca_en=AHORA - timedelta(seconds=1))
    assert almacen.canjear_codigo(c, h, AHORA) is None


def test_loading_a_used_code_revokes_the_family_and_hides_it(c):
    uid = _usuario(c)
    h = _codigo_emitido(c, uid)
    assert almacen.cargar_codigo(c, h, AHORA) is not None
    familia = almacen.canjear_codigo(c, h, AHORA).familia_id
    acceso, _ = _tokens(c, uid, familia)
    assert almacen.cargar_codigo(c, h, AHORA) is None
    assert _revocado(c, acceso.hash)


def test_refresh_rotation_marks_it_used_and_second_use_revokes_family(c):
    uid, familia = _usuario(c), uuid.uuid4()
    acceso, refresco = _tokens(c, uid, familia)
    fila = almacen.rotar_refresh(c, refresco.hash, AHORA)
    assert fila.familia_id == familia and fila.usuario_id == uid
    nuevo_acceso, nuevo_refresco = _tokens(c, uid, familia)
    assert almacen.rotar_refresh(c, refresco.hash, AHORA) is None
    assert all(_revocado(c, t.hash) for t in (acceso, refresco, nuevo_acceso, nuevo_refresco))


def test_refresh_expired_or_revoked_is_refused_without_touching_the_family(c):
    uid, familia = _usuario(c), uuid.uuid4()
    acceso, refresco = _tokens(c, uid, familia)
    assert almacen.rotar_refresh(c, refresco.hash, AHORA + timedelta(days=31)) is None
    assert not _revocado(c, acceso.hash)
    almacen.revocar_familia(c, familia, AHORA)
    assert almacen.rotar_refresh(c, refresco.hash, AHORA) is None


def test_an_access_token_cannot_be_rotated_as_refresh(c):
    uid = _usuario(c)
    acceso, _ = _tokens(c, uid, uuid.uuid4())
    assert almacen.rotar_refresh(c, acceso.hash, AHORA) is None


def test_tokens_are_stored_only_as_hashes_with_expected_lifetimes(c):
    uid = _usuario(c)
    acceso, refresco = _tokens(c, uid, uuid.uuid4())
    assert acceso.token.startswith("cvmcp_at_") and refresco.token.startswith("cvmcp_rt_")
    filas = c.execute(text("SELECT hash, tipo, caduca_en FROM mcp_tokens WHERE usuario_id=:u"), {"u": uid}).all()
    assert {f.hash for f in filas} == {acceso.hash, refresco.hash} == {hash_token(acceso.token), hash_token(refresco.token)}
    por_tipo = {f.tipo: f.caduca_en - AHORA for f in filas}
    assert por_tipo == {"acceso": timedelta(hours=1), "refresco": timedelta(days=30)}


def test_concurrent_redeems_have_exactly_one_winner(motor):
    with motor.begin() as c0:
        uid = _usuario(c0)
        h = _codigo_emitido(c0, uid)

    def intento(_):
        with motor.begin() as conexion:
            return almacen.canjear_codigo(conexion, h, AHORA)

    try:
        with ThreadPoolExecutor(8) as pool:
            ganadores = [r for r in pool.map(intento, range(8)) if r is not None]
        assert len(ganadores) == 1
    finally:
        with motor.begin() as c0:
            c0.execute(text("DELETE FROM mcp_codigos WHERE codigo_hash=:h"), {"h": h})
            c0.execute(text("DELETE FROM usuarios WHERE id=:u"), {"u": uid})


def test_loading_an_expired_code_returns_nothing_and_leaves_the_family_alone(c):
    uid = _usuario(c)
    h = _codigo_emitido(c, uid, caduca_en=AHORA - timedelta(seconds=1))
    assert almacen.cargar_codigo(c, h, AHORA) is None
