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
