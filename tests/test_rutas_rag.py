"""POST /rag/preguntar in Flask (the app Render serves) and its parity with FastAPI.

Privacy contract (ADR-010/ADR-011): an invited user's CV never reaches Gemini, so the
route answers 403 BEFORE reading her master or calling any model. Nothing here uses the
network: the model, the embeddings, Notion and the master are faked at their seams.
"""
import pytest
import rsa

import api
import cuota
import rag
import server as srv
from autenticacion import ClavesPublicas, ConfiguracionOIDC
from fastapi.testclient import TestClient
from fuente_master import MasterResuelto
from test_autenticacion import AUDIENCIA, EMISOR, Descargador, Reloj, _firmar, _jwks, _payload

DUENA = "ana@ejemplo.es"
CANARIO = "CANARIO-CV-9912"


@pytest.fixture(scope="module")
def par():
    return rsa.newkeys(1024)


@pytest.fixture
def mundo(monkeypatch, par):
    config = ConfiguracionOIDC(AUDIENCIA, (EMISOR,), "https://jwks", frozenset({DUENA}))
    monkeypatch.setattr(srv, "CONFIG_OIDC", config)
    monkeypatch.setattr(srv, "CLAVES", ClavesPublicas("https://jwks", Descargador(_jwks(k1=par[0])), reloj=Reloj()))
    monkeypatch.setenv("CUOTA_EXENTAS", DUENA)
    m = {"llamadas": [], "master": f"Trabajo con Angular.\n\n{CANARIO}", "usuario": {"email": DUENA}}

    def buscar(email):
        m["llamadas"].append("notion")
        return m["usuario"]

    def master(usuario, idioma, email):
        m["llamadas"].append("master")
        return MasterResuelto(m["master"], "", idioma, False)

    def embed(textos):
        m["llamadas"].append("gemini")
        if m.get("falla_gemini"):
            raise RuntimeError(CANARIO)
        return [[1.0, 0.0] for _ in textos]

    def llm(prompt):
        m["llamadas"].append("llm")
        return type("R", (), {"contenido": "Trabaja con Angular [1]."})()

    monkeypatch.setattr(srv, "buscar_usuario_por_email", buscar)
    monkeypatch.setattr(srv, "_resolver_master", master)
    monkeypatch.setattr(rag, "embed", embed)
    monkeypatch.setattr(rag.llm, "call_llm", llm)
    m["auth"] = {"Authorization": "Bearer " + _firmar(par[1], _payload(email=DUENA))}
    return m


def _flask(m, cuerpo, auth=True):
    r = srv.app.test_client().post("/rag/preguntar", json=cuerpo, headers=m["auth"] if auth else {})
    return r.status_code, r.get_json(silent=True)


def _fastapi(m, cuerpo, auth=True):
    r = TestClient(api.app).post("/rag/preguntar", json=cuerpo, headers=m["auth"] if auth else {})
    return r.status_code, r.json()


AMBAS = pytest.mark.parametrize("llamar", [_flask, _fastapi], ids=["flask", "fastapi"])
BUENO = {"email": DUENA, "pregunta": "¿Que sabe de Angular?"}


@AMBAS
def test_sin_token_401_y_no_se_llama_a_nadie(mundo, llamar):
    assert llamar(mundo, BUENO, auth=False)[0] == 401
    assert mundo["llamadas"] == []


@AMBAS
def test_la_duena_recibe_respuesta_con_citas(mundo, llamar):
    estado, cuerpo = llamar(mundo, BUENO)
    assert estado == 200
    assert cuerpo["respuesta"] == "Trabaja con Angular [1]."
    assert cuerpo["citas"]


@AMBAS
def test_una_invitada_recibe_403_y_su_cv_no_sale(mundo, llamar, monkeypatch):
    monkeypatch.setenv("CUOTA_EXENTAS", "otra@ejemplo.es")
    assert llamar(mundo, BUENO)[0] == 403
    assert mundo["llamadas"] == []


@AMBAS
def test_sin_lista_de_exentas_se_cierra(mundo, llamar, monkeypatch):
    monkeypatch.delenv("CUOTA_EXENTAS")
    assert llamar(mundo, BUENO)[0] == 403
    assert mundo["llamadas"] == []


@AMBAS
def test_no_se_puede_preguntar_por_el_cv_de_otra(mundo, llamar):
    assert llamar(mundo, {**BUENO, "email": "otra@ejemplo.es"})[0] == 403
    assert mundo["llamadas"] == []


@AMBAS
@pytest.mark.parametrize("pregunta", ["", "   ", "x" * 501], ids=["vacia", "espacios", "enorme"])
def test_pregunta_vacia_o_enorme_se_rechaza_sin_gastar(mundo, llamar, pregunta):
    assert llamar(mundo, {**BUENO, "pregunta": pregunta})[0] in (400, 422)
    assert mundo["llamadas"] == []


@AMBAS
def test_sin_cv_404(mundo, llamar):
    mundo["master"] = ""
    assert llamar(mundo, BUENO)[0] == 404
    assert "gemini" not in mundo["llamadas"]


@AMBAS
def test_si_gemini_cae_503_y_no_se_filtra_el_error(mundo, llamar):
    mundo["falla_gemini"] = True
    estado, cuerpo = llamar(mundo, BUENO)
    assert estado == 503
    assert CANARIO not in str(cuerpo)


@pytest.mark.parametrize("cuerpo", [[], "texto", {"pregunta": 3}, {"pregunta": "x", "idioma": "fr"}])
def test_flask_rechaza_cuerpos_con_otra_forma(mundo, cuerpo):
    assert _flask(mundo, cuerpo)[0] == 400
    assert mundo["llamadas"] == []


def test_flask_sin_email_en_el_cuerpo_usa_el_del_token(mundo):
    assert _flask(mundo, {"pregunta": "¿Angular?"})[0] == 200
