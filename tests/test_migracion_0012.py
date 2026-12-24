"""Migration 0012_ofertas_notion_lapida: a linked personal row can be deleted (D21).

0011 nulls the bridge columns on delete but its CHECK forbade a NULL row that is not ambiguous,
so deleting a copied offer, or the account that owns it, was rejected.
"""
import uuid

import pytest
from alembic import command
from sqlalchemy import text

from repositorio_candidaturas import RepositorioCandidaturas
from test_migracion_0001 import _alembic, _rechaza, _usuario, c, motor  # noqa: F401
from test_migracion_0011 import _oferta, _personal

pytestmark = pytest.mark.bd


def _enlazar(c, usuario, fila):  # noqa: F811
    pagina = uuid.uuid4().hex
    c.execute(text("INSERT INTO ofertas_notion (notion_page_id, usuario_id, oferta_usuaria_id) "
                   "VALUES (:p, :u, :f)"), {"p": pagina, "u": usuario, "f": fila})
    return pagina


def _enlace(c, pagina):  # noqa: F811
    fila = c.execute(text("SELECT usuario_id, oferta_usuaria_id, ambigua FROM ofertas_notion "
                          "WHERE notion_page_id = :p"), {"p": pagina}).one_or_none()
    return None if fila is None else tuple(fila)


def _enlazada(c):  # noqa: F811
    """(user, personal row, Notion page id) of one copied offer."""
    usuario = _usuario(c)
    fila = _personal(c, usuario, _oferta(c))
    return usuario, fila, _enlazar(c, usuario, fila)


LAPIDA = (None, None, False)


def test_deleting_a_linked_personal_row_leaves_the_page_as_a_tombstone(c):  # noqa: F811
    _, fila, pagina = _enlazada(c)
    c.execute(text("DELETE FROM ofertas_usuaria WHERE id = :f"), {"f": fila})
    assert _enlace(c, pagina) == LAPIDA


def test_the_panel_delete_works_on_a_copied_offer(c):  # noqa: F811
    usuario, fila, pagina = _enlazada(c)
    assert RepositorioCandidaturas(c, usuario).eliminar(fila) is True
    assert _enlace(c, pagina) == LAPIDA


def test_deleting_an_account_with_copied_offers_keeps_no_trace_of_the_user(c):  # noqa: F811
    usuario, _, pagina = _enlazada(c)
    otra, fila_de_otra, pagina_de_otra = _enlazada(c)
    c.execute(text("DELETE FROM usuarios WHERE id = :u"), {"u": usuario})
    assert _enlace(c, pagina) == LAPIDA
    assert _enlace(c, pagina_de_otra) == (otra, fila_de_otra, False)


def test_an_ambiguous_page_still_cannot_point_at_a_row(c):  # noqa: F811
    usuario = _usuario(c)
    fila = _personal(c, usuario, _oferta(c))
    _rechaza(c, "INSERT INTO ofertas_notion (notion_page_id, usuario_id, oferta_usuaria_id, ambigua) "
                "VALUES (:p, :u, :f, true)", p=uuid.uuid4().hex, u=usuario, f=fila)


# --- round trip ---------------------------------------------------------------------------------

ANTES = "0011_catalogo_y_capa_usuaria"


def _limpiar(motor, usuario, oferta, paginas):  # noqa: F811
    with motor.begin() as conexion:
        conexion.execute(text("DELETE FROM ofertas_notion WHERE notion_page_id = ANY(:p)"), {"p": paginas})
        conexion.execute(text("DELETE FROM usuarios WHERE id = :u"), {"u": usuario})
        conexion.execute(text("DELETE FROM ofertas WHERE id = :o"), {"o": oferta})


@pytest.fixture
def copiada(motor):  # noqa: F811
    """A committed linked offer (the round trips run outside the test transaction)."""
    with motor.begin() as conexion:
        usuario = _usuario(conexion)
        oferta = _oferta(conexion)
        fila = _personal(conexion, usuario, oferta)
        pagina = _enlazar(conexion, usuario, fila)
    yield usuario, fila, pagina
    _limpiar(motor, usuario, oferta, [pagina])


@pytest.mark.bd_destructiva
def test_downgrade_to_0011_keeps_the_links_and_brings_the_old_check_back(motor, url_de_pruebas, copiada):  # noqa: F811
    usuario, fila, pagina = copiada
    try:
        _alembic(command.downgrade, ANTES, url_de_pruebas)
        with motor.connect() as conexion:
            assert _enlace(conexion, pagina) == (usuario, fila, False)
            _rechaza(conexion, "INSERT INTO ofertas_notion (notion_page_id) VALUES (:p)", p=uuid.uuid4().hex)
        _alembic(command.upgrade, "head", url_de_pruebas)
        with motor.connect() as conexion:
            assert _enlace(conexion, pagina) == (usuario, fila, False)
    finally:
        _alembic(command.upgrade, "head", url_de_pruebas)


@pytest.mark.bd_destructiva
def test_downgrade_refuses_while_there_are_tombstones(motor, url_de_pruebas, copiada):  # noqa: F811
    _, fila, pagina = copiada
    with motor.begin() as conexion:
        conexion.execute(text("DELETE FROM ofertas_usuaria WHERE id = :f"), {"f": fila})
    try:
        with pytest.raises(RuntimeError, match="1 page.*deleted"):
            _alembic(command.downgrade, ANTES, url_de_pruebas)
        with motor.connect() as conexion:
            assert _enlace(conexion, pagina) == LAPIDA
    finally:
        _alembic(command.upgrade, "head", url_de_pruebas)
