"""The canonical CV text format: ONE spec for the prompt, the DOCX renderer and the PDF tool.

Shape of a CV in this format:

    Name
    Headline | with | bars
    contact line

    PERFIL PROFESIONAL            <- exact section title (ES or EN, see TITULOS_DE_SECCION)
    free paragraph

    EXPERIENCIA PROFESIONAL
    Position | Company            <- role line (SEP_PUESTO)
    2020 - Actualidad             <- dates line
    • achievement                 <- bullet (VINETA)

    HABILIDADES TÉCNICAS
    Label: value · value          <- skills (SEP_SKILLS between values)

    FORMACIÓN / IDIOMAS           <- plain lines

The titles must be the keys of `SECCIONES` in the PDF tool (`cv_md_a_pdf.py`, in the
sibling `buscartrabajo` repository; a versioned snapshot lives in `tests/fixtures`). `tests/test_formato_cv_contrato.py` fails if they drift.

Pure module: no I/O, no imports from the rest of the server.
"""

import re

SEP_PUESTO = " | "
VINETA = "• "
SEP_SKILLS = " · "

# Titles used by the CV prompt, per language.
PERFIL = {"es": "PERFIL PROFESIONAL", "en": "PROFESSIONAL SUMMARY"}
EXPERIENCIA = {"es": "EXPERIENCIA PROFESIONAL", "en": "PROFESSIONAL EXPERIENCE"}
HABILIDADES = {"es": "HABILIDADES TÉCNICAS", "en": "TECHNICAL SKILLS"}
FORMACION = {"es": "FORMACIÓN", "en": "EDUCATION"}
IDIOMAS = {"es": "IDIOMAS", "en": "LANGUAGES"}

# Every title the PDF tool recognises (its `SECCIONES` keys). The projects variants are
# not requested by the prompt but base CVs may carry them.
TITULOS_DE_SECCION = frozenset({
    *PERFIL.values(), *EXPERIENCIA.values(), *HABILIDADES.values(),
    *FORMACION.values(), *IDIOMAS.values(),
    "PROYECTOS EN PRODUCCIÓN", "PROYECTOS PERSONALES",
    "PERSONAL PROJECTS", "PROJECTS IN PRODUCTION",
    # Added to the PDF tool on 19 Dec (buscartrabajo 6aa27de) for the AI-product CVs.
    # Spanish only there: the tool has no English equivalents yet.
    "PRODUCTOS Y PROYECTOS DESTACADOS", "DESARROLLO DE PRODUCTOS CON IA",
})

_MAX_LINEA_PUESTO = 100
_ANIO = re.compile(r"\b(?:19|20)\d{2}\b")


def es_titulo_de_seccion(linea: str) -> bool:
    return linea.strip() in TITULOS_DE_SECCION


def es_titulo_de_experiencia(linea: str) -> bool:
    return linea.strip() in EXPERIENCIA.values()


def es_linea_de_puesto(linea: str) -> bool:
    """`Position | Company`. Only meaningful INSIDE the experience section: elsewhere a
    bar is just a bar (an education line, for example). A line with a year is a dates
    line (`2020 - 2022 | Madrid`), never a role."""
    s = linea.strip()
    return (SEP_PUESTO in s and len(s) < _MAX_LINEA_PUESTO
            and not s.startswith(("•", "-", "*"))
            and not _ANIO.search(s))
