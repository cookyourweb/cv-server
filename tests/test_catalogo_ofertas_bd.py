"""CatalogoOfertas contra Postgres: una sola fila por URL normalizada (R1)."""
import pytest
from sqlalchemy import text

from catalogo_ofertas import CatalogoOfertas
from test_migracion_0001 import c, motor  # noqa: F401

pytestmark = pytest.mark.bd


def test_obtener_o_crear_returns_one_row_per_normalized_url(c):  # noqa: F811
    catalogo = CatalogoOfertas(c)
    id1, nueva1 = catalogo.obtener_o_crear("https://www.acme.test/jobs/1?utm_source=a", "Acme", "Dev")
    id2, nueva2 = catalogo.obtener_o_crear("https://acme.test/jobs/1/", "Acme", "Dev")
    assert (nueva1, nueva2) == (True, False)
    assert id1 == id2
    assert c.execute(text("SELECT count(*) FROM ofertas WHERE url_normalizada = 'https://acme.test/jobs/1'")).scalar_one() == 1


def test_first_writer_wins_and_the_row_can_be_read_by_id(c):  # noqa: F811
    catalogo = CatalogoOfertas(c)
    oid, _ = catalogo.obtener_o_crear("https://acme.test/x", "Acme", "Dev", descripcion="primera")
    catalogo.obtener_o_crear("https://acme.test/x", "Otra", "Otro", descripcion="segunda")
    fila = catalogo.leer(oid)
    assert (fila["empresa"], fila["descripcion"]) == ("Acme", "primera")
    assert catalogo.leer("no-es-un-uuid") is None


def test_an_offer_without_url_is_one_row_per_company_and_title(c):  # noqa: F811
    catalogo = CatalogoOfertas(c)
    a, _ = catalogo.obtener_o_crear(None, "Acme", "Dev")
    b, nueva = catalogo.obtener_o_crear("", "Acme", "Dev")
    otra, _ = catalogo.obtener_o_crear(None, "Acme", "QA")
    assert a == b and not nueva and a != otra
