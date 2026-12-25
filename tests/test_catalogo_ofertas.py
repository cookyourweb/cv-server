"""Catalogo global de ofertas (F1-3): `normalizar_url` (D5) y `CatalogoOfertas` (R1, R7)."""
import hashlib
import inspect as insp

import pytest

from catalogo_ofertas import CatalogoOfertas, normalizar_url


@pytest.mark.parametrize("entrada, esperada", [
    ("HTTPS://Acme.TEST/Jobs/1", "https://acme.test/jobs/1"),
    ("https://www.acme.test/jobs/1", "https://acme.test/jobs/1"),
    ("https://acme.test/jobs/1#apply", "https://acme.test/jobs/1"),
    ("https://acme.test/jobs/1?utm_source=x&utm_medium=y&fbclid=z&gclid=1", "https://acme.test/jobs/1"),
    ("https://acme.test/jobs?b=2&a=1", "https://acme.test/jobs?a=1&b=2"),
    ("https://acme.test/jobs/1/", "https://acme.test/jobs/1"),
    ("  https://acme.test/jobs/1  ", "https://acme.test/jobs/1"),
    ("https://acme.test/jobs?id=7&utm_campaign=c", "https://acme.test/jobs?id=7"),
])
def test_normalizar_url(entrada, esperada):
    assert normalizar_url(entrada) == esperada


def test_the_same_offer_with_different_decoration_has_one_key():
    a = normalizar_url("https://www.Acme.test/jobs/1/?utm_source=li#x")
    b = normalizar_url("https://acme.test/jobs/1")
    assert a == b


@pytest.mark.parametrize("vacia", [None, "", "   "])
def test_without_url_the_key_is_sin_url_plus_sha256_of_the_identity(vacia):
    clave = normalizar_url(vacia, identidad="Acme|Dev")
    assert clave == "sin-url:" + hashlib.sha256(b"Acme|Dev").hexdigest()


def test_without_url_the_key_is_stable_and_depends_on_the_identity():
    assert normalizar_url(None, identidad="A|x") == normalizar_url("", identidad="A|x")
    assert normalizar_url(None, identidad="A|x") != normalizar_url(None, identidad="B|x")


def test_the_catalog_has_no_listing_method():
    """R7: nothing that enumerates the catalog; it is reached by key only."""
    publicos = {n for n, _ in insp.getmembers(CatalogoOfertas, insp.isfunction) if not n.startswith("_")}
    assert publicos == {"obtener_o_crear", "leer", "huella_de_vector", "vector", "guardar_vector"}  # by id only
