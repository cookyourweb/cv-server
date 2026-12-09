"""BYOK con Groq de punta a punta: puerta real (BD real), cadena y guardrails con modelos falsos."""
import base64
import os

import pytest
from test_ruta_cuota import (  # noqa: F401
    MODELO, LLMFalso, _libro, _libro_id, _post, _sembrar, ana, cadenas, cliente, entorno, llm_falso, migrado,
    par, personas, bd,
)
from test_guardrails_traducido import PERFIL_BASE

import base_de_datos
import cuota
import server as srv
from drive import MasterCV
from llm import RespuestaLLM
from repositorio import RepositorioDeUsuaria

pytestmark = pytest.mark.bd

RUTAS = ["/generar-carta", "/generar-cv"]
GSK = "gsk_clave-propia-de-ana"
SK = "sk-ant-clave-propia-de-ana"


@pytest.fixture(autouse=True)
def cifrado(monkeypatch):
    monkeypatch.setenv("BYOK_CLAVES", "1:" + base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("BYOK_CLAVE_ACTIVA", "1")


def _guardar(persona, proveedor, clave):
    with base_de_datos.transaccion() as c:
        RepositorioDeUsuaria(c, _libro_id(persona)).guardar_clave_api(proveedor, clave)


@pytest.mark.parametrize("ruta", RUTAS)
def test_a_groq_only_user_generates_with_her_groq_key_even_with_the_quota_exhausted(ana, cadenas, ruta):
    duena, invitada = cadenas
    _guardar(ana, "groq", GSK)
    _sembrar(ana, "8")
    antes = _libro(ana)
    estado, cuerpo = _post(ruta, ana)
    assert estado == 200, cuerpo
    (llamada,) = invitada.llamadas
    assert llamada["api_key"] == GSK and llamada["proveedor"] == "groq"
    assert duena.llamadas == [] and _libro(ana) == antes


@pytest.mark.parametrize("ruta", RUTAS)
def test_a_groq_user_skips_the_owner_global_cap_and_leaves_no_row(ana, cadenas, monkeypatch, ruta):
    from decimal import Decimal
    duena, invitada = cadenas
    monkeypatch.setattr(cuota, "TOPE_EUR", Decimal("0.0001"))
    _guardar(ana, "groq", GSK)
    assert _post(ruta, ana)[0] == 200
    assert len(invitada.llamadas) == 1 and duena.llamadas == [] and _libro(ana) == []


@pytest.mark.parametrize("ruta", RUTAS)
def test_when_her_groq_key_fails_it_is_a_503_and_nothing_falls_back(ana, monkeypatch, ruta):
    duena = LLMFalso()
    invitada = LLMFalso(error=RuntimeError("La clave propia no es válida o la llamada falló"))
    monkeypatch.setattr(srv, "call_llm_calidad", duena)
    monkeypatch.setattr(srv, "call_llm_invitada", invitada)
    _guardar(ana, "groq", GSK)
    estado, cuerpo = _post(ruta, ana)
    assert estado == 503 and "clave propia" in cuerpo["error"]
    assert duena.llamadas == [] and len(invitada.llamadas) == 1 and _libro(ana) == []


@pytest.mark.parametrize("ruta", RUTAS)
def test_with_both_keys_the_last_saved_one_is_used(ana, cadenas, ruta):
    _, invitada = cadenas
    _guardar(ana, "anthropic", SK)
    _guardar(ana, "groq", GSK)
    assert _post(ruta, ana)[0] == 200
    assert (invitada.llamadas[-1]["proveedor"], invitada.llamadas[-1]["api_key"]) == ("groq", GSK)
    _guardar(ana, "anthropic", SK)          # she saves Anthropic again: now it is the chosen one
    assert _post(ruta, ana)[0] == 200
    assert (invitada.llamadas[-1]["proveedor"], invitada.llamadas[-1]["api_key"]) == ("anthropic", SK)


@pytest.mark.parametrize("ruta", RUTAS)
def test_an_anthropic_key_still_goes_through_the_anthropic_chain(ana, cadenas, ruta):
    _, invitada = cadenas
    _guardar(ana, "anthropic", SK)
    assert _post(ruta, ana)[0] == 200
    assert invitada.llamadas[0]["proveedor"] == "anthropic" and invitada.llamadas[0]["api_key"] == SK


def test_the_cv_guardrails_run_on_a_groq_generated_cv(ana, monkeypatch):
    """Quality guardrails do not depend on the provider: an invented figure from Groq is reported."""
    monkeypatch.setattr(srv, "leer_cv_master_desde_drive",
                        lambda u, i: MasterCV(PERFIL_BASE + "\nFrontend. React.", "https://d/es"))
    visto = []
    revisar = srv.guardrails.revisar
    monkeypatch.setattr(srv.guardrails, "revisar",
                        lambda *a, **k: visto.append(a[2]) or revisar(*a, **k))
    cv_groq = ("HEADLINE: Frontend\nExperiencia\nReduje los costes un 9731% con React.")
    monkeypatch.setattr(srv, "call_llm_invitada",
                        lambda p, **kw: RespuestaLLM(cv_groq, "openai/gpt-oss-120b", 900, 400))
    _guardar(ana, "groq", GSK)
    estado, cuerpo = _post("/generar-cv", ana)
    assert estado == 200, cuerpo
    assert srv.guardrails.CV in visto
    assert any("9731" in str(c) for c in cuerpo["cifras_no_respaldadas"])


# --- GET /clave-api: the panel asks without a provider and must see a Groq key too ----------------

@pytest.fixture
def api_como_ana(ana):
    import api
    from fastapi.testclient import TestClient
    api.app.dependency_overrides[api.get_current_user] = lambda: (None, _libro_id(ana))
    yield TestClient(api.app)
    api.app.dependency_overrides.clear()


def test_the_key_status_without_provider_sees_a_groq_only_key(ana, api_como_ana):
    assert api_como_ana.get("/clave-api").json()["configurada"] is False
    _guardar(ana, "groq", GSK)
    cuerpo = api_como_ana.get("/clave-api").json()
    assert cuerpo["configurada"] is True and cuerpo["proveedor"] == "groq"


def test_the_key_status_with_an_explicit_provider_is_still_per_provider(ana, api_como_ana):
    _guardar(ana, "groq", GSK)
    assert api_como_ana.get("/clave-api?proveedor=anthropic").json()["configurada"] is False
    assert api_como_ana.get("/clave-api?proveedor=groq").json()["configurada"] is True
