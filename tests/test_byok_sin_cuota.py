"""BYOK: generating with HER OWN active key costs the owner nothing, so it skips the owner's quota
and the owner's global cap (decision of 9-dic, ADR-010). The trial (owner-paid) still counts.

Same harness as test_ruta_cuota: real PostgreSQL, fake models, Flask client. The resolver is faked
to say which mode the user is in; everything after it (quota, ledger, chains) is real.
"""
from decimal import Decimal

import pytest
from test_ruta_cuota import (  # noqa: F401
    MODELO, LLMFalso, _libro, _post, _sembrar, ana, cadenas, cliente, entorno, llm_falso, migrado, par,
    personas, bd,
)

import byok
import cuota
import server as srv

pytestmark = pytest.mark.bd

RUTAS = ["/generar-carta", "/generar-cv"]
CLAVE_PROPIA = "sk-ant-clave-propia-de-ana"


def _modo(monkeypatch, modo, clave=CLAVE_PROPIA):
    monkeypatch.setattr(byok, "resolver_generacion_por_email",
                        lambda email, conexion, proveedor="anthropic": {
                            "permitido": True, "modo": modo, "clave": clave if modo == "key" else None,
                            "motivo": None})


@pytest.mark.parametrize("ruta", RUTAS)
def test_own_key_generates_even_when_her_quota_is_exhausted_and_leaves_no_row(ana, cadenas, monkeypatch, ruta):
    duena, invitada = cadenas
    _sembrar(ana, "8")
    antes = _libro(ana)
    _modo(monkeypatch, "key")
    estado, cuerpo = _post(ruta, ana)
    assert estado == 200, cuerpo
    assert len(invitada.llamadas) == 1 and invitada.llamadas[0]["api_key"] == CLAVE_PROPIA
    assert duena.llamadas == []
    assert _libro(ana) == antes


@pytest.mark.parametrize("ruta", RUTAS)
def test_own_key_generates_when_the_owner_global_cap_is_exhausted(ana, cadenas, monkeypatch, ruta):
    duena, invitada = cadenas
    monkeypatch.setattr(cuota, "TOPE_EUR", Decimal("0.0001"))
    _modo(monkeypatch, "key")
    estado, _ = _post(ruta, ana)
    assert estado == 200 and len(invitada.llamadas) == 1 and duena.llamadas == []
    assert _libro(ana) == []


@pytest.mark.parametrize("ruta", RUTAS)
def test_own_key_does_not_move_her_units_nor_the_owner_spend(ana, cadenas, monkeypatch, ruta):
    _modo(monkeypatch, "key")
    from sqlalchemy import text
    import base_de_datos
    with base_de_datos.transaccion() as c:
        gasto = cuota.gasto_del_mes(c)
    assert _post(ruta, ana)[0] == 200
    with base_de_datos.transaccion() as c:
        assert cuota.gasto_del_mes(c) == gasto
    assert _libro(ana) == []


@pytest.mark.parametrize("ruta", RUTAS)
def test_when_her_own_key_fails_nothing_falls_back_to_the_owner_keys(ana, monkeypatch, ruta):
    duena = LLMFalso()
    invitada = LLMFalso(error=RuntimeError("La clave propia no es válida o la llamada falló"))
    monkeypatch.setattr(srv, "call_llm_calidad", duena)
    monkeypatch.setattr(srv, "call_llm_invitada", invitada)
    _modo(monkeypatch, "key")
    estado, cuerpo = _post(ruta, ana)
    assert estado == 503 and "clave propia" in cuerpo["error"]
    assert duena.llamadas == []                      # the owner's chain (Claude + Groq) never ran
    assert len(invitada.llamadas) == 1               # one attempt, with her key
    assert _libro(ana) == []


@pytest.mark.parametrize("ruta", RUTAS)
def test_an_exempt_user_with_her_own_key_still_uses_her_key_never_the_owner_chain(ana, cadenas, monkeypatch, ruta):
    duena, invitada = cadenas
    monkeypatch.setenv("CUOTA_EXENTAS", ana.email)   # exempt path used to call the owner chain
    _modo(monkeypatch, "key")
    assert _post(ruta, ana)[0] == 200
    assert duena.llamadas == [] and invitada.llamadas[0]["api_key"] == CLAVE_PROPIA


@pytest.mark.parametrize("ruta", RUTAS)
def test_mode_key_without_a_key_value_fails_closed_before_any_model(ana, cadenas, monkeypatch, ruta):
    duena, invitada = cadenas
    _modo(monkeypatch, "key", clave=None)
    monkeypatch.setattr(byok, "resolver_generacion_por_email",
                        lambda *a, **k: {"permitido": True, "modo": "key", "clave": None, "motivo": None})
    estado, _ = _post(ruta, ana)
    assert estado == 503 and duena.llamadas == [] and invitada.llamadas == []


@pytest.mark.parametrize("ruta", RUTAS)
def test_the_free_trial_stays_owner_paid_and_still_counts(ana, cadenas, monkeypatch, ruta):
    duena, invitada = cadenas
    _modo(monkeypatch, "trial")
    assert _post(ruta, ana)[0] == 200
    (fila,) = _libro(ana)
    assert fila.estado == "completada" and fila.unidades > 0
    assert invitada.llamadas[0].get("api_key") is None


@pytest.mark.parametrize("ruta", RUTAS)
def test_the_free_trial_is_refused_when_the_quota_is_exhausted(ana, cadenas, monkeypatch, ruta):
    duena, invitada = cadenas
    _sembrar(ana, "8")
    _modo(monkeypatch, "trial")
    estado, cuerpo = _post(ruta, ana)
    assert estado == 429 and cuerpo["motivo"] == "cuota"
    assert duena.llamadas == [] and invitada.llamadas == []
