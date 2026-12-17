"""Migration 0010_embeddings_clave_usuaria: embeddings keyed by (usuario_id, notion_page_id).

Schema tests run in a rolled-back transaction; the round trips are destructive (bd_destructiva).
"""
import pytest
from alembic import command
from sqlalchemy import inspect, text

from test_migracion_0001 import _alembic, _usuario, c, motor  # noqa: F401

pytestmark = pytest.mark.bd

VECTOR = "[" + ",".join(["0.1"] * 768) + "]"


def _pk(motor):  # noqa: F811
    return inspect(motor).get_pk_constraint("embeddings_oferta")["constrained_columns"]


def _embedding(conexion, uid, pagina):
    conexion.execute(text(
        "INSERT INTO embeddings_oferta (notion_page_id, usuario_id, modelo, huella, vector) "
        "VALUES (:p, :u, 'm', 'h', CAST(:v AS vector))"), {"p": pagina, "u": uid, "v": VECTOR})


def test_the_key_is_user_and_page(motor):  # noqa: F811
    assert _pk(motor) == ["usuario_id", "notion_page_id"]


def test_two_users_may_store_the_same_page(c):  # noqa: F811
    a, b = _usuario(c), _usuario(c)
    _embedding(c, a, "p-compartida")
    _embedding(c, b, "p-compartida")
    assert c.execute(text("SELECT count(*) FROM embeddings_oferta "
                          "WHERE notion_page_id = 'p-compartida'")).scalar_one() == 2


@pytest.mark.bd_destructiva
def test_downgrade_to_0009_and_back_restores_each_key(motor, url_de_pruebas):  # noqa: F811
    try:
        _alembic(command.downgrade, "0009_trabajos_cv", url_de_pruebas)
        assert _pk(motor) == ["notion_page_id"]
        _alembic(command.upgrade, "head", url_de_pruebas)
        assert _pk(motor) == ["usuario_id", "notion_page_id"]
    finally:
        _alembic(command.upgrade, "head", url_de_pruebas)


@pytest.mark.bd_destructiva
def test_downgrade_refuses_when_a_page_belongs_to_two_users(motor, url_de_pruebas):  # noqa: F811
    with motor.begin() as conexion:
        a, b = _usuario(conexion), _usuario(conexion)
        _embedding(conexion, a, "p-dos")
        _embedding(conexion, b, "p-dos")
    try:
        with pytest.raises(RuntimeError, match="lose data"):
            _alembic(command.downgrade, "0009_trabajos_cv", url_de_pruebas)
        assert _pk(motor) == ["usuario_id", "notion_page_id"]
    finally:
        with motor.begin() as conexion:
            conexion.execute(text("DELETE FROM embeddings_oferta WHERE notion_page_id = 'p-dos'"))
            conexion.execute(text("DELETE FROM usuarios WHERE id IN (:a, :b)"), {"a": a, "b": b})
        _alembic(command.upgrade, "head", url_de_pruebas)
