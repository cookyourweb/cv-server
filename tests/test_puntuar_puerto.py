"""F1-5c: the scoring core only talks to the ports of `fuente_datos` (D1)."""
import pytest
import requests

import fuente_datos
import puntuacion
from embeddings import DIMENSIONES
from usuarias import BaseDeDatosNoDisponible

EXENTA = "vero@example.com"
VECTOR = [1.0] + [0.0] * (DIMENSIONES - 1)
USUARIA = {"user_id": "u1", "emails": [EXENTA], "rol": "Frontend", "stack": ["React"]}


class Puerto:
    """Both ports of one fake store; every write is recorded."""

    def __init__(self, fallo=None, duplicada=False):
        self.fallo, self.duplicada, self.escritas = fallo, duplicada, []

    def para_puntuar(self):
        return [USUARIA]

    def por_puntuar(self, usuaria, limite=100):
        if self.fallo:
            raise self.fallo
        return [{"id": "f1", "puesto": "Frontend"}]

    def vectores(self, textos_perfil, ofertas):
        return [VECTOR for _ in textos_perfil], [VECTOR for _ in ofertas]

    def es_duplicada(self, usuaria, oferta, vector):
        return self.duplicada

    def escribir_encaje(self, usuaria, id_opaco, encaje, avisos):
        self.escritas.append((usuaria["user_id"], id_opaco, encaje, avisos))


def _con(monkeypatch, puerto):
    monkeypatch.setenv("CUOTA_EXENTAS", EXENTA)
    monkeypatch.setattr(fuente_datos, "fuente", lambda: fuente_datos.Fuente(puerto, puerto))
    monkeypatch.setattr("notion.usuarios_activos", lambda: pytest.fail("Notion was called past the port"))
    return puerto


@pytest.mark.parametrize("duplicada, avisos, sin_vectores",
                         [(False, [], 0), (True, ["posible_duplicada"], 0), (None, [], 1)])
def test_the_score_is_written_through_the_port_for_that_user(monkeypatch, duplicada, avisos, sin_vectores):
    puerto = _con(monkeypatch, Puerto(duplicada=duplicada))
    assert puntuacion.puntuar_ofertas_core()["sin_vectores"] == sin_vectores
    assert puerto.escritas == [("u1", "f1", 1000, avisos)]


@pytest.mark.parametrize("fallo", [requests.RequestException("x"), BaseDeDatosNoDisponible()])
def test_a_store_that_cannot_list_her_offers_is_counted_not_raised(monkeypatch, fallo):
    puerto = _con(monkeypatch, Puerto(fallo=fallo))
    assert puntuacion.puntuar_ofertas_core()["errores"] == 1
    assert puerto.escritas == []
