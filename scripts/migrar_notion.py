"""One-off copy of the Notion offers into Postgres (migracion-notion-neon, F1-4; R11-R16).

Notion is only read. This part is the pure translation: `traducir_ficha` turns one Notion page
into rows, `planificar` merges the pages that describe the same offer (same normalised URL)
and stops, before anything is written, on a state or a user the schema cannot take (D8, R14).
"""
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import notion  # noqa: E402
from catalogo_ofertas import normalizar_url  # noqa: E402

# Ordered from least to most advanced: when one user has several pages for the same offer, the
# most advanced state wins, so a newer "Pendiente" duplicate never hides a sent application.
ESTADOS = ("Pendiente", "Caducada", "Descartado", "Aprobado", "En proceso", "Enviado",
           "Enviado a empresa", "Contactada directamente", "Entrevista", "Rechazado")
ESTADOS_DE_CANDIDATURA = {"Enviado", "Enviado a empresa", "Entrevista", "Rechazado",
                          "Contactada directamente"}
MODALIDADES = ("Remoto", "Hibrido", "Presencial")

# column -> Notion property
_OFERTA = {"url": "Link oferta", "empresa": "Empresa", "puesto": "Puesto",
           "descripcion": "Descripción", "ubicacion": "Ubicación", "modalidad": "Modalidad",
           "salario_publicado": "Salario", "tipo_contrato": "Tipo Contrato", "idioma": "Idioma",
           "fecha_publicacion": "Fecha Publicacion", "contacto_nombre": "Nombre Contacto",
           "contacto_email": "Email empresa", "contacto_telefono": "Teléfono Contacto"}
_PERSONAL = {"estado": "Estado", "notas": "Notas", "encaje": "Encaje", "avisos": "Avisos",
             "verificada": "Verificada", "fase": "Fase", "seguimiento": "Seguimiento",
             "fecha_entrevista": "Fecha entrevista", "formato_tecnico": "Formato técnico",
             "palabras_clave": "Palabras clave", "link_prep": "Link Prep"}
_FECHAS = {"fecha_publicacion", "seguimiento", "fecha_entrevista", "fecha_envio", "enviada"}
_CANDIDATURA = {"via_envio": "Via envio", "modo_contratacion": "Modo contratación",
                "fecha_envio": "Fecha envio", "email_enviado": "Email Enviado"}


class ParadaDeCopia(Exception):
    """The copy must not go on. The message is safe to print: no tokens, no database URLs."""


@dataclass
class SinCuenta:
    """A Notion user with no account in Postgres."""
    nombre: str


@dataclass
class Ficha:
    page_id: str
    creada: str
    editada: str
    clave: str
    oferta: dict
    usuarias: list
    sin_relacion: bool
    personal: dict
    candidatura: dict | None
    documentos: list
    eventos: list
    problemas: list


@dataclass
class Plan:
    ofertas: dict    # url key -> catalogue fields
    filas: dict      # (url key, user id) -> personal row with its application, documents, events
    puente: list     # (page id, url key, user id or None when the page is ambiguous)
    fusiones: dict   # url key -> page ids, for the keys with more than one page
    paginas: list    # page ids, the winning (last edited) page of each offer first
    sin_relacion: list


def _valor(prop):
    """A Notion property as a plain value; None when empty."""
    if not prop:
        return None
    dato = prop.get(prop.get("type"))
    if prop.get("type") in ("title", "rich_text"):
        return "".join(t.get("plain_text", "") for t in dato or []).strip() or None
    if prop.get("type") == "select":
        return (dato or {}).get("name") or None
    if prop.get("type") == "multi_select":
        return [o["name"] for o in dato or []] or None
    if prop.get("type") == "date":
        return (dato or {}).get("start") or None
    if prop.get("type") == "number":
        return dato
    return dato or None  # url, email, phone_number, checkbox


def _campos(props, mapa) -> dict:
    salida = {}
    for columna, propiedad in mapa.items():
        valor = _valor(props.get(propiedad))
        if valor is not None:
            salida[columna] = valor[:10] if columna in _FECHAS else valor
    return salida


def mapa_de_usuarias(paginas, id_por_emails) -> dict:
    """Notion user page id -> account id (or `SinCuenta`). `id_por_emails` only reads."""
    mapa = {}
    for pagina in paginas:
        props = pagina.get("properties", {})
        emails = notion.emails_de_usuario(props)
        cuenta = id_por_emails(emails) if emails else None
        nombre = _valor(props.get("Name")) or pagina["id"]
        mapa[notion.normalizar_id(pagina["id"])] = str(cuenta) if cuenta else SinCuenta(nombre)
    return mapa


def traducir_ficha(pagina, mapa_usuarias, veronica_id) -> Ficha:
    """One Notion offer page as rows. Pure: problems are collected, not raised."""
    props = pagina.get("properties", {})
    page_id = notion.normalizar_id(pagina["id"])
    problemas, usuarias = [], []

    relacion = [notion.normalizar_id(r.get("id")) for r in (props.get("Usuario") or {}).get("relation") or []]
    for usuario in relacion:
        cuenta = mapa_usuarias.get(usuario)
        if cuenta is None:
            problemas.append(f"user page {usuario} is not in the Users database")
        elif isinstance(cuenta, SinCuenta):
            problemas.append(f"user '{cuenta.nombre}' has no account")
        elif cuenta not in usuarias:  # two Users pages of one person are one account
            usuarias.append(cuenta)

    oferta = _campos(props, _OFERTA)
    if oferta.get("modalidad") not in MODALIDADES:
        oferta.pop("modalidad", None)
    if oferta.get("idioma") not in ("es", "en"):
        oferta.pop("idioma", None)
    oferta.setdefault("empresa", "")
    oferta.setdefault("puesto", "")

    personal = _campos(props, _PERSONAL)
    if "encaje" in personal:
        personal["encaje"] = round(personal["encaje"])
    estado = personal.get("estado")
    if estado not in ESTADOS:
        problemas.append(f"unknown state '{estado or '(empty)'}' in page {page_id}")

    candidatura = _campos(props, _CANDIDATURA)
    enviada = (_valor(props.get("Fecha Envio Empresa")) or "")[:10]
    documentos = []
    cv = _campos(props, {"link_drive": "Link CV Drive", "nombre": "CV usado"})
    if cv:
        documentos.append({"tipo": "cv", **cv})
    carta = _campos(props, {"texto": "Carta Enviada", "aviso_autonoma": "Aviso autónoma en carta"})
    if carta:
        documentos.append({"tipo": "carta", **carta})
    hay_candidatura = (estado in ESTADOS_DE_CANDIDATURA or documentos
                       or {"via_envio", "fecha_envio", "email_enviado"} & set(candidatura))
    eventos = []
    if hay_candidatura:
        fechas = (("envio", candidatura.get("fecha_envio")), ("enviado_empresa", enviada),
                  ("entrevista", personal.get("fecha_entrevista")))
        eventos = [(tipo, fecha) for tipo, fecha in fechas if fecha]
        if enviada:
            candidatura.setdefault("fecha_envio", enviada)

    return Ficha(
        page_id=page_id, creada=pagina.get("created_time", ""), editada=pagina.get("last_edited_time", ""),
        clave=normalizar_url(oferta.get("url"), f"{oferta['empresa']}|{oferta['puesto']}"),
        oferta=oferta, usuarias=usuarias or ([] if relacion else [str(veronica_id)]),
        sin_relacion=not relacion, personal=personal,
        candidatura=candidatura if hay_candidatura else None,
        documentos=documentos, eventos=eventos, problemas=problemas)


def _fila_de(fichas: list, oferta: dict) -> dict:
    """The personal row of one user from her pages of one offer, oldest first."""
    personal, candidatura, documentos, eventos = {}, None, {}, []
    for ficha in fichas:
        personal.update(ficha.personal)
        if ficha.candidatura is not None:
            candidatura = {**(candidatura or {}), **ficha.candidatura}
        for doc in ficha.documentos:
            documentos[doc["tipo"]] = {**documentos.get(doc["tipo"], {}), **doc}
        eventos += [e for e in ficha.eventos if e not in eventos]
    personal["estado"] = max((f.personal["estado"] for f in fichas), key=ESTADOS.index)
    notas = dict.fromkeys(f.personal["notas"] for f in fichas if f.personal.get("notas"))
    if notas:
        personal["notas"] = "\n".join(notas)
    # What her newest page says differently from the shared catalogue stays hers (D6).
    correcciones = {k: v for k, v in fichas[-1].oferta.items() if k != "url" and v and v != oferta.get(k)}
    return {"personal": personal, "candidatura": candidatura, "documentos": list(documentos.values()),
            "eventos": eventos, "correcciones": correcciones, "creada": min(f.creada for f in fichas)}


def planificar(fichas: list) -> Plan:
    """Merge the pages by URL key and by user, or stop with every problem at once."""
    problemas = list(dict.fromkeys(p for f in fichas for p in f.problemas))
    if problemas:
        raise ParadaDeCopia("the copy stopped, nothing was written:\n- " + "\n- ".join(problemas))
    por_clave = {}
    for ficha in sorted(fichas, key=lambda f: (f.editada, f.page_id)):
        por_clave.setdefault(ficha.clave, []).append(ficha)
    plan = Plan({}, {}, [], {}, [], [f.page_id for f in fichas if f.sin_relacion])
    for clave, grupo in por_clave.items():
        oferta = {}
        for ficha in grupo:  # the last edited page wins; an empty field never erases one
            oferta.update({k: v for k, v in ficha.oferta.items() if v})
        plan.ofertas[clave] = {"empresa": "", "puesto": "", **oferta}
        for usuaria in dict.fromkeys(u for f in grupo for u in f.usuarias):
            plan.filas[clave, usuaria] = _fila_de([f for f in grupo if usuaria in f.usuarias], oferta)
        plan.puente += [(f.page_id, clave, f.usuarias[0] if len(f.usuarias) == 1 else None) for f in grupo]
        plan.paginas += [f.page_id for f in reversed(grupo)]
        if len(grupo) > 1:
            plan.fusiones[clave] = sorted(f.page_id for f in grupo)
    plan.puente.sort()
    return plan


def _base(url: str) -> tuple:
    """Server and database a URL points at; Neon's pooled host is the same database."""
    partes = urlsplit(url)
    nombre, _, resto = (partes.hostname or "").lower().partition(".")
    return (nombre.removesuffix("-pooler"), resto, partes.port or 5432, partes.path.strip("/"))


def comprobar_destino(destino: str, produccion: str, *, simulacro: bool) -> None:
    """A dry run never targets production, and fails closed when production is unknown (R12)."""
    if not simulacro:
        return
    if not produccion:
        raise ParadaDeCopia("set DATABASE_URL_PRODUCCION so the dry run can refuse the production database")
    if _base(destino) == _base(produccion):
        raise ParadaDeCopia("--simulacro refuses to run against the production database: use a Neon branch")
