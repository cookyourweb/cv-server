"""Swagger muestra el boton Authorize sin cambiar como se valida el token.

La identidad se sigue sacando de la cabecera Authorization tal cual llega
(misma regla que Flask: `identificar` exige "Bearer <token>").
"""
import pytest
from fastapi.testclient import TestClient

import api


@pytest.fixture
def cliente():
    yield TestClient(api.app)


def test_openapi_declares_a_bearer_security_scheme(cliente):
    esquemas = cliente.get("/openapi.json").json()["components"]["securitySchemes"]

    assert {"type": "http", "scheme": "bearer"}.items() <= next(iter(esquemas.values())).items()


def test_user_routes_require_the_bearer_scheme_in_openapi(cliente):
    rutas = cliente.get("/openapi.json").json()["paths"]

    assert rutas["/yo"]["get"].get("security"), "/yo debe pedir el token en Swagger"
    assert rutas["/cv"]["get"].get("security"), "/cv debe pedir el token en Swagger"


def test_machine_key_routes_do_not_ask_for_the_user_token(cliente):
    rutas = cliente.get("/openapi.json").json()["paths"]

    assert not rutas["/health"]["get"].get("security")


def test_missing_token_is_still_401_no_autenticada(cliente):
    respuesta = cliente.get("/yo")

    assert respuesta.status_code == 401
    assert respuesta.json() == {"detail": "no autenticada"}


@pytest.mark.parametrize("cabecera", ["Bearer abc.def.ghi", "bearer abc.def.ghi", "Token abc"])
def test_the_raw_authorization_header_reaches_identificar_unchanged(cliente, monkeypatch, cabecera):
    recibida = {}

    def _identificar(valor, *args, **kwargs):
        recibida["cabecera"] = valor
        raise api.server.ErrorDeAutenticacion("de prueba")

    monkeypatch.setattr(api.server, "identificar", _identificar)

    respuesta = cliente.get("/yo", headers={"Authorization": cabecera})

    assert respuesta.status_code == 401
    assert recibida["cabecera"] == cabecera
