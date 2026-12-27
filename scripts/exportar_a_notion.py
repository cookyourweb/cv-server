"""The way back to Notion after the cut (migracion-notion-neon, F1-9; R27, R28).

Exports ONE user's rows changed in Postgres after the cut: PATCH on the pages mapped in
`ofertas_notion`; without a mapping, a page of hers with the same offer is adopted, else one is
created; either way the mapping is kept, so a second run changes nothing and duplicates nothing.
Deletions are only listed: nothing is archived in Notion. No n8n involved.

Usage:
    python scripts/exportar_a_notion.py --corte 2027-01-03T18:00:00+01:00 \
        --veronica-email ADDRESS --simulacro|--aplicar

Environment (never printed, never an argument): DATABASE_URL, NOTION_TOKEN (the integration needs
read, update and insert content again), NOTION_DB_OFERTAS, NOTION_DB_USUARIOS.
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests  # noqa: E402
from sqlalchemy import text  # noqa: E402

import base_de_datos  # noqa: E402
import notion  # noqa: E402
import usuarias  # noqa: E402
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


class ParadaDeExportacion(Exception):
    """The export cannot start. The message is safe to print."""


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
    sin_fuente = []  # Notion has no property for the source she corrected: listed, not exported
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
            correcciones = fila["correcciones"] or {}
            if isinstance(correcciones, str):
                correcciones = json.loads(correcciones)
            if "fuente" in correcciones:
                sin_fuente.append({"empresa": fila["empresa"], "puesto": fila["puesto"],
                                   "fuente": correcciones["fuente"]})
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
    informe["fuente_no_exportada"] = sin_fuente
    return informe


def _instante(valor: str) -> datetime:
    instante = datetime.fromisoformat(valor)
    if instante.tzinfo is None:
        raise argparse.ArgumentTypeError("add the offset, for example +01:00")
    return instante


def _argumentos(argv):
    analizador = argparse.ArgumentParser(description="Export what changed since the cut back to Notion.",
                                         allow_abbrev=False)
    analizador.add_argument("--corte", type=_instante, required=True, help="time of the cut, with offset")
    analizador.add_argument("--veronica-email", required=True, help="account whose rows are exported")
    modo = analizador.add_mutually_exclusive_group(required=True)
    modo.add_argument("--simulacro", action="store_true", help="read and report, write nothing")
    modo.add_argument("--aplicar", action="store_true", help="write to Notion")
    return analizador.parse_args(argv)


def main(argv=None) -> int:
    args = _argumentos(argv)
    try:
        for nombre in ("DATABASE_URL", "NOTION_TOKEN", "NOTION_DB_OFERTAS", "NOTION_DB_USUARIOS"):
            if not os.getenv(nombre):
                raise ParadaDeExportacion(f"set {nombre} in the environment")
        motor = base_de_datos.crear_motor(os.environ["DATABASE_URL"])
        try:
            with motor.connect() as conexion:
                usuario_id = usuarias.id_por_emails([args.veronica_email], conexion)
                if usuario_id is None:
                    raise ParadaDeExportacion("--veronica-email has no account")
                perfil = notion.buscar_usuario_por_email(args.veronica_email)
                if not perfil or not perfil.get("notion_id"):
                    raise ParadaDeExportacion("--veronica-email is not an active page of the Users database")
                informe = exportar(conexion, str(usuario_id), perfil["notion_id"], args.corte,
                                   simulacro=args.simulacro, confirmar=conexion.commit)
        finally:
            motor.dispose()
    except ParadaDeExportacion as parada:
        print(f"error: {parada}", file=sys.stderr)
        return 1
    except Exception as error:  # third-party messages may carry URLs or tokens (R34)
        print(f"error: the export failed: {describir_error(error)}", file=sys.stderr)
        return 1
    print(json.dumps({"simulacro": args.simulacro, **informe}, ensure_ascii=False, indent=1))
    return 1 if informe["fallidas"] else 0


if __name__ == "__main__":
    sys.exit(main())
