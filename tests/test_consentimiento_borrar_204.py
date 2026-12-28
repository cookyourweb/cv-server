"""DELETE /consentimientos/{tipo}: 204 sin cuerpo en FastAPI (paridad con Flask, R33)."""
import pytest
from fastapi.testclient import TestClient

import api
from autenticacion import Identidad


@pytest.fixture
def cliente(monkeypatch):
    api.app.dependency_overrides[api.get_current_user] = lambda: (
        Identidad(emisor="e", sub="s", email="a@b.c", nombre="A"), "u1")
    yield TestClient(api.app)
    api.app.dependency_overrides.clear()


class _Repo:
    revocados = []
    def __init__(self, conexion, usuario_id): pass
    def revocar_consentimiento(self, tipo): _Repo.revocados.append(tipo)


class _Tx:
    def __enter__(self): return object()
    def __exit__(self, *a): return False


def test_revoking_returns_204_with_an_empty_body(cliente, monkeypatch):
    import repositorio
    monkeypatch.setattr(repositorio, "RepositorioDeUsuaria", _Repo)
    monkeypatch.setattr(api.base_de_datos, "configurada", lambda: True)
    monkeypatch.setattr(api.base_de_datos, "transaccion", lambda: _Tx())
    r = cliente.delete("/consentimientos/almacenar_cv")
    assert r.status_code == 204
    assert r.content == b""
    assert _Repo.revocados[-1] == "almacenar_cv"


def test_an_unknown_type_is_still_422(cliente):
    assert cliente.delete("/consentimientos/otro").status_code == 422
