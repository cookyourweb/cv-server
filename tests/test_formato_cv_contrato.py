"""Contract: the CV prompt, the DOCX renderer and the PDF tool share ONE text format.

The spec lives in `formato_cv.py`. These tests fail if the prompt's section titles or
markers drift from it, or if the spec drifts from the PDF tool's `SECCIONES` map.
They never call the model: they check what the prompt ASKS for.
"""
import ast
import json
import os
import pathlib

import pytest

import formato_cv
import server as srv

# Snapshot of what the PDF tool recognises (keys of `SECCIONES`, bullet, role separator).
SNAPSHOT = pathlib.Path(__file__).parent / "fixtures" / "cv_md_a_pdf_secciones.json"
# The tool lives in the sibling repo `buscartrabajo`; CV_MD_A_PDF overrides the default.
CV_MD_A_PDF = pathlib.Path(os.environ.get(
    "CV_MD_A_PDF",
    pathlib.Path(__file__).resolve().parent.parent.parent / "buscartrabajo" / "tools" / "cv_md_a_pdf.py",
))

TITULOS_PROMPT = {
    "es": ("PERFIL PROFESIONAL", "EXPERIENCIA PROFESIONAL", "HABILIDADES TÉCNICAS",
           "FORMACIÓN", "IDIOMAS"),
    "en": ("PROFESSIONAL SUMMARY", "PROFESSIONAL EXPERIENCE", "TECHNICAL SKILLS",
           "EDUCATION", "LANGUAGES"),
}
PROMPTS = {"es": srv.PROMPT_ESTRUCTURA_ES, "en": srv.PROMPT_ESTRUCTURA_EN}


def _bloque_de_formato(prompt: str) -> list:
    """Lines of the template, before the free-text rules."""
    lineas = prompt.splitlines()
    fin = next(i for i, l in enumerate(lineas) if l.startswith(("FINAL RULES", "REGLAS FINALES")))
    return lineas[:fin]


def _lineas_de_titulo(prompt: str) -> list:
    # Heuristic: a section title is an all-caps line of the template that is not the
    # HEADLINE/format banner and not a placeholder, bullet or note.
    return [l for l in _bloque_de_formato(prompt)
            if l.strip() and l == l.upper() and not l.startswith(("HEADLINE", "OUTPUT", "FORMATO"))
            and not l.startswith(("[", "-", "•", "("))]


@pytest.mark.parametrize("idioma", ["es", "en"])
def test_el_prompt_pide_exactamente_los_titulos_canonicos(idioma):
    assert tuple(_lineas_de_titulo(PROMPTS[idioma])) == TITULOS_PROMPT[idioma]


@pytest.mark.parametrize("idioma", ["es", "en"])
def test_los_titulos_del_prompt_estan_en_la_especificacion(idioma):
    for titulo in _lineas_de_titulo(PROMPTS[idioma]):
        assert titulo in formato_cv.TITULOS_DE_SECCION


@pytest.mark.parametrize("idioma,plantilla", [
    ("es", "[Puesto] | [Empresa]"),
    ("en", "[Role] | [Company]"),
])
def test_el_puesto_se_pide_con_la_barra_canonica(idioma, plantilla):
    assert formato_cv.SEP_PUESTO == " | "
    lineas = [l.strip() for l in PROMPTS[idioma].splitlines()]
    assert plantilla in lineas
    # The next line is the dates line, never a third line.
    assert lineas[lineas.index(plantilla) + 1].startswith(("[Start date]", "[Fecha inicio]"))


@pytest.mark.parametrize("idioma", ["es", "en"])
def test_los_bullets_se_piden_con_el_marcador_canonico(idioma):
    assert formato_cv.VINETA == "• "
    lineas = [l for l in _bloque_de_formato(PROMPTS[idioma]) if l.startswith(("• ", "- "))]
    assert lineas, "the template shows no bullet example"
    assert all(l.startswith(formato_cv.VINETA) for l in lineas), (
        "the template still asks for a legacy bullet marker"
    )


@pytest.mark.parametrize("idioma,plantilla", [
    ("es", "Etiqueta: valor{s}valor{s}valor"),
    ("en", "Label: value{s}value{s}value"),
])
def test_las_habilidades_se_piden_como_etiqueta_y_valores(idioma, plantilla):
    assert formato_cv.SEP_SKILLS == " · "
    lineas = [l.strip() for l in PROMPTS[idioma].splitlines()]
    assert plantilla.format(s=formato_cv.SEP_SKILLS) in lineas


def test_una_seccion_de_skills_canonica_se_parte_en_items_para_el_guardrail():
    import guardrails
    cv = "HABILIDADES TÉCNICAS\nFrontend: React" + formato_cv.SEP_SKILLS + "TypeScript\n"
    # Master backs only React: TypeScript must be flagged as ONE separate item.
    assert guardrails.detectar_skills_no_respaldadas(cv, "react") == ["TypeScript"]


@pytest.mark.parametrize("idioma", ["es", "en"])
def test_el_prompt_ya_no_usa_el_guion_largo_como_separador_de_puesto(idioma):
    assert "] — [" not in PROMPTS[idioma]


def test_formato_cv_coincide_con_el_snapshot_del_pdf():
    snap = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert set(formato_cv.TITULOS_DE_SECCION) == set(snap["SECCIONES"])
    assert formato_cv.VINETA.strip() == snap["bullet"]
    assert formato_cv.SEP_PUESTO.strip() == snap["role_separator"]


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="Heading drift: the PDF tool's SECCIONES recognises 'PRODUCTOS Y PROYECTOS "
           "DESTACADOS' and 'DESARROLLO DE PRODUCTOS CON IA', which the snapshot and "
           "formato_cv.TITULOS_DE_SECCION lack. Aligning them changes which headings the "
           "DOCX renderer recognises; follow-up: formato-cv-titulos-pdf",
)
def test_el_snapshot_coincide_con_el_pdf_real():
    if not CV_MD_A_PDF.exists():
        pytest.skip(f"PDF tool not found at {CV_MD_A_PDF.name}; set CV_MD_A_PDF to compare")
    arbol = ast.parse(CV_MD_A_PDF.read_text(encoding="utf-8"))
    claves = None
    for nodo in arbol.body:
        if isinstance(nodo, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "SECCIONES" for t in nodo.targets
        ):
            claves = {k.value for k in nodo.value.keys}
    assert claves, "SECCIONES not found in the PDF tool"
    assert claves == set(json.loads(SNAPSHOT.read_text(encoding="utf-8"))["SECCIONES"])
