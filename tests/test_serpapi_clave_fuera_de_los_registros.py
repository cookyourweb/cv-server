"""SerpApi only takes its key as a query parameter, so the key is part of the request URL.

When the call fails, `requests` builds an HTTPError whose message carries that full URL.
Logging the raw exception wrote the key into the logs (the same leak as Gemini on
2-oct-2026, see tests/test_claves_fuera_de_los_registros.py). No network: requests.get is
replaced by a fake that fails the way the real one does.
"""
import logging

import requests

import real_jobs

CLAVE = "clave-serpapi-que-no-debe-salir"


def _falla_con_la_url(url, params=None, **kwargs):
    respuesta = requests.Response()
    respuesta.status_code = 401
    respuesta.url = f"{url}?engine=google_jobs&api_key={params['api_key']}"
    raise requests.HTTPError(f"401 Client Error: Unauthorized for url: {respuesta.url}",
                             response=respuesta)


def test_a_failing_serpapi_call_never_logs_the_key(monkeypatch, caplog):
    monkeypatch.setattr(real_jobs.requests, "get", _falla_con_la_url)

    with caplog.at_level(logging.DEBUG):
        ofertas = real_jobs.buscar_google_jobs("python", api_key=CLAVE)

    assert ofertas == []
    assert CLAVE not in caplog.text


def test_the_log_still_says_what_failed(monkeypatch, caplog):
    monkeypatch.setattr(real_jobs.requests, "get", _falla_con_la_url)

    with caplog.at_level(logging.DEBUG):
        real_jobs.buscar_google_jobs("python", api_key=CLAVE)

    assert "HTTPError" in caplog.text
    assert "401" in caplog.text


# ── The other providers in real_jobs: same rule, log the type, never the message ────────
# Adzuna does carry its keys in the URL, and in any case an exception message is third-party text: it can carry
# a URL, a header or response content. The SerpApi leak came from exactly that pattern.

import pytest

SECRETO = "texto-que-no-debe-salir"


def _falla(*args, **kwargs):
    raise requests.ConnectionError(f"Max retries exceeded with url: /x?token={SECRETO}")


@pytest.mark.parametrize("llamar", [
    lambda: real_jobs.buscar_adzuna("python"),
    lambda: real_jobs.rankear_con_groq([{"titulo": f"Dev {i}", "empresa": "X"} for i in range(3)],
                                       top_n=1, api_key="k", model="m"),  # more offers than top_n, or no call
], ids=["adzuna", "groq"])
def test_no_provider_failure_logs_the_exception_message(monkeypatch, caplog, llamar):
    monkeypatch.setenv("ADZUNA_APP_ID", "id")  # without keys Adzuna would return before failing
    monkeypatch.setenv("ADZUNA_APP_KEY", "key")
    monkeypatch.setattr(real_jobs.requests, "get", _falla)
    monkeypatch.setattr(real_jobs.requests, "post", _falla)

    with caplog.at_level(logging.DEBUG):
        llamar()

    assert SECRETO not in caplog.text
    assert "ConnectionError" in caplog.text


def test_urllib3_never_logs_request_urls():
    """At DEBUG urllib3 logs 'GET /search?...&api_key=...'. Pinned to WARNING on import."""
    import privacidad  # noqa: F401  (configures the third-party loggers)

    assert logging.getLogger("urllib3").level >= logging.WARNING  # its own level, not the inherited one
