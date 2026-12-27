"""The way back to Notion after the cut (migracion-notion-neon, F1-9; R27, R28).

Exports ONE user's rows changed in Postgres after the cut: PATCH on the pages mapped in
`ofertas_notion`; without a mapping, a page of hers with the same offer is adopted, else one is
created; either way the mapping is kept, so a second run changes nothing and duplicates nothing.
Deletions are only listed: nothing is archived in Notion. No n8n involved.
"""
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests  # noqa: E402
from sqlalchemy import text  # noqa: E402

import notion  # noqa: E402
from exportacion_notion import propiedades  # noqa: E402
from llm import describir_error  # noqa: E402

# Portable SQL (the tests run it on SQLite). Every personal table repeats the owner filter. A CV
# generated after the cut only touches `candidaturas`, so either timestamp counts.
_FILAS = """
SELECT ou.id, ou.estado, ou.notas, ou.encaje, ou.avisos, ou.correcciones, ou.verificada, ou.fase,
  ou.seguimiento, ou.fecha_entrevista, ou.formato_tecnico, ou.palabras_clave, ou.link_prep,
  o.url, o.empresa, o.puesto, o.descripcion, o.ubicacion, o.modalidad, o.salario_publicado,
  o.tipo_contrato, o.idioma, o.fecha_publicacion, o.contacto_nombre, o.contacto_email, o.contacto_telefono,
  ca.via_envio, ca.modo_contratacion, ca.fecha_envio, ca.email_enviado,
  cv.link_drive AS cv, cv.nombre AS cv_usado, carta.texto AS carta, carta.aviso_autonoma,
  (SELECT max(e.fecha) FROM eventos e WHERE e.usuario_id = :u AND e.candidatura_id = ca.id
     AND e.tipo = 'enviado_empresa') AS enviado_empresa
FROM ofertas_usuaria ou
JOIN ofertas o ON o.id = ou.oferta_id
LEFT JOIN candidaturas ca ON ca.usuario_id = :u AND ca.oferta_usuaria_id = ou.id
LEFT JOIN documentos cv ON cv.usuario_id = :u AND cv.candidatura_id = ca.id AND cv.tipo = 'cv'
LEFT JOIN documentos carta ON carta.usuario_id = :u AND carta.candidatura_id = ca.id AND carta.tipo = 'carta'
WHERE ou.usuario_id = :u AND (ou.actualizado_en > :corte OR ca.actualizado_en > :corte)
ORDER BY ou.creado_en, ou.id
"""


def _notion(metodo: str, ruta: str, cuerpo: dict | None = None) -> dict:
    """One Notion call, waiting out rate limits. Raises requests.HTTPError without any detail."""
    argumentos = {"headers": notion.notion_headers(), "timeout": 15}
    if cuerpo is not None:
        argumentos["json"] = cuerpo
    for intento in range(5):
        resp = getattr(notion.requests, metodo)(f"https://api.notion.com/v1/{ruta}", **argumentos)
        if resp.status_code != 429 or intento == 4:
            break
        time.sleep(float(resp.headers.get("Retry-After") or 1))
    if resp.status_code != 200:
        raise requests.HTTPError(response=resp)
    return resp.json()


def _pagina_existente(fila, usuaria_notion: str) -> str | None:
    """A page of hers ALONE that already holds this offer (a run that died before saving the
    mapping, or a row deleted and restored)."""
    if fila["url"]:
        filtros = [{"property": "Link oferta", "url": {"equals": fila["url"]}}]
    else:
        filtros = [{"property": "Empresa", "title": {"equals": fila["empresa"]}},
                   {"property": "Puesto", "rich_text": {"equals": fila["puesto"]}}]
    filtros.append({"property": "Usuario", "relation": {"contains": usuaria_notion}})
    halladas = _notion("post", f"databases/{notion.NOTION_DB_OFERTAS}/query",
                       {"filter": {"and": filtros}, "page_size": 10})["results"]
    for pagina in halladas:
        duenas = [notion.normalizar_id(r["id"]) for r in pagina["properties"]["Usuario"]["relation"]]
        if duenas == [notion.normalizar_id(usuaria_notion)]:
            return notion.normalizar_id(pagina["id"])
    return None


def exportar(c, usuario_id: str, usuaria_notion: str, corte: datetime, *, simulacro: bool, confirmar) -> dict:
    """Export the rows of `usuario_id` changed after `corte`. `confirmar` commits each new mapping,
    so an interrupted run keeps what it did. Returns the report."""
    de_quien = {"u": usuario_id, "corte": corte.astimezone(timezone.utc)}
    esquema = _notion("get", f"databases/{notion.NOTION_DB_OFERTAS}")["properties"]
    tipos = {nombre: prop["type"] for nombre, prop in esquema.items()}
    informe = {"filas": 0, "actualizadas": 0, "creadas": 0, "fallidas": []}
    ausentes = set()
    for fila in c.execute(text(_FILAS), de_quien).mappings().all():
        informe["filas"] += 1
        fila_id = str(fila["id"])
        try:
            paginas = list(c.execute(text(
                "SELECT notion_page_id FROM ofertas_notion WHERE usuario_id = :u AND oferta_usuaria_id = :i "
                "ORDER BY notion_page_id"), {"u": usuario_id, "i": fila_id}).scalars())
            mapeada = bool(paginas)
            if not mapeada:
                adoptada = _pagina_existente(fila, usuaria_notion)
                paginas = [adoptada] if adoptada else []
            props, faltan = propiedades(fila, tipos, nueva=not paginas)
            ausentes |= faltan
            if not simulacro:
                for pagina_id in paginas:
                    _notion("patch", f"pages/{pagina_id}", {"properties": props})
                if not paginas:
                    props["Usuario"] = {"relation": [{"id": usuaria_notion}]}
                    creada = _notion("post", "pages", {"parent": {"database_id": notion.NOTION_DB_OFERTAS},
                                                       "properties": props})
                if not mapeada:
                    c.execute(text(
                        "INSERT INTO ofertas_notion (notion_page_id, usuario_id, oferta_usuaria_id, ambigua) "
                        "VALUES (:p, :u, :i, false) ON CONFLICT (notion_page_id) DO UPDATE SET usuario_id = :u, "
                        "oferta_usuaria_id = :i, ambigua = false WHERE ofertas_notion.oferta_usuaria_id IS NULL"),
                        {"p": paginas[0] if paginas else notion.normalizar_id(creada["id"]),
                         "u": usuario_id, "i": fila_id})
                    confirmar()
            informe["actualizadas" if paginas else "creadas"] += 1
        except requests.RequestException as error:
            informe["fallidas"].append({"empresa": fila["empresa"], "puesto": fila["puesto"],
                                        "error": describir_error(error)})
    informe["eliminadas_tras_el_corte"] = list(c.execute(text(
        "SELECT url_normalizada FROM huellas_eliminadas WHERE usuario_id = :u AND eliminada_en > :corte "
        "ORDER BY url_normalizada"), de_quien).scalars())
    informe["propiedades_ausentes"] = sorted(ausentes)
    return informe
