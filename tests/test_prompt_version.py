"""TDD - prompts are versioned for real: one source of truth, a version that moves with it.

`prompts/v1/*.txt` and `prompts/loader.py` were never imported: the constants in
`server.py` are what the model receives. The version is therefore derived FROM those
constants (label + content hash), so editing a prompt without bumping the label is a
red test, and every generation records which prompt produced it.
"""
import hashlib

import pytest

import api
import server as srv
from drive import MasterCV
from mcp_remoto.resumen import resumir
from prompts import versionado

# sha256 of the rendered templates as of origin/main (after #58). If you edit a prompt
# on purpose: update the hash here AND bump `PROMPT_VERSION` in prompts/versionado.py.
HUELLAS = {
    "PROMPT_CV": "6a9074ba960a8b13c25c210895d74e8ccf70f01ed0b365a4efbcbe099f537fc7",
    "PROMPT_CARTA": "72537442fb66bc7719e86b97fc2117ac3b1184053a18f91d79cf54900f1f6295",
    "PROMPT_ESTRUCTURA_ES": "de89e23c2d254afdbced621c6c3d66b7e93fa78163f2aa40f43d2fb0f1addbd8",
    "PROMPT_ESTRUCTURA_EN": "e3f03818a480905b564aa00020735e387cf5b36ccc0a25f31944e97dde67c08a",
}


@pytest.mark.parametrize("nombre", sorted(HUELLAS))
def test_the_rendered_prompts_are_byte_identical_to_main(nombre):
    texto = getattr(srv, nombre)
    assert hashlib.sha256(texto.encode("utf-8")).hexdigest() == HUELLAS[nombre]


def test_the_format_blocks_are_still_built_from_formato_cv():
    # #58: the section titles come from formato_cv, not from a copy in the prompt.
    import formato_cv
    assert formato_cv.PERFIL["es"] in srv.PROMPT_ESTRUCTURA_ES
    assert formato_cv.PERFIL["en"] in srv.PROMPT_ESTRUCTURA_EN


def test_the_version_has_label_and_content_hash():
    v = versionado.version_de({"a": "uno"})
    etiqueta, huella = v.split("+")
    assert etiqueta == versionado.PROMPT_VERSION and len(huella) == 12


def test_the_version_is_deterministic_and_ignores_dict_order():
    assert versionado.version_de({"a": "1", "b": "2"}) == versionado.version_de({"b": "2", "a": "1"})


def test_changing_one_character_of_one_prompt_changes_the_version():
    assert versionado.version_de({"a": "uno"}) != versionado.version_de({"a": "unO"})


def test_server_version_is_derived_from_the_prompts_it_really_uses():
    assert srv.PROMPT_VERSION == versionado.version_de({n: getattr(srv, n) for n in HUELLAS})


def test_the_version_is_recorded_in_what_gets_stored_without_a_migration():
    # trabajos_cv.resultado is jsonb: one more key, no schema change.
    assert resumir({"link": "l", "idioma": "es", "prompt_version": "v1+abc"})["prompt_version"] == "v1+abc"


def test_the_api_responses_declare_the_field_or_response_model_would_filter_it():
    assert "prompt_version" in api.GenerarCVResponse.model_fields
    assert "prompt_version" in api.GenerarCartaResponse.model_fields


CLAVE = "clave-de-prueba-larga-y-aleatoria"
DATOS = {"email": "vero@example.com", "empresa": "ACME", "puesto": "Frontend",
         "descripcion": "Angular " * 40, "idioma": "es"}


@pytest.fixture
def post(monkeypatch):
    monkeypatch.setattr(srv, "CLAVE_MAQUINA", CLAVE)
    monkeypatch.setattr(srv, "buscar_oferta_en_notion", lambda e, p: None)
    monkeypatch.setattr(srv, "buscar_usuario_por_email", lambda e: {"nombre": "Vero", "cv_master_url": ""})
    monkeypatch.setattr(srv, "call_llm_calidad", lambda p, **kw: srv.RespuestaLLM("Texto.", "modelo-falso"))
    monkeypatch.setattr(srv, "leer_cv_master_desde_drive", lambda u, i: MasterCV("", ""))
    monkeypatch.setattr(srv, "generar_docx_con_cabecera", lambda *a, **k: b"docx")
    monkeypatch.setattr(srv, "subir_cv_a_drive", lambda b, n, **k: "https://drive/cv")
    monkeypatch.setattr(srv, "guardar_link_cv_en_notion", lambda *a, **k: True)

    def _post(ruta):
        r = srv.app.test_client().post(ruta, json=DATOS, headers={"X-Clave-Maquina": CLAVE})
        return r.status_code, r.get_json()
    return _post


@pytest.mark.parametrize("ruta", ["/generar-cv", "/generar-carta"])
def test_every_generation_records_the_prompt_version(post, ruta):
    status, cuerpo = post(ruta)
    assert status == 200 and cuerpo["prompt_version"] == srv.PROMPT_VERSION
