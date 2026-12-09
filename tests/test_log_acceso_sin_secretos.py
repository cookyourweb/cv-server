"""El log de acceso de uvicorn NO debe llevar el query string (R29b, R38).

`/buscar-para-usuaria/progress?token=...` lleva la clave de maquina en la URL. gunicorn no
tenia access log; uvicorn si, y lo escribiria tal cual.
"""
import logging
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

import api

RAIZ = Path(__file__).resolve().parent.parent
SECRETO = "SECRETO-NO-DEBE-SALIR"


def _registro_de_uvicorn(ruta):
    """Un registro igual al que uvicorn emite: args = (cliente, metodo, ruta, version, estado)."""
    return logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 1,
        '%s - "%s %s HTTP/%s" %d', ("127.0.0.1:5000", "GET", ruta, "1.1", 200), None)


def _salida(caplog, ruta):
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="uvicorn.access"):
        logging.getLogger("uvicorn.access").handle(_registro_de_uvicorn(ruta))
    return "\n".join(r.getMessage() for r in caplog.records)


def test_the_query_string_never_reaches_the_access_log(caplog):
    texto = _salida(caplog, f"/buscar-para-usuaria/progress?usuario_id=u&token={SECRETO}")
    assert SECRETO not in texto
    assert "token" not in texto
    assert "/buscar-para-usuaria/progress" in texto
    assert "200" in texto


def test_a_path_without_query_is_left_untouched(caplog):
    assert '"GET /health HTTP/1.1"' in _salida(caplog, "/health")


def test_an_empty_query_marker_is_also_removed(caplog):
    assert "?" not in _salida(caplog, "/health?")


def test_the_filter_is_installed_only_once_even_if_api_is_reloaded():
    import importlib
    importlib.reload(api)
    filtros = [f for f in logging.getLogger("uvicorn.access").filters
               if f.__class__.__name__ == "_QuitarQueryString"]
    assert len(filtros) == 1


def _puerto_libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_a_real_uvicorn_does_not_print_the_secret(tmp_path):
    """De punta a punta: uvicorn de verdad, peticion con token en la URL, y se lee su log."""
    puerto = _puerto_libre()
    entorno = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL",)}
    log = tmp_path / "uvicorn.log"
    with open(log, "w") as salida:
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "api:app", "--host", "127.0.0.1", "--port", str(puerto)],
            cwd=RAIZ, env=entorno, stdout=salida, stderr=subprocess.STDOUT)
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{puerto}/health", timeout=1)
                    break
                except Exception:
                    time.sleep(0.2)
            try:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{puerto}/buscar-para-usuaria/progress?usuario_id=u&token={SECRETO}",
                    timeout=3)
            except Exception:
                pass  # da igual el estado: lo que importa es lo que se loguea
            time.sleep(0.5)
        finally:
            proc.terminate()
            proc.wait(timeout=10)
    texto = log.read_text()
    assert "/buscar-para-usuaria/progress" in texto, texto  # la peticion SI se registro
    assert SECRETO not in texto
