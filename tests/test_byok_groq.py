"""BYOK con Groq: su clave `gsk_` genera igual que la de Anthropic y sin tocar claves de la duena."""
import pytest

import byok
import llm
from test_llm_invitada import AnthropicFalso, RespuestaHttp, entorno  # noqa: F401

CLAVE_GROQ = "gsk_clave-propia-de-ana"


# --- llm: la cadena con clave propia de Groq -----------------------------------------------------

@pytest.fixture
def http(monkeypatch):
    llamadas = []

    def post(url, **kwargs):
        llamadas.append({"url": url, **kwargs})
        return RespuestaHttp({"choices": [{"message": {"content": "de groq propia"}}],
                              "usage": {"prompt_tokens": 21, "completion_tokens": 9}})
    monkeypatch.setattr(llm.requests, "post", post)
    return llamadas


def test_groq_own_key_goes_to_groq_with_her_key_and_the_project_groq_model(http):
    r = llm.call_llm_invitada("prompt", model="modelo-cv", max_tokens=1500, api_key=CLAVE_GROQ, proveedor="groq")
    assert (r.contenido, r.modelo) == ("de groq propia", llm.GROQ_MODEL)
    (llamada,) = http
    assert "api.groq.com" in llamada["url"]
    assert llamada["headers"]["Authorization"] == f"Bearer {CLAVE_GROQ}"
    assert llamada["json"]["model"] == llm.GROQ_MODEL == "openai/gpt-oss-120b"
    assert llamada["json"]["max_tokens"] == 1500
    assert AnthropicFalso.construidos == []        # Claude (the owner's) never touched


def test_groq_own_key_failure_raises_without_any_fallback(monkeypatch):
    urls = []

    def post(url, **kwargs):
        urls.append(kwargs["headers"]["Authorization"])
        return RespuestaHttp({}, 401)
    monkeypatch.setattr(llm.requests, "post", post)
    with pytest.raises(RuntimeError, match="clave propia"):
        llm.call_llm_invitada("prompt", max_tokens=4096, api_key=CLAVE_GROQ, proveedor="groq")
    assert urls == [f"Bearer {CLAVE_GROQ}"]         # one attempt, only with her key
    assert AnthropicFalso.construidos == []         # no owner Claude fallback


def test_groq_error_message_does_not_leak_her_key(monkeypatch):
    def post(url, **kwargs):
        raise RuntimeError(f"401 con {CLAVE_GROQ}")
    monkeypatch.setattr(llm.requests, "post", post)
    with pytest.raises(RuntimeError) as e:
        llm.call_llm_invitada("prompt", api_key=CLAVE_GROQ, proveedor="groq")
    assert CLAVE_GROQ not in str(e.value)


def test_groq_provider_without_a_key_fails_closed_and_never_uses_the_owner_groq_key(http):
    with pytest.raises(RuntimeError):
        llm.call_llm_invitada("prompt", api_key=None, proveedor="groq")
    assert http == [] and AnthropicFalso.construidos == []


# --- byok: precedencia y proveedor -----------------------------------------------------------------

class RepoFalso:
    def __init__(self, claves, reciente=None):
        self.claves, self._reciente = claves, reciente

    def tiene_clave_api(self, proveedor):
        return proveedor in self.claves

    def obtener_clave_api(self, proveedor):
        return self.claves[proveedor]

    def proveedor_de_clave_reciente(self):
        return self._reciente

    def consumir_trial(self):
        return False


def test_a_user_with_only_a_groq_key_resolves_to_groq():
    r = byok.resolver_generacion(RepoFalso({"groq": CLAVE_GROQ}, "groq"), None)
    assert (r["modo"], r["proveedor"], r["clave"]) == ("key", "groq", CLAVE_GROQ)


def test_a_user_with_only_an_anthropic_key_resolves_to_anthropic():
    r = byok.resolver_generacion(RepoFalso({"anthropic": "sk-ant-x"}, "anthropic"), None)
    assert (r["modo"], r["proveedor"], r["clave"]) == ("key", "anthropic", "sk-ant-x")


def test_with_both_keys_the_most_recently_saved_wins():
    claves = {"anthropic": "sk-ant-x", "groq": CLAVE_GROQ}
    assert byok.resolver_generacion(RepoFalso(claves, "groq"), None)["proveedor"] == "groq"
    assert byok.resolver_generacion(RepoFalso(claves, "anthropic"), None)["proveedor"] == "anthropic"


def test_without_any_key_it_falls_to_the_trial_or_denial():
    r = byok.resolver_generacion(RepoFalso({}, None), None)
    assert r["modo"] == "denegado" and r["clave"] is None


def test_the_default_provider_stays_anthropic_for_old_callers():
    r = byok.resolver_generacion(RepoFalso({"groq": CLAVE_GROQ}, "groq"))
    assert r["modo"] == "denegado"                  # asked for anthropic only; she has none


# --- messages ----------------------------------------------------------------------------------------

PROHIBIDAS = ("plan", "suscripción", "suscripcion", "pago", "precio")
FRASE_CLAVE = ("Si quieres seguir ahora sin pagar, crea una clave gratuita de Groq y añádela en tu panel, "
               "en Cuenta → Tu clave de IA: esas generaciones usan tu clave y no cuentan en esta cuota.")


def test_mcp_quota_message_is_exact_and_tells_about_the_free_groq_key():
    from mcp_remoto import errores
    texto = errores.mensaje("cuota_agotada", se_renueva="2030-02-01T00:00:00+00:00")
    assert texto == ("Has llegado al límite de tu cuota de este mes. Se renueva el 01/02/2030. " + FRASE_CLAVE)


def test_mcp_global_cap_message_also_points_to_the_own_key():
    from mcp_remoto import errores
    texto = errores.mensaje("tope_mensual", se_renueva="2030-02-01T00:00:00+00:00")
    assert texto == ("El servicio ha llegado a su límite de gasto de este mes. Se renueva el 01/02/2030. "
                     + FRASE_CLAVE)


@pytest.mark.parametrize("codigo", ["cuota_agotada", "tope_mensual"])
def test_mcp_messages_avoid_forbidden_words(codigo):
    from mcp_remoto import errores
    texto = errores.mensaje(codigo, se_renueva="2030-02-01").lower()
    for p in PROHIBIDAS:
        assert p not in texto


def test_server_quota_messages_are_exact_and_clean():
    import server
    cuota = server._RECHAZOS_DE_CUOTA["cuota"]
    tope = server._RECHAZOS_DE_CUOTA["tope"]
    assert cuota == (429, "Has llegado al límite de tu cuota de este mes. " + FRASE_CLAVE)
    assert tope == (429, "El servicio ha llegado a su límite de gasto de este mes. " + FRASE_CLAVE)
    for _, texto in (cuota, tope):
        assert not any(p in texto.lower() for p in PROHIBIDAS)
