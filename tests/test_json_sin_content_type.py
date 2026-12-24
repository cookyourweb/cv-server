"""A JSON body without `Content-Type: application/json` gets the same answer as with it.

FastAPI 0.132+ defaults to strict_content_type=True and rejects such a body before reading it.
Flask uses request.get_json(force=True), so the move to FastAPI would silently break any client
(a manual curl, a script) that forgets the header. Found by the reviewer agent on #70.
"""
import pytest
from fastapi.testclient import TestClient

import api
import server

CLAVE = "clave-de-prueba"


@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setattr(server, "CLAVE_MAQUINA", CLAVE)
    return TestClient(api.app, headers={"X-Clave-Maquina": CLAVE})


@pytest.mark.parametrize("ruta", ["/generar-cv", "/generar-carta"])
def test_the_body_is_read_the_same_with_or_without_the_json_header(cliente, ruta):
    cuerpo = {"email": "a@b.c"}  # incomplete on purpose: validation answers before any LLM call

    con = cliente.post(ruta, json=cuerpo)
    sin = cliente.post(ruta, content=b'{"email": "a@b.c"}')

    assert (sin.status_code, sin.json()) == (con.status_code, con.json())
