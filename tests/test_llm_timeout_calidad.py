"""The quality layer (CV and letter) must give up on Claude in time for the fallback to run.

Render serves Flask with gunicorn `--timeout 120`. The Anthropic SDK default is 600 s per
attempt plus 2 retries, so a hung Claude call got the worker killed before
`call_llm_calidad` could fall back to Groq. The client must be built with a bounded timeout
and no SDK retries, on both paths: the owner's shared client and a BYOK key.
No network: `anthropic.Anthropic` is replaced by a fake.
"""
from types import SimpleNamespace

import pytest

import llm

GUNICORN_TIMEOUT_S = 120


class AnthropicFalso:
    construidos: list = []

    def __init__(self, **kwargs):
        type(self).construidos.append(kwargs)
        self.messages = SimpleNamespace(create=lambda **_: SimpleNamespace(
            content=[SimpleNamespace(type="text", text="cv")],
            usage=SimpleNamespace(input_tokens=1, output_tokens=1)))


@pytest.fixture(autouse=True)
def anthropic_falso(monkeypatch):
    AnthropicFalso.construidos = []
    monkeypatch.setattr(llm.anthropic, "Anthropic", AnthropicFalso)
    monkeypatch.setattr(llm, "_anthropic_client", None)
    monkeypatch.setattr(llm, "CLAUDE_API_KEY", "clave-de-prueba")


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


def test_timeout_leaves_room_for_the_fallback_inside_gunicorn_limit():
    # Claude's budget plus a Groq answer must fit before gunicorn kills the worker.
    assert llm.TIMEOUT_CALIDAD_S + 30 <= GUNICORN_TIMEOUT_S
