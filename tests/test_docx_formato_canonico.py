"""The DOCX renderer accepts the canonical CV format AND the legacy one.

Canonical: `Position | Company`, a dates line, `• ` bullets (see `formato_cv.py`).
Legacy: `Position — Company` and `- ` bullets, still accepted for old CV text.
Fixtures are synthetic: no real person, company or contact data.
"""
import io

from docx import Document

import formato_cv
from docx_render import generar_docx_con_cabecera

USUARIO = {"nombre": "Ana Ejemplo", "rol": "", "ciudad": "Madrid"}

CANONICO_ES = """PERFIL PROFESIONAL
Desarrolladora con experiencia sintetica en productos de ejemplo.

EXPERIENCIA PROFESIONAL
Tech Lead | Acme Falsa
2020 - Actualidad
• Lideró la migración de un sistema de ejemplo.
• Redujo el tiempo de carga de 5 s a 2 s.
Desarrolladora | Otra Empresa Ficticia
2015 - 2020
• Construyó una interfaz de ejemplo.

HABILIDADES TÉCNICAS
Frontend: React · TypeScript

FORMACIÓN
Grado en Ejemplos | Universidad Ficticia

IDIOMAS
Inglés: C1
"""

CANONICO_EN = """PROFESSIONAL SUMMARY
Developer with synthetic experience.

PROFESSIONAL EXPERIENCE
Tech Lead | Acme Fake
2020 - Present
• Led the migration of an example system.

TECHNICAL SKILLS
Frontend: React · TypeScript

EDUCATION
Degree in Examples | Fictional University
"""

LEGACY_ES = """PERFIL PROFESIONAL
Resumen sintetico.

EXPERIENCIA PROFESIONAL
Tech Lead — Acme Falsa
2020 - Actualidad
- Lideró la migración de un sistema de ejemplo.
* Segundo logro de ejemplo.
"""


def _parrafos(cv: str, idioma: str = "es"):
    datos = generar_docx_con_cabecera(cv, USUARIO, idioma=idioma)
    return Document(io.BytesIO(datos)).paragraphs


def _buscar(parrafos, texto):
    return next(p for p in parrafos if p.text == texto)


def test_el_puesto_con_barra_dentro_de_experiencia_se_renderiza_como_puesto():
    p = _buscar(_parrafos(CANONICO_ES), "Tech Lead | Acme Falsa")
    assert p.runs[0].bold is True
    assert p.runs[0].font.size.pt == 10


def test_la_linea_de_fechas_sigue_siendo_cursiva_gris():
    p = _buscar(_parrafos(CANONICO_ES), "2020 - Actualidad")
    assert p.runs[0].italic is True
    assert p.runs[0].font.size.pt == 9


def test_los_bullets_canonicos_se_renderizan_con_su_marcador_y_sangria():
    parrafos = _parrafos(CANONICO_ES)
    p = _buscar(parrafos, formato_cv.VINETA + "Lideró la migración de un sistema de ejemplo.")
    assert p.paragraph_format.left_indent is not None
    assert not p.runs[0].bold
    assert len([x for x in parrafos if x.text.startswith("• ")]) == 3


def test_una_barra_fuera_de_experiencia_no_se_toma_por_puesto():
    p = _buscar(_parrafos(CANONICO_ES), "Grado en Ejemplos | Universidad Ficticia")
    assert not p.runs[0].bold


def test_en_ingles_el_puesto_y_las_secciones_se_renderizan_igual():
    parrafos = _parrafos(CANONICO_EN, "en")
    puesto = _buscar(parrafos, "Tech Lead | Acme Fake")
    assert puesto.runs[0].bold is True
    titulo = _buscar(parrafos, "PROFESSIONAL EXPERIENCE")
    assert titulo.runs[0].bold is True and titulo.runs[0].font.size.pt == 10
    # Outside the experience section a bar is not a position line.
    assert not _buscar(parrafos, "Degree in Examples | Fictional University").runs[0].bold


def test_el_formato_legacy_con_guion_largo_sigue_funcionando():
    parrafos = _parrafos(LEGACY_ES)
    # The renderer rewrites the long dash to " - " on the way out (sanear_tipografia).
    puesto = _buscar(parrafos, "Tech Lead - Acme Falsa")
    assert puesto.runs[0].bold is True
    textos = [p.text for p in parrafos]
    assert "• Lideró la migración de un sistema de ejemplo." in textos
    assert "• Segundo logro de ejemplo." in textos
    assert _buscar(parrafos, "2020 - Actualidad").runs[0].italic is True


def test_es_linea_de_puesto():
    assert formato_cv.es_linea_de_puesto("Tech Lead | Acme")
    assert not formato_cv.es_linea_de_puesto("• Reduced X | Y")
    assert not formato_cv.es_linea_de_puesto("2020 - Actualidad")
    assert not formato_cv.es_linea_de_puesto("Tech Lead — Acme")
    assert not formato_cv.es_linea_de_puesto("x | " * 40)


def test_una_linea_de_fechas_con_barra_no_es_un_puesto():
    assert not formato_cv.es_linea_de_puesto("2020 - 2022 | Madrid")
    assert not formato_cv.es_linea_de_puesto("Jan 2020 - Present | Remote")
    assert formato_cv.es_linea_de_puesto("Senior Engineer | ACME")


def test_la_linea_de_fechas_con_barra_se_renderiza_como_fechas():
    cv = CANONICO_ES.replace("2020 - Actualidad", "2020 - 2022 | Madrid")
    p = _buscar(_parrafos(cv), "2020 - 2022 | Madrid")
    assert p.runs[0].italic is True
    assert not p.runs[0].bold
    assert _buscar(_parrafos(cv), "Tech Lead | Acme Falsa").runs[0].bold is True
