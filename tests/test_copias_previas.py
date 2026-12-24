"""F1-0 task 0.4: no se aplica 0011 en Neon sin copias; el documento deja constancia."""
import re
from pathlib import Path

DOC = Path(__file__).resolve().parent.parent / "docs" / "COPIAS-previas.md"
ESTADOS_NOTION = {"Pendiente": 276, "Caducada": 185, "Enviado": 128, "Descartado": 89,
                  "Rechazado": 62, "Enviado a empresa": 54, "En proceso": 24,
                  "Entrevista": 10, "Contactada directamente": 5}


def test_el_documento_existe_con_fecha_y_las_tres_copias():
    texto = DOC.read_text(encoding="utf-8")
    assert re.search(r"\b2026-12-23\b", texto)
    assert "neon-pre-0011.dump" in texto       # volcado fuera de Neon
    assert "pre-0011" in texto                 # rama de Neon
    assert "Markdown" in texto and "CSV" in texto  # exportacion de Notion


def test_los_recuentos_de_notion_estan_anotados():
    texto = DOC.read_text(encoding="utf-8")
    assert "833" in texto
    for estado, n in ESTADOS_NOTION.items():
        assert re.search(rf"\|\s*{estado}\s*\|\s*{n}\s*\|", texto), estado
    assert sum(ESTADOS_NOTION.values()) == 833


def test_el_check_de_la_migracion_admite_todos_los_estados_de_notion():
    """Si la copia encontrara un estado desconocido, pararia a mitad: lo vemos antes."""
    migracion = next((Path(__file__).resolve().parent.parent / "migraciones" / "versions")
                     .glob("0011_*.py")).read_text(encoding="utf-8")
    check = re.search(r"estado text NOT NULL DEFAULT 'Pendiente' CHECK \(estado IN \((.*?)\)\)",
                      migracion, re.S).group(1)
    admitidos = set(re.findall(r"'([^']+)'", check))
    assert set(ESTADOS_NOTION) <= admitidos
    assert "Aprobado" in admitidos  # no observado en el export, pero el flujo lo usa
