"""The export's SQL on the real PostgreSQL schema (the behaviour is in test_exportar_a_notion.py,
on SQLite): timestamptz against an offset, uuid, text[] and jsonb columns, and the mapping upsert.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from catalogo_ofertas import CatalogoOfertas
from repositorio_candidaturas import RepositorioCandidaturas
from test_exportar_a_notion import VERO_NOTION, exportar, falso  # noqa: F401
from test_migracion_0001 import _usuario, c, motor  # noqa: F401

pytestmark = pytest.mark.bd


def test_it_exports_only_her_rows_and_keeps_the_mapping(c, falso):  # noqa: F811
    vero, ana = str(_usuario(c)), str(_usuario(c))
    filas = {}
    for usuaria, empresa in ((vero, "Acme"), (ana, "Ana Co")):
        oferta, _ = CatalogoOfertas(c).obtener_o_crear(f"https://{usuaria}.test/1", empresa, "Dev")
        repo = RepositorioCandidaturas(c, usuaria)
        filas[usuaria], _ = repo.crear_fila(oferta)
        repo.guardar_cv(filas[usuaria], "https://drive.test/cv", "cv.docx")
    c.execute(text("UPDATE ofertas_usuaria SET avisos = '{salario_bajo}', correcciones = "
                   "'{\"empresa\": \"Acme Corp\", \"_historial_estado\": []}' WHERE usuario_id = :u"), {"u": vero})
    ayer = datetime.now(timezone(timedelta(hours=1))) - timedelta(days=1)

    for esperado in ((1, 0), (0, 1)):  # (created, updated): the second run duplicates nothing
        informe = exportar.exportar(c, vero, VERO_NOTION, ayer, simulacro=False, confirmar=lambda: None)
        assert (informe["creadas"], informe["actualizadas"], informe["fallidas"]) == (*esperado, [])

    pagina_id, = falso.paginas
    assert falso.valor(pagina_id, "Empresa") == "Acme Corp" and falso.valor(pagina_id, "Avisos") == ["salario_bajo"]
    assert falso.valor(pagina_id, "Link CV Drive") == "https://drive.test/cv"
    assert c.execute(text("SELECT usuario_id::text, oferta_usuaria_id::text FROM ofertas_notion "
                          "WHERE notion_page_id = :p"), {"p": pagina_id}).one() == (vero, filas[vero])
    despues = datetime.now(timezone.utc) + timedelta(days=1)
    assert exportar.exportar(c, vero, VERO_NOTION, despues, simulacro=True, confirmar=None)["filas"] == 0
