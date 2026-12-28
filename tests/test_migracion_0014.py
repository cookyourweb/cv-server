"""Migration 0014_extracciones_origen: who paid each extraction (D38)."""
import pytest
from alembic import command
from sqlalchemy import inspect, text

from test_migracion_0001 import _alembic, _rechaza, _usuario, c, motor  # noqa: F401

pytestmark = pytest.mark.bd

FILA = "INSERT INTO extracciones (usuario_id, modelo, estado, estimado_eur, origen) VALUES (:u, 'm', 'completada', 0, :o)"


def test_old_rows_and_old_code_are_the_welcome_use(c):  # noqa: F811
    uid = _usuario(c)
    c.execute(text("INSERT INTO extracciones (usuario_id, modelo, estado, estimado_eur) "
                   "VALUES (:u, 'm', 'completada', 0)"), {"u": uid})
    assert c.execute(text("SELECT origen FROM extracciones WHERE usuario_id = :u"), {"u": uid}).scalar_one() == "bienvenida"


def test_only_the_welcome_use_is_one_per_user(c):  # noqa: F811
    uid = _usuario(c)
    for origen in ("bienvenida", "propia", "propia", "exenta", "exenta"):
        c.execute(text(FILA), {"u": uid, "o": origen})
    _rechaza(c, FILA, u=uid, o="bienvenida")
    _rechaza(c, FILA, u=uid, o="otra")


@pytest.mark.bd_destructiva
def test_downgrade_to_0013_and_back(motor, url_de_pruebas):  # noqa: F811
    with motor.begin() as conexion:
        conexion.execute(text("DELETE FROM extracciones WHERE origen <> 'bienvenida'"))
    try:
        _alembic(command.downgrade, "0013_ficha_usuaria", url_de_pruebas)
        assert "origen" not in {col["name"] for col in inspect(motor).get_columns("extracciones")}
    finally:
        _alembic(command.upgrade, "head", url_de_pruebas)


@pytest.mark.bd_destructiva
def test_downgrade_refuses_with_runs_outside_the_welcome_use(motor, url_de_pruebas):  # noqa: F811
    with motor.begin() as conexion:
        conexion.execute(text("INSERT INTO extracciones (modelo, estado, estimado_eur, origen) "
                              "VALUES ('prueba-0014', 'completada', 0, 'propia')"))
    try:
        with pytest.raises(RuntimeError, match="origen"):
            _alembic(command.downgrade, "0013_ficha_usuaria", url_de_pruebas)
    finally:
        with motor.begin() as conexion:
            conexion.execute(text("DELETE FROM extracciones WHERE modelo = 'prueba-0014'"))
