"""The prompt version names EVERYTHING the CV/letter model receives, and it cannot drift.

The constants in `server.py` are the source of truth (`prompts/v1/` was dead code and is
gone). The version is `<label>+<hash>`:

- the hash is computed from every template and fragment the model receives (`PROMPT_PIEZAS`);
- `prompts/versiones.json` records the hash of each label; this suite requires the manifest
  to match the code. Editing a prompt therefore fails until a NEW label is added there
  (old entries stay as history).
"""
import json
import pathlib

import pytest

import api
import server as srv
from drive import MasterCV
from mcp_remoto.resumen import resumir
from prompts import versionado

MANIFIESTO = pathlib.Path(__file__).resolve().parent.parent / "prompts" / "versiones.json"


# ── The label is enforceable, and a failure says WHAT changed ────────────────
CHANGELOG = MANIFIESTO.parent / "CHANGELOG.md"


def _manifiesto() -> dict:
    return json.loads(MANIFIESTO.read_text(encoding="utf-8"))


def test_the_manifest_matches_the_prompts_in_the_code():
    manifiesto = _manifiesto()
    etiqueta = versionado.PROMPT_LABEL
    assert etiqueta in manifiesto, f"label {etiqueta!r} is not in prompts/versiones.json"
    registrada = manifiesto[etiqueta]
    cambiadas = versionado.piezas_cambiadas(registrada["piezas"], versionado.huellas_por_pieza(srv.PROMPT_PIEZAS))
    assert registrada["huella"] == versionado.huella(srv.PROMPT_PIEZAS), (
        f"\n\nThe CV/letter prompt configuration changed: {', '.join(cambiadas)}.\n"
        "If the change is intended, accept it like this:\n"
        f"  1. Move PROMPT_LABEL in prompts/versionado.py to a new label (e.g. {etiqueta} -> next).\n"
        "  2. Run `.venv/bin/python scripts/huella_prompts.py --json` and add its output to\n"
        "     prompts/versiones.json under the new label (keep the old entries).\n"
        "  3. Add a `## <label>` entry to prompts/CHANGELOG.md: what changed and why.\n"
        "If it is not intended, revert the prompt.")


def test_every_label_in_the_manifest_explains_itself_in_the_changelog():
    texto = CHANGELOG.read_text(encoding="utf-8")
    sin_entrada = [e for e in _manifiesto() if f"## {e} " not in texto and f"## {e}\n" not in texto]
    assert not sin_entrada, f"labels without a `## <label>` entry in prompts/CHANGELOG.md: {sin_entrada}"


def test_changed_pieces_are_named_with_what_happened_to_them():
    antes = {"A": "1", "B": "2", "C": "3"}
    ahora = {"A": "1", "B": "9", "D": "4"}
    assert versionado.piezas_cambiadas(antes, ahora) == ["B (changed)", "C (removed)", "D (added)"]


def test_per_piece_hashes_change_only_for_the_edited_piece():
    a = versionado.huellas_por_pieza({"X": "hola", "Y": "adios"})
    b = versionado.huellas_por_pieza({"X": "hola", "Y": "adios!"})
    assert a["X"] == b["X"] and a["Y"] != b["Y"] and len(a["X"]) == 12


def test_the_server_version_is_label_plus_the_hash_it_really_uses():
    assert srv.PROMPT_VERSION == f"{versionado.PROMPT_LABEL}+{versionado.huella(srv.PROMPT_PIEZAS)[:12]}"


def test_the_version_covers_prompts_and_every_inline_fragment():
    assert set(srv.PROMPT_PIEZAS) == {
        "PROMPT_CV", "PROMPT_CARTA", "PROMPT_ESTRUCTURA_ES", "PROMPT_ESTRUCTURA_EN",
        "CONTEXTO_CV_CON_MASTER", "CONTEXTO_CV_SIN_MASTER",
        "CONTEXTO_CARTA_CON_MASTER", "CONTEXTO_CARTA_SIN_MASTER",
        "SALUDO_CON_CONTACTO", "SALUDO_GENERICO"}


# ── The version function ─────────────────────────────────────────────────────
def test_the_hash_is_deterministic_and_ignores_dict_order():
    assert versionado.huella({"a": "1", "b": "2"}) == versionado.huella({"b": "2", "a": "1"})


@pytest.mark.parametrize("cambia", ["a", "b"])
@pytest.mark.parametrize("orden", [("a", "b"), ("b", "a")])
def test_changing_only_one_of_two_prompts_changes_the_hash(cambia, orden):
    base = {n: "texto" for n in orden}
    otro = {**base, cambia: "texto!"}
    assert versionado.huella(base) != versionado.huella(otro)


def test_moving_text_between_neighbours_is_not_ambiguous():
    assert versionado.huella({"x": "ab", "y": "c"}) != versionado.huella({"x": "a", "y": "bc"})


def test_the_version_has_label_and_twelve_hex():
    etiqueta, corta = versionado.version_de({"a": "uno"}).split("+")
    assert etiqueta == versionado.PROMPT_LABEL and len(corta) == 12


# ── Fragments render byte-identical to the old inline f-strings ──────────────
def test_cv_context_with_master_is_unchanged():
    assert srv.CONTEXTO_CV_CON_MASTER.format(cv_master="MASTER {x}") == (
        "CV MASTER COMPLETO (usa SOLO esta experiencia, NO inventes):\nMASTER {x}")


def test_cv_context_without_master_is_unchanged():
    assert srv.CONTEXTO_CV_SIN_MASTER.format(nombre="N", rol="R", stack="S", ciudad="C", perfil="P") == (
        "PERFIL DEL CANDIDATO (sin CV master disponible):\n- Nombre: N\n- Rol objetivo: R\n"
        "- Stack: S\n- Ciudad: C\n- Perfil: P")


def test_letter_contexts_are_unchanged():
    assert srv.CONTEXTO_CARTA_CON_MASTER.format(cv_master="M") == (
        "CV MASTER (usa SOLO esta experiencia real, NO inventes nada):\nM")
    assert srv.CONTEXTO_CARTA_SIN_MASTER.format(nombre="N", rol="R", perfil="P") == "PERFIL: N — R — P"


def test_letter_greetings_are_unchanged():
    assert srv.SALUDO_CON_CONTACTO.format(contacto="Ana") == (
        'saludo dirigido a la persona de contacto ("A la atención de Ana," '
        'en español, "Dear Ana," en inglés) — usa EXACTAMENTE ese nombre, no lo inventes ni lo cambies')
    assert srv.SALUDO_GENERICO == (
        'saludo formal genérico ("Estimados/as," en español, "Dear Hiring Team," en inglés)')


def test_the_format_blocks_are_still_built_from_formato_cv():
    # #58: the section titles come from formato_cv, not from a copy in the prompt.
    import formato_cv
    assert formato_cv.PERFIL["es"] in srv.PROMPT_ESTRUCTURA_ES
    assert formato_cv.PERFIL["en"] in srv.PROMPT_ESTRUCTURA_EN


# ── It is recorded where it matters, with no migration ───────────────────────
def test_resumir_stores_version_and_model_in_the_jsonb():
    r = resumir({"link": "l", "idioma": "es", "prompt_version": "v1+abc", "modelo_usado": "m"})
    assert r["prompt_version"] == "v1+abc" and r["modelo_usado"] == "m"


def test_resumir_without_them_stores_empty_strings():
    r = resumir({"link": "l", "idioma": "es"})
    assert r["prompt_version"] == "" and r["modelo_usado"] == ""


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
def test_flask_generation_records_prompt_version_and_model(post, ruta):
    status, cuerpo = post(ruta)
    assert status == 200
    assert cuerpo["prompt_version"] == srv.PROMPT_VERSION and cuerpo["modelo_usado"] == "modelo-falso"


@pytest.mark.parametrize("ruta,nucleo,extra", [
    ("/generar-cv", "generar_cv_core",
     {"link": "l", "archivo": "a", "cv_master_url": "u", "idioma": "es"}),
    ("/generar-carta", "generar_carta_core", {"carta": "c"}),
])
def test_fastapi_returns_prompt_version_and_model(monkeypatch, ruta, nucleo, extra):
    from unittest.mock import patch
    from fastapi.testclient import TestClient
    monkeypatch.setattr(srv, "CLAVE_MAQUINA", CLAVE)
    fake = {"ok": True, "modelo_usado": "m-1", "email": "a@b.com", "cv_master_usado": True,
            "prompt_version": "v1+abc123abc123", **extra}
    with patch.object(api, nucleo, return_value=fake):
        r = TestClient(api.app, headers={"X-Clave-Maquina": CLAVE}).post(ruta, json=DATOS)
    assert r.status_code == 200
    assert r.json()["prompt_version"] == "v1+abc123abc123" and r.json()["modelo_usado"] == "m-1"
