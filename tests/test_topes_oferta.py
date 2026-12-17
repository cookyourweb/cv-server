"""TDD - topes de longitud de la oferta en la FRONTERA (antes de llamar al modelo o gastar cuota).

FastAPI responde 422 (Pydantic `max_length`), Flask 400 con el cuerpo de error de siempre y el
MCP mantiene sus `_campo`. Los tres comparten las constantes de `seguridad_prompt`.
Hermetico: el nucleo, el modelo y la cuota estan simulados y NO deben llamarse al pasarse del tope.
"""
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import api
import cuota
import seguridad_prompt as sp
import server as srv
from mcp_remoto import herramientas

CLAVE = "clave-de-prueba-larga-y-aleatoria"
CAB = {"X-Clave-Maquina": CLAVE}
BASE = {"email": "a@b.com", "empresa": "Acme", "puesto": "Dev", "descripcion": "React"}

# (campo, tope, ruta) que cada ruta debe respetar
CASOS = [
    ("descripcion", sp.MAX_DESCRIPCION, "/generar-cv"),
    ("empresa", sp.MAX_EMPRESA, "/generar-cv"),
    ("puesto", sp.MAX_PUESTO, "/generar-cv"),
    ("descripcion", sp.MAX_DESCRIPCION, "/generar-carta"),
    ("empresa", sp.MAX_EMPRESA, "/generar-carta"),
    ("puesto", sp.MAX_PUESTO, "/generar-carta"),
    ("contacto", sp.MAX_CONTACTO, "/generar-carta"),
]
IDS = [f"{r}-{c}" for c, _, r in CASOS]


@pytest.fixture(autouse=True)
def _sin_modelo_ni_cuota(monkeypatch):
    monkeypatch.setattr(srv, "CLAVE_MAQUINA", CLAVE)

    def prohibido(*a, **k):
        pytest.fail("no debe llamarse al modelo ni a la cuota")
    monkeypatch.setattr(srv, "call_llm_calidad", prohibido)
    monkeypatch.setattr(cuota, "generar", prohibido)


def _cuerpo(campo, largo):
    c = dict(BASE)
    c[campo] = "x" * largo
    return c


@pytest.mark.parametrize("campo,tope,ruta", CASOS, ids=IDS)
def test_fastapi_sobre_el_tope_da_422_y_no_llama_al_nucleo(campo, tope, ruta):
    nucleo = "generar_cv_core" if ruta == "/generar-cv" else "generar_carta_core"
    with patch.object(api, nucleo) as core:
        r = TestClient(api.app).post(ruta, json=_cuerpo(campo, tope + 1), headers=CAB)
    assert r.status_code == 422
    core.assert_not_called()


@pytest.mark.parametrize("campo,tope,ruta", CASOS, ids=IDS)
def test_flask_sobre_el_tope_da_400_con_el_cuerpo_de_siempre(campo, tope, ruta):
    nucleo = "generar_cv_core" if ruta == "/generar-cv" else "generar_carta_core"
    with patch.object(srv, nucleo) as core:
        r = srv.app.test_client().post(ruta, json=_cuerpo(campo, tope + 1), headers=CAB)
    assert r.status_code == 400
    assert r.get_json() == {"ok": False, "error": f"{campo} supera el máximo de {tope} caracteres"}
    core.assert_not_called()


@pytest.mark.parametrize("campo,tope,ruta", CASOS, ids=IDS)
def test_justo_en_el_tope_se_acepta_en_flask_y_fastapi(campo, tope, ruta):
    nucleo = "generar_cv_core" if ruta == "/generar-cv" else "generar_carta_core"
    ok = {"ok": True, "link": "l", "carta": "c", "modelo_usado": "m", "archivo": "a", "email": "a@b.com",
          "cv_master_usado": True, "idioma": "es", "cv_master_url": "u"}
    with patch.object(srv, nucleo, return_value=ok):
        assert srv.app.test_client().post(ruta, json=_cuerpo(campo, tope), headers=CAB).status_code == 200
    with patch.object(api, nucleo, return_value=ok):
        assert TestClient(api.app).post(ruta, json=_cuerpo(campo, tope), headers=CAB).status_code == 200


def test_flask_tambien_vigila_nombre_contacto_de_la_carta():
    cuerpo = dict(BASE, nombre_contacto="c" * (sp.MAX_CONTACTO + 1))
    r = srv.app.test_client().post("/generar-carta", json=cuerpo, headers=CAB)
    assert r.status_code == 400
    assert "nombre_contacto" in r.get_json()["error"]


def test_el_mcp_usa_las_mismas_constantes():
    assert herramientas.MAX_DESCRIPCION == sp.MAX_DESCRIPCION
    assert herramientas.MAX_EMPRESA == sp.MAX_EMPRESA
    assert herramientas.MAX_PUESTO == sp.MAX_PUESTO
    # es el MISMO objeto: no hay una segunda copia que se pueda desincronizar
    assert herramientas.MAX_DESCRIPCION is sp.MAX_DESCRIPCION


def test_el_mcp_mantiene_su_validacion_de_campos():
    with pytest.raises(Exception):
        herramientas._campo("descripcion", "x" * (sp.MAX_DESCRIPCION + 1), herramientas.MAX_DESCRIPCION)
    assert herramientas._campo("descripcion", "x" * sp.MAX_DESCRIPCION, herramientas.MAX_DESCRIPCION)
