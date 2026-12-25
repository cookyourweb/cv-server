"""The quality layer (CV and letter) must finish, or fail cleanly, before gunicorn kills the worker.

Render serves Flask with gunicorn `--timeout 120`. Two problems, two layers of tests:

1. The Anthropic SDK default is 600 s per attempt plus 2 retries, so a hung Claude call outlived
   the worker. The client is now built with a bounded timeout and no SDK retries.
2. Each fallback link (Groq, Gemini, Claude Haiku) had its own 30 s, and nobody watched the
   sum: 75 + 30 + 30 + 30 = 165 s. The chain now has ONE total budget, and every link waits
   at most what is left of it (deadline propagation).

No network and no real waiting: the SDK client and `requests.post` are fakes, and the clock
is a fake that each hung call advances by exactly the timeout it was given.
"""
from types import SimpleNamespace

import pytest
import requests

import llm

GUNICORN_TIMEOUT_S = 120


class Reloj:
    """A fake monotonic clock. A hung call 'waits' by advancing it by its own timeout."""

    def __init__(self):
        self.ahora = 1000.0

    def __call__(self):
        return self.ahora


class AnthropicFalso:
    construidos: list = []
    llamadas: list = []
    al_crear = None  # set per test: what a create() call does

    def __init__(self, **kwargs):
        type(self).construidos.append(kwargs)
        self.timeout = kwargs.get("timeout", 600)  # the SDK default when none is given
        self.messages = SimpleNamespace(create=self._crear)

    def _crear(self, **kwargs):
        # Like the SDK: a per-request timeout wins over the client's.
        kwargs = {"timeout": self.timeout, **kwargs}
        type(self).llamadas.append(kwargs)
        if type(self).al_crear is not None:
            return type(self).al_crear(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="cv")],
                               usage=SimpleNamespace(input_tokens=1, output_tokens=1))


@pytest.fixture(autouse=True)
def entorno(monkeypatch):
    AnthropicFalso.construidos, AnthropicFalso.llamadas, AnthropicFalso.al_crear = [], [], None
    monkeypatch.setattr(llm.anthropic, "Anthropic", AnthropicFalso)
    monkeypatch.setattr(llm, "_anthropic_client", None)
    monkeypatch.setattr(llm, "CLAUDE_API_KEY", "clave-de-prueba")
    monkeypatch.setattr(llm, "GROQ_API_KEY", "clave-groq")
    monkeypatch.setattr(llm, "GEMINI_API_KEY", "clave-gemini")
    monkeypatch.delenv("LLM_BACKEND", raising=False)


@pytest.fixture
def reloj(monkeypatch):
    r = Reloj()
    monkeypatch.setattr(llm, "_ahora", r)
    return r


@pytest.fixture
def todos_cuelgan(monkeypatch, reloj):
    """Claude and every fallback hang until their timeout. Records who was called, and with what."""
    esperas: list[tuple[str, float]] = []

    def claude_colgado(kwargs):
        esperas.append(("claude", kwargs["timeout"]))
        reloj.ahora += kwargs["timeout"]
        raise ConnectionError("Anthropic no responde")

    def post_colgado(url, **kwargs):
        quien = "groq" if "groq" in url else "gemini" if "googleapis" in url else "haiku"
        esperas.append((quien, kwargs["timeout"]))
        reloj.ahora += kwargs["timeout"]
        raise requests.Timeout(f"{quien} no responde")

    AnthropicFalso.al_crear = claude_colgado
    monkeypatch.setattr(llm.requests, "post", post_colgado)
    return esperas


# ── 1. The client itself: bounded and without SDK retries ─────────────────────

def test_owner_client_has_bounded_timeout_and_no_retries():
    llm.call_claude("prompt", model="claude-x")

    kwargs = AnthropicFalso.construidos[-1]
    assert kwargs.get("max_retries") == 0
    assert kwargs.get("timeout") == llm.TIMEOUT_CALIDAD_S


def test_byok_client_has_bounded_timeout_and_no_retries():
    llm.call_claude("prompt", model="claude-x", api_key="clave-de-la-usuaria")

    kwargs = AnthropicFalso.construidos[-1]
    assert kwargs.get("api_key") == "clave-de-la-usuaria"
    assert kwargs.get("max_retries") == 0
    assert kwargs.get("timeout") == llm.TIMEOUT_CALIDAD_S


# ── 2. The whole chain: one budget, shared by every link ───────────────────────

def test_when_everything_hangs_the_chain_ends_before_gunicorn_kills_the_worker(reloj, todos_cuelgan):
    inicio = reloj.ahora

    with pytest.raises(RuntimeError):
        llm.call_llm_calidad("prompt")

    assert reloj.ahora - inicio <= llm.PRESUPUESTO_CALIDAD_S < GUNICORN_TIMEOUT_S


def test_when_everything_hangs_it_fails_with_a_clear_budget_error(reloj, todos_cuelgan):
    with pytest.raises(llm.PlazoAgotado):
        llm.call_llm_calidad("prompt")


def test_each_fallback_waits_only_what_is_left_of_the_budget(reloj, todos_cuelgan):
    with pytest.raises(RuntimeError):
        llm.call_llm_calidad("prompt")

    restante = llm.PRESUPUESTO_CALIDAD_S
    for quien, espera in todos_cuelgan:
        assert espera <= restante, f"{quien} waited {espera} s with only {restante} s left"
        restante -= espera


def test_a_link_with_too_little_time_left_is_not_even_tried(reloj, todos_cuelgan):
    with pytest.raises(llm.PlazoAgotado):
        llm.call_llm_calidad("prompt")

    # Claude 75 s + Groq (what is left, 25 s) uses up the 100 s: Gemini and Haiku are not called.
    assert [quien for quien, _ in todos_cuelgan] == ["claude", "groq"]


def test_if_claude_hangs_and_groq_answers_the_cv_still_comes_out(monkeypatch, reloj):
    def claude_colgado(kwargs):
        reloj.ahora += kwargs["timeout"]
        raise ConnectionError("Anthropic no responde")

    def groq_responde(url, **kwargs):
        return SimpleNamespace(raise_for_status=lambda: None,
                               json=lambda: {"choices": [{"message": {"content": "cv de groq"}}]})

    AnthropicFalso.al_crear = claude_colgado
    monkeypatch.setattr(llm.requests, "post", groq_responde)

    respuesta = llm.call_llm_calidad("prompt")

    assert respuesta.contenido == "cv de groq"


def test_outside_a_budget_the_cascade_keeps_its_own_30_seconds(monkeypatch, reloj):
    """call_llm is also used directly (RAG, offers). Without a budget nothing changes there."""
    esperas = []

    def groq_responde(url, **kwargs):
        esperas.append(kwargs["timeout"])
        return SimpleNamespace(raise_for_status=lambda: None,
                               json=lambda: {"choices": [{"message": {"content": "ok"}}]})

    monkeypatch.setattr(llm.requests, "post", groq_responde)

    llm.call_llm("prompt")

    assert esperas == [30]


def test_the_budget_does_not_leak_into_later_calls(monkeypatch, reloj, todos_cuelgan):
    with pytest.raises(RuntimeError):
        llm.call_llm_calidad("prompt")
    todos_cuelgan.clear()

    with pytest.raises(RuntimeError):
        llm.call_llm("prompt")  # no budget: every link gets its full 30 s again

    assert [espera for _, espera in todos_cuelgan] == [30, 30, 30]


# ── 3. A hard wall-clock cap: a provider that ignores its own timeout ─────────
# `requests` and httpx time each socket operation, not the whole call: a response that
# drips in can outlive the timeout it was given. These tests use the REAL clock with a
# tiny budget, and providers that block far longer than their timeout.

import threading
import time

PRESUPUESTO_PRUEBA_S = 1.0


@pytest.fixture
def goteo(monkeypatch):
    """Every provider blocks for 5 s whatever timeout it gets. Released at teardown."""
    soltar = threading.Event()
    llamados: list[str] = []

    def bloquea(quien):
        llamados.append(quien)
        soltar.wait(5)
        raise ConnectionError(f"{quien} goteo")

    AnthropicFalso.al_crear = lambda kwargs: bloquea("claude")
    monkeypatch.setattr(llm.requests, "post",
                        lambda url, **kw: bloquea("groq" if "groq" in url else "otro"))
    monkeypatch.setattr(llm, "PRESUPUESTO_CALIDAD_S", PRESUPUESTO_PRUEBA_S)
    monkeypatch.setattr(llm, "TIMEOUT_CALIDAD_S", 0.6)
    monkeypatch.setattr(llm, "ESPERA_MINIMA_S", 0.2)
    yield llamados
    soltar.set()


def test_a_dripping_provider_cannot_hold_the_chain_past_the_budget(goteo):
    inicio = time.monotonic()

    with pytest.raises(RuntimeError):
        llm.call_llm_calidad("prompt")

    assert time.monotonic() - inicio < PRESUPUESTO_PRUEBA_S + 0.3


def test_after_a_dripping_claude_the_fallback_still_gets_its_turn(goteo):
    with pytest.raises(RuntimeError):
        llm.call_llm_calidad("prompt")

    assert goteo[:2] == ["claude", "groq"]


def test_litellm_fallbacks_share_the_same_hard_cap(monkeypatch, goteo):
    import sys
    from types import ModuleType

    falso = ModuleType("litellm")
    falso.completion = lambda **kw: (goteo.append("litellm"), threading.Event().wait(5))
    monkeypatch.setitem(sys.modules, "litellm", falso)
    monkeypatch.setenv("LLM_BACKEND", "litellm")
    inicio = time.monotonic()

    with pytest.raises(RuntimeError):
        llm.call_llm_calidad("prompt")

    assert time.monotonic() - inicio < PRESUPUESTO_PRUEBA_S + 0.3


def test_the_user_is_told_it_was_too_slow_not_to_check_api_keys():
    import server

    mensaje = server._mensaje_de_fallo_llm(llm.PlazoAgotado("sin tiempo"))

    assert "API keys" not in mensaje
    assert "tard" in mensaje.lower()
