"""`llm.call_llm_extraccion_con_clave_propia` (D38): her key, one provider, no fallback. No network."""
import logging
from types import SimpleNamespace

import pytest
import requests

import llm
import privacidad

CLAVE = "sk-ant-CENTINELA-SECRETA"


class Espia:
    def __init__(self, error=None):
        self.error, self.clientes, self.mensajes, self.posts = error, [], [], []

    def anthropic(self, **kwargs):
        self.clientes.append(kwargs)

        def create(**pedido):
            self.mensajes.append(pedido)
            if self.error:
                raise self.error
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="[]")],
                                   usage=SimpleNamespace(input_tokens=5, output_tokens=2))
        return SimpleNamespace(messages=SimpleNamespace(create=create))

    def post(self, url, **kwargs):
        self.posts.append((url, kwargs))
        if self.error:
            raise self.error
        return SimpleNamespace(raise_for_status=lambda: None,
                               json=lambda: {"choices": [{"message": {"content": "[]"}}], "usage": {}})


@pytest.fixture
def espia(monkeypatch):
    e = Espia()
    monkeypatch.setattr(llm.anthropic, "Anthropic", e.anthropic)
    monkeypatch.setattr(llm.requests, "post", e.post)
    monkeypatch.setattr(llm, "CLAUDE_API_KEY", "clave-general-de-la-duena")
    monkeypatch.setattr(llm, "GROQ_API_KEY", "groq-de-la-duena")
    monkeypatch.setenv("ANTHROPIC_CLAVE_ALTA", "clave-alta-de-la-duena")
    return e


def _llamar(proveedor, api_key=CLAVE):
    return llm.call_llm_extraccion_con_clave_propia("prompt", model="m", api_key=api_key, proveedor=proveedor)


def test_anthropic_uses_only_her_key(espia):
    r = _llamar("anthropic")
    assert espia.clientes == [{"api_key": CLAVE, "timeout": llm.TIMEOUT_EXTRACCION_S, "max_retries": 0}]
    assert espia.mensajes[0]["max_tokens"] == llm.TOKENS_SALIDA_EXTRACCION and espia.posts == []
    assert (r.modelo, r.tokens_entrada, r.tokens_salida) == ("m", 5, 2)


def test_groq_uses_only_her_key(espia):
    r = _llamar("groq", "gsk_suya")
    (url, pedido), = espia.posts
    assert "groq.com" in url and pedido["headers"]["Authorization"] == "Bearer gsk_suya"
    assert pedido["json"]["max_tokens"] == llm.TOKENS_SALIDA_EXTRACCION
    assert espia.clientes == [] and r.modelo == llm.GROQ_MODEL


def _error_http(estado):
    return requests.HTTPError(f"{estado} for {CLAVE}", response=SimpleNamespace(status_code=estado))


def _error_sdk(estado):
    error = RuntimeError(f"error {CLAVE}")
    error.status_code = estado
    return error


@pytest.mark.parametrize("proveedor, fabrica", [("anthropic", _error_sdk), ("groq", _error_http)])
@pytest.mark.parametrize("estado, motivo", [
    (401, "clave_invalida"), (403, "clave_invalida"), (402, "limite_de_tu_clave"),
    (429, "limite_de_tu_clave"), (500, "proveedor"), (400, "proveedor")])
def test_a_failure_is_classified_and_never_falls_back(espia, caplog, proveedor, fabrica, estado, motivo):
    espia.error = fabrica(estado)
    with caplog.at_level(logging.DEBUG), pytest.raises(llm.FalloDeClavePropia) as fallo:
        _llamar(proveedor)
    assert fallo.value.motivo == motivo
    assert len(espia.mensajes) + len(espia.posts) == 1
    assert "CENTINELA" not in str(fallo.value) + privacidad.volcar_registros(caplog.records)
    assert fallo.value.__cause__ is None and fallo.value.__suppress_context__


def test_a_bug_of_ours_is_not_disguised_as_her_key(espia):
    espia.error = AttributeError("bug")
    with pytest.raises(AttributeError):
        _llamar("anthropic")


@pytest.mark.parametrize("proveedor, api_key", [("anthropic", ""), ("anthropic", None), ("groq", ""),
                                                ("openai", CLAVE)])
def test_without_a_key_or_with_an_unknown_provider_nothing_is_called(espia, proveedor, api_key):
    with pytest.raises(llm.FalloDeClavePropia):
        _llamar(proveedor, api_key)
    assert espia.clientes == [] and espia.posts == []
