"""Migration 0013_ficha_usuaria: the profile data only Notion had (D35). One row per account."""
import pytest
from alembic import command
from sqlalchemy import inspect, text

from test_migracion_0001 import _alembic, _rechaza, _usuario, c, motor  # noqa: F401

pytestmark = pytest.mark.bd

TEXTOS = {"nombre_cv": 200, "email_cv": 254, "telefono": 100, "linkedin": 2000, "perfil_texto": 10000,
          "cv_master_url": 2000, "cv_master_url_es": 2000, "cv_master_file_id": 200}


def _ficha(c, uid):  # noqa: F811
    c.execute(text("INSERT INTO ficha_usuaria (usuario_id) VALUES (:u)"), {"u": uid})


def _filas(c, uid):  # noqa: F811
    return c.execute(text("SELECT count(*) FROM ficha_usuaria WHERE usuario_id = :u"), {"u": uid}).scalar_one()


def test_a_new_row_is_active_and_every_text_is_optional(c):  # noqa: F811
    uid = _usuario(c)
    _ficha(c, uid)
    fila = c.execute(text("SELECT * FROM ficha_usuaria WHERE usuario_id = :u"), {"u": uid}).mappings().one()
    assert fila["activo"] is True and fila["actualizado_en"] is not None
    assert {k: fila[k] for k in TEXTOS} == dict.fromkeys(TEXTOS)


@pytest.mark.parametrize("columna, tope", TEXTOS.items())
def test_each_text_has_a_maximum_length(c, columna, tope):  # noqa: F811
    uid = _usuario(c)
    _ficha(c, uid)
    sql = f"UPDATE ficha_usuaria SET {columna} = :v WHERE usuario_id = :u"
    c.execute(text(sql), {"v": "a" * tope, "u": uid})
    _rechaza(c, sql, v="a" * (tope + 1), u=uid)


def test_one_row_per_account_and_it_goes_with_the_account(c):  # noqa: F811
    uid, otra = _usuario(c), _usuario(c)
    _ficha(c, uid)
    _ficha(c, otra)
    _rechaza(c, "INSERT INTO ficha_usuaria (usuario_id) VALUES (:u)", u=uid)
    c.execute(text("DELETE FROM usuarios WHERE id = :u"), {"u": uid})
    assert (_filas(c, uid), _filas(c, otra)) == (0, 1)


@pytest.mark.bd_destructiva
def test_downgrade_to_0012_and_back(motor, url_de_pruebas):  # noqa: F811
    try:
        _alembic(command.downgrade, "0012_ofertas_notion_lapida", url_de_pruebas)
        assert "ficha_usuaria" not in inspect(motor).get_table_names()
        _alembic(command.upgrade, "head", url_de_pruebas)
        assert "ficha_usuaria" in inspect(motor).get_table_names()
    finally:
        _alembic(command.upgrade, "head", url_de_pruebas)


@pytest.mark.bd_destructiva
def test_downgrade_refuses_when_two_accounts_have_a_row(motor, url_de_pruebas):  # noqa: F811
    with motor.begin() as conexion:
        dos = [_usuario(conexion), _usuario(conexion)]
        for uid in dos:
            _ficha(conexion, uid)
    try:
        with pytest.raises(RuntimeError, match="more than one user"):
            _alembic(command.downgrade, "0012_ofertas_notion_lapida", url_de_pruebas)
    finally:
        _alembic(command.upgrade, "head", url_de_pruebas)
        with motor.begin() as conexion:
            conexion.execute(text("DELETE FROM usuarios WHERE id = ANY(:u)"), {"u": dos})
