"""POST /extraccion with her own key (D38): who pays each run. No database, no Drive, no LLM.

Every rule runs against both apps, over the fake world of the D37 tests.
"""
import logging
from types import SimpleNamespace

import pytest
from test_extraccion_desde_drive import (CV_EN, DUENA, INVITADA, PROPUESTA, UID, _subido, extraer,  # noqa: F401
                                         mundo)

import llm
import privacidad

CLAVE_ANTHROPIC, CLAVE_GROQ = "sk-ant-CENTINELA-SECRETA", "gsk_CENTINELA-SECRETA"
PROPUESTA_SUBIDA = (200, {"estado": "propuesta", "propuestas": PROPUESTA, "fuente": "subido"})


@pytest.fixture
def invitada(mundo):
    """A guest with an uploaded CV: not an owner, not exempt."""
    mundo.email = INVITADA
    mundo.subido = _subido("Frontend developer\nSUBIDO-CENTINELA")
    return mundo


def _manual(motivo, **extra):
    return 200, {"estado": "manual", "motivo": motivo, **extra}


@pytest.mark.parametrize("proveedor, clave", [("anthropic", CLAVE_ANTHROPIC), ("groq", CLAVE_GROQ)])
def test_with_her_key_the_run_is_hers(extraer, invitada, proveedor, clave):
    invitada.claves = {proveedor: clave}
    assert extraer() == PROPUESTA_SUBIDA
    assert invitada.llamadas_con_su_clave == [(proveedor, clave)]
    assert invitada.prompts == []  # the owner's chain is never called
    assert invitada.origenes == ["propia"] and invitada.cierres == ["completada"]


def test_the_key_saved_last_wins_like_in_generation(extraer, invitada):
    invitada.claves = {"anthropic": CLAVE_ANTHROPIC, "groq": CLAVE_GROQ}
    extraer()
    assert invitada.llamadas_con_su_clave == [("groq", CLAVE_GROQ)]


def test_her_key_does_not_need_the_owners_extraction_key(extraer, invitada, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_CLAVE_ALTA")
    invitada.claves = {"groq": CLAVE_GROQ}
    assert extraer() == PROPUESTA_SUBIDA


def test_without_a_key_it_is_the_welcome_use(extraer, invitada):
    assert extraer() == PROPUESTA_SUBIDA
    assert invitada.origenes == ["bienvenida"] and len(invitada.prompts) == 1
    assert invitada.llamadas_con_su_clave == []


@pytest.mark.parametrize("motivo", ["ya_usada", "tope"])
def test_a_refused_welcome_use_says_her_key_would_do_it(extraer, invitada, motivo):
    invitada.rechazo = motivo
    assert extraer() == _manual(motivo, puede_con_su_clave=True)


def test_other_refusals_do_not_offer_the_key(extraer, invitada):
    invitada.rechazo = "desactivada"
    assert extraer() == _manual("desactivada")


def test_the_per_user_rate_limit_is_passed_through(extraer, invitada):
    invitada.claves, invitada.rechazo = {"groq": CLAVE_GROQ}, "demasiadas_lecturas"
    assert extraer() == _manual("demasiadas_lecturas")
    assert invitada.llamadas_con_su_clave == []


@pytest.mark.parametrize("motivo", ["clave_invalida", "limite_de_tu_clave", "proveedor"])
def test_a_failure_of_her_key_never_falls_back_to_the_owner(extraer, invitada, caplog, motivo):
    invitada.claves = {"anthropic": CLAVE_ANTHROPIC}
    invitada.fallo_clave = llm.FalloDeClavePropia(motivo)
    with caplog.at_level(logging.DEBUG):
        assert extraer() == _manual(motivo)
    assert invitada.prompts == [] and invitada.cierres == ["fallida"]
    registros = privacidad.volcar_registros(caplog.records)
    assert "CENTINELA" not in registros


def test_an_unexpected_error_with_her_key_is_proveedor_and_leaks_nothing(extraer, invitada, caplog):
    invitada.claves = {"anthropic": CLAVE_ANTHROPIC}
    invitada.fallo_clave = RuntimeError(f"boom {CLAVE_ANTHROPIC} SUBIDO-CENTINELA")
    with caplog.at_level(logging.DEBUG):
        assert extraer() == _manual("proveedor")
    assert "CENTINELA" not in privacidad.volcar_registros(caplog.records) and invitada.prompts == []


def test_a_stored_key_that_cannot_be_read_is_clave_invalida(extraer, invitada):
    invitada.claves, invitada.clave_ilegible = {"groq": CLAVE_GROQ}, True
    assert extraer() == _manual("clave_invalida")
    assert invitada.prompts == [] and invitada.reservas == [] and invitada.llamadas_con_su_clave == []


def test_the_run_is_audited_without_the_key_or_the_email(extraer, invitada, caplog):
    invitada.claves = {"groq": CLAVE_GROQ}
    with caplog.at_level(logging.INFO):
        extraer()
    registros = privacidad.volcar_registros(caplog.records)
    assert "byok-audit provider=groq mode=key" in registros
    assert "CENTINELA" not in registros and INVITADA not in registros


@pytest.mark.parametrize("propia", [True, False])
def test_consent_stays_mandatory(extraer, invitada, propia):
    invitada.claves, invitada.consentimiento = {"groq": CLAVE_GROQ} if propia else {}, False
    assert extraer() == (403, {"ok": False, "error": "consentimiento necesario"})
    assert invitada.llamadas_con_su_clave == [] and invitada.prompts == []


def test_the_kill_switch_stops_her_key_too(extraer, invitada):
    invitada.claves, invitada.apagada = {"groq": CLAVE_GROQ}, True
    assert extraer() == _manual("desactivada")
    assert invitada.llamadas_con_su_clave == []


# --- owners ---------------------------------------------------------------------------------------

def test_an_exempt_email_runs_outside_the_limits_on_the_server_key(extraer, mundo):
    mundo.subido = _subido("Frontend developer")
    assert mundo.email == DUENA
    assert extraer() == PROPUESTA_SUBIDA
    assert mundo.origenes == ["exenta"] and len(mundo.prompts) == 1


def test_an_account_with_an_exempt_mailbox_is_exempt(extraer, invitada):
    invitada.buzon_exento = True
    extraer()
    assert invitada.origenes == ["exenta"]


def test_an_exempt_user_with_a_key_pays_it_herself_like_in_generation(extraer, mundo):
    mundo.subido, mundo.claves = _subido("Frontend developer"), {"groq": CLAVE_GROQ}
    extraer()
    assert mundo.origenes == ["propia"] and mundo.prompts == []


def test_byok_propietarias_always_uses_the_server_key_like_in_generation(extraer, invitada, monkeypatch):
    monkeypatch.setenv("BYOK_PROPIETARIAS", INVITADA)
    invitada.claves = {"groq": CLAVE_GROQ}
    assert extraer() == PROPUESTA_SUBIDA
    assert invitada.origenes == ["exenta"] and invitada.llamadas_con_su_clave == []
    assert len(invitada.prompts) == 1


def test_her_key_reads_the_drive_master_when_her_account_may(extraer, mundo):
    mundo.claves = {"groq": CLAVE_GROQ}
    assert extraer()[1]["fuente"] == "drive"
    assert mundo.origenes == ["propia"]
