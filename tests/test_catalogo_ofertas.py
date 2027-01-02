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


# Adzuna puts a session code in every link (`?se=...`) and it changes on each API call. On
# 1 and 2 Jan 2027 the same GFT offer was stored twice because its key changed with it.

def test_the_same_adzuna_offer_fetched_twice_has_one_key():
    ayer = "https://www.adzuna.es/land/ad/6025758008?se=PFdcTcQF8hGRdehcR2n-&utm_medium=api"
    hoy = "https://www.adzuna.es/land/ad/6025758008?se=mmk7y4IG8hGRdehcR2n-&utm_medium=api"
    assert normalizar_url(ayer) == normalizar_url(hoy) == "https://adzuna.es/land/ad/6025758008"


def test_two_different_adzuna_offers_keep_different_keys():
    assert normalizar_url("https://www.adzuna.es/land/ad/1?se=a") != normalizar_url(
        "https://www.adzuna.es/land/ad/2?se=a")


def test_a_se_parameter_outside_adzuna_is_kept():
    # On another site `se` may be what tells two offers apart.
    assert normalizar_url("https://empleo.example.com/oferta?se=42") == "https://empleo.example.com/oferta?se=42"
