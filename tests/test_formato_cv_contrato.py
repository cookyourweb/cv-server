"""Contract: the CV prompt, the DOCX renderer and the PDF tool share ONE text format.

The spec lives in `formato_cv.py`. These tests fail if the prompt's section titles or
markers drift from it, or if the spec drifts from the PDF tool's `SECCIONES` map.
They never call the model: they check what the prompt ASKS for.
"""
import ast
import pathlib

import pytest

import formato_cv
import server as srv

# The PDF tool lives in another repository (the private job-search system), so this
# check only runs on the author's machine and is skipped in CI.
CV_MD_A_PDF = pathlib.Path(
    "/Users/vero/Desktop/proyectosActivosCookyourweb/sistema-buscartrabajo/"
    "buscartrabajo/tools/cv_md_a_pdf.py"
)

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


@pytest.mark.parametrize("idioma", ["es", "en"])
def test_las_habilidades_se_piden_como_etiqueta_y_valores(idioma):
    texto = PROMPTS[idioma]
    assert "Label: " in texto or "Etiqueta: " in texto
    assert formato_cv.SEP_SKILLS.strip() in texto


@pytest.mark.parametrize("idioma", ["es", "en"])
def test_el_prompt_ya_no_usa_el_guion_largo_como_separador_de_puesto(idioma):
    assert "] — [" not in PROMPTS[idioma]


def test_los_titulos_de_formato_cv_son_las_claves_de_SECCIONES_del_pdf():
    if not CV_MD_A_PDF.exists():
        pytest.skip(f"PDF tool not available at {CV_MD_A_PDF} (private repo, not present in CI)")
    arbol = ast.parse(CV_MD_A_PDF.read_text(encoding="utf-8"))
    claves = None
    for nodo in arbol.body:
        if isinstance(nodo, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "SECCIONES" for t in nodo.targets
        ):
            claves = {k.value for k in nodo.value.keys}
    assert claves, "SECCIONES not found in the PDF tool"
    assert set(formato_cv.TITULOS_DE_SECCION) == claves
