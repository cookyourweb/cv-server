"""R23, R37: la huella identifica una oferta repetida sin guardar la oferta.

HMAC con clave del servidor: si la tabla se filtra, nadie puede probar candidatos
("¿se apuntó a esta oferta?") calculando SHA-256 de su propia lista.
"""
import hashlib
import hmac
import logging

import pytest

from mcp_remoto import huella as h

ENTORNO = {"MCP_HUELLA_SECRETO": "clave-del-servidor-de-prueba"}
BASE = ("u-1", "Acme", "Frontend Dev", "Buscamos React y TypeScript", "es")


def calcular(*campos, entorno=ENTORNO):
    return h.huella(*(campos or BASE), entorno=entorno)


# --- normalización ---------------------------------------------------------------------------------
@pytest.mark.parametrize("a,b", [
    ("  Acme  ", "Acme"),                        # recortar
    ("Frontend   Dev", "Frontend Dev"),          # colapsar espacios
    ("Frontend\n\tDev", "Frontend Dev"),         # saltos y tabuladores
    ("Frontend Dev", "Frontend Dev"),       # espacio duro
    ("ACME", "acme"),                            # mayúsculas
    ("Straße", "STRASSE"),                  # casefold, no solo lower
    ("Café", "Café"),                 # NFC: é compuesta vs e + acento
])
def test_trivial_differences_normalise_to_the_same_text(a, b):
    assert h.normalizar(a) == h.normalizar(b)


def test_normalising_is_idempotent_and_keeps_real_words():
    assert h.normalizar("  Hola   Mundo ") == "hola mundo"
    assert h.normalizar(h.normalizar("  Hola   Mundo ")) == "hola mundo"


def test_none_counts_as_empty():
    assert h.normalizar(None) == ""


@pytest.mark.parametrize("campo,otra", [
    (1, "Otra"), (2, "Backend Dev"), (3, "Otra descripcion"),
])
def test_the_same_offer_with_trivial_whitespace_gives_the_same_fingerprint(campo, otra):
    sucia = list(BASE)
    sucia[campo] = "  " + BASE[campo].replace(" ", "   ") + "\n"
    assert calcular(*sucia) == calcular(*BASE)


def test_description_whitespace_and_case_do_not_change_the_fingerprint():
    assert calcular("u-1", "Acme", "Frontend Dev", "Buscamos  REACT\ny TypeScript", "es") == calcular()


# --- cada campo cuenta -------------------------------------------------------------------------------
@pytest.mark.parametrize("posicion,valor", [
    (0, "u-2"), (1, "Otra SL"), (2, "Backend Dev"), (3, "Buscamos Vue"), (4, "en"),
])
def test_each_field_changes_the_fingerprint(posicion, valor):
    campos = list(BASE)
    campos[posicion] = valor
    assert calcular(*campos) != calcular()


def test_the_user_is_part_of_the_fingerprint_so_two_users_never_share_a_job():
    assert calcular("u-1", *BASE[1:]) != calcular("u-2", *BASE[1:])


def test_a_separator_character_cannot_move_a_word_between_fields():
    a = calcular("u", "a\x1fb", "c", "d", "es")
    b = calcular("u", "a", "b\x1fc", "d", "es")
    assert a != b
    assert calcular("u", "ab", "c", "d", "es") != calcular("u", "a", "bc", "d", "es")


def test_the_language_is_normalised_too():
    assert calcular("u-1", "Acme", "Frontend Dev", "Buscamos React y TypeScript", " ES ") == calcular(
        "u-1", "Acme", "Frontend Dev", "Buscamos React y TypeScript", "es")


# --- HMAC y clave -------------------------------------------------------------------------------------
def test_it_is_a_hex_hmac_sha256_with_the_server_key():
    esperado = hmac.new(b"clave-del-servidor-de-prueba",
                        "\x1f".join(["u-1", "acme", "frontend dev", "buscamos react y typescript", "es"]).encode(),
                        hashlib.sha256).hexdigest()
    assert calcular() == esperado


def test_it_is_not_a_plain_sha256_of_the_content():
    plano = hashlib.sha256("\x1f".join(["u-1", "acme", "frontend dev", "buscamos react y typescript", "es"]).encode()).hexdigest()
    assert calcular() != plano


def test_another_key_gives_another_fingerprint():
    assert calcular(entorno={"MCP_HUELLA_SECRETO": "otra-clave"}) != calcular()


@pytest.mark.parametrize("entorno", [{}, {"MCP_HUELLA_SECRETO": ""}, {"MCP_HUELLA_SECRETO": "   "}])
def test_without_a_key_it_fails_closed_naming_only_the_variable(entorno):
    with pytest.raises(h.ErrorHuella) as e:
        calcular(entorno=entorno)
    assert "MCP_HUELLA_SECRETO" in str(e.value)


def test_the_key_is_read_at_call_time(monkeypatch):
    monkeypatch.setenv("MCP_HUELLA_SECRETO", "uno")
    a = h.huella(*BASE)
    monkeypatch.setenv("MCP_HUELLA_SECRETO", "dos")
    assert h.huella(*BASE) != a


def test_neither_the_key_nor_the_content_reach_the_logs(caplog):
    with caplog.at_level(logging.DEBUG):
        calcular()
        with pytest.raises(h.ErrorHuella):
            calcular(entorno={})
    assert "clave-del-servidor-de-prueba" not in caplog.text and "Acme" not in caplog.text


def test_comparison_uses_a_constant_time_check(monkeypatch):
    llamadas = []
    real = hmac.compare_digest
    monkeypatch.setattr(h.hmac, "compare_digest", lambda a, b: llamadas.append(1) or real(a, b))
    assert h.iguales(calcular(), calcular()) is True
    assert h.iguales(calcular(), calcular("u-2", *BASE[1:])) is False
    assert len(llamadas) == 2
