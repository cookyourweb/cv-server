"""One-off copy of the Notion offers into Postgres (migracion-notion-neon, F1-4; R11-R16).

Notion is only read. A re-run never brings back a row the user deleted (footprint or tombstone,
D21): it is skipped and counted apart. `traducir_ficha` turns one page into rows, `planificar` merges the pages of
the same offer (same normalised URL) and stops, before anything is written, on a state or a user
the schema cannot take (D8, R14). `migrar` writes, copies the stored vectors and recounts inside
one transaction: any failure, and every dry run, rolls it back.

It also brings each user's profile (`copiar_perfiles`, D35); `--solo-perfiles` does only that.

Usage:
    python scripts/migrar_notion.py --simulacro|--aplicar --veronica-email ADDRESS
        [--solo-perfiles] [--eliminadas eliminadas.json] [--informe report.json]

Environment (never printed): NOTION_TOKEN_LECTURA (a read-only integration), NOTION_DB_OFERTAS,
NOTION_DB_USUARIOS, DATABASE_URL (the target) and, for --simulacro, DATABASE_URL_PRODUCCION.
"""
import argparse
import json
import os
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text  # noqa: E402

import base_de_datos  # noqa: E402
import notion  # noqa: E402
import usuarias  # noqa: E402
from catalogo_ofertas import CatalogoOfertas, normalizar_url  # noqa: E402
from llm import describir_error  # noqa: E402
from repositorio import MAXIMO_EVITAR, RepositorioDeUsuaria  # noqa: E402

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
            "eventos": eventos, "correcciones": correcciones, "creada": min(f.creada for f in fichas),
            "paginas": [f.page_id for f in fichas]}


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


def recuento(esperado, real) -> list[str]:
    """Differences between two {(user id, state): rows} counts; empty when they match (R15)."""
    return [f"user {u}, state '{e}': expected {esperado.get((u, e), 0)}, found {real.get((u, e), 0)}"
            for u, e in sorted(set(esperado) | set(real))
            if esperado.get((u, e), 0) != real.get((u, e), 0)]


def _crear(c, tabla: str, clave: dict, resto: dict) -> str:
    """Insert the row unless its unique key already exists; return its id either way. An existing
    row is never rewritten, so a second run changes nothing. Names come from this module only."""
    valores = {**clave, **resto}
    nuevo = c.execute(text(
        f"INSERT INTO {tabla} ({', '.join(valores)}) VALUES ({', '.join(':' + k for k in valores)}) "
        f"ON CONFLICT ({', '.join(clave)}) DO NOTHING RETURNING id"), valores).scalar_one_or_none()
    if nuevo is None:
        condicion = " AND ".join(f"{k} = :{k}" for k in clave)
        nuevo = c.execute(text(f"SELECT id FROM {tabla} WHERE {condicion}"), clave).scalar_one()
    return str(nuevo)


def filas_borradas(plan: Plan, huellas: set, lapidas: set, existentes: set) -> set:
    """The (url key, user id) rows she deleted: a footprint for the offer, or a tombstone for one
    of its pages (D21). A row that exists is not deleted, even if it left a tombstone behind."""
    return {quien for quien, fila in plan.filas.items()
            if quien not in existentes and (quien in huellas or lapidas.intersection(fila["paginas"]))}


def _borradas(c, plan: Plan) -> set:
    """`filas_borradas` with what the database says today."""
    de_quien = {"u": sorted({u for _, u in plan.filas})}
    huellas = {(url, u) for url, u in c.execute(text(
        "SELECT url_normalizada, usuario_id::text FROM huellas_eliminadas "
        "WHERE usuario_id = ANY(CAST(:u AS uuid[]))"), de_quien)}
    existentes = {(url, u) for url, u in c.execute(text(
        "SELECT o.url_normalizada, ou.usuario_id::text FROM ofertas_usuaria ou "
        "JOIN ofertas o ON o.id = ou.oferta_id WHERE ou.usuario_id = ANY(CAST(:u AS uuid[]))"), de_quien)}
    lapidas = set(c.execute(text(
        "SELECT notion_page_id FROM ofertas_notion WHERE notion_page_id = ANY(:p) "
        "AND usuario_id IS NULL AND oferta_usuaria_id IS NULL AND NOT ambigua"),
        {"p": [p for p, _, _ in plan.puente]}).scalars())
    return filas_borradas(plan, huellas, lapidas, existentes)


def copiar(c, plan: Plan) -> tuple[dict, set]:
    """Write the plan in the order of the design. Returns (url key -> catalogue offer id, the
    (url key, user id) rows skipped because she deleted them)."""
    catalogo = CatalogoOfertas(c)
    ofertas = {}
    for clave, campos in plan.ofertas.items():
        resto = dict(campos)
        ofertas[clave], _ = catalogo.obtener_o_crear(
            resto.pop("url", None), resto.pop("empresa"), resto.pop("puesto"), **resto)

    borradas = _borradas(c, plan)
    vivas = {k: fila for k, fila in plan.filas.items() if k not in borradas}
    filas = {}
    for (clave, usuaria), fila in vivas.items():
        personal = dict(fila["personal"])
        if fila["correcciones"]:
            personal["correcciones"] = json.dumps(fila["correcciones"], ensure_ascii=False)
        if fila["creada"]:
            personal["creado_en"] = fila["creada"]
        filas[clave, usuaria] = _crear(c, "ofertas_usuaria",
                                       {"usuario_id": usuaria, "oferta_id": ofertas[clave]}, personal)

    for page_id, clave, usuaria in plan.puente:  # an ambiguous page points at no row (D9)
        ambigua = usuaria is None
        if (clave, usuaria) in borradas:  # a new page of a deleted row is born a tombstone (D21)
            usuaria = None
        c.execute(text(
            "INSERT INTO ofertas_notion (notion_page_id, usuario_id, oferta_usuaria_id, ambigua) "
            "VALUES (:p, :u, :f, :a) ON CONFLICT (notion_page_id) DO NOTHING"),
            {"p": page_id, "u": usuaria, "f": filas.get((clave, usuaria)), "a": ambigua})

    for (clave, usuaria), fila in vivas.items():
        if fila["candidatura"] is None:
            continue
        candidatura = _crear(c, "candidaturas", {"oferta_usuaria_id": filas[clave, usuaria]},
                             {"usuario_id": usuaria, **fila["candidatura"]})
        dueno = {"usuario_id": usuaria}
        for doc in fila["documentos"]:
            resto = {k: v for k, v in doc.items() if k != "tipo"}
            _crear(c, "documentos", {"candidatura_id": candidatura, "tipo": doc["tipo"]}, {**dueno, **resto})
        for tipo, fecha in fila["eventos"]:
            _crear(c, "eventos", {"candidatura_id": candidatura, "tipo": tipo, "fecha": fecha}, dueno)
    return ofertas, borradas


def copiar_huellas(c, plan: Plan, eliminadas, veronica_id: str) -> list[str]:
    """Footprints of the offers she deleted in the panel, so the search never brings them back.
    Returns the ids skipped: nothing to identify them by, or a live page still holds the offer."""
    omitidas = []
    for entrada in eliminadas:
        registro = entrada.get("registro", {})
        url, empresa, puesto = (registro.get(k) for k in ("enlace", "empresa", "puesto"))
        clave = normalizar_url(url, f"{empresa or ''}|{puesto or ''}") if url or empresa else None
        if clave is None or (clave, veronica_id) in plan.filas:
            omitidas.append(str(registro.get("id")))
            continue
        c.execute(text(
            "INSERT INTO huellas_eliminadas (usuario_id, url_normalizada, copia, eliminada_en) "
            "VALUES (:u, :l, :c, coalesce(CAST(:f AS timestamptz), now())) "
            "ON CONFLICT (usuario_id, url_normalizada) DO NOTHING"),
            {"u": veronica_id, "l": clave, "c": json.dumps(registro, ensure_ascii=False),
             "f": entrada.get("cuando")})
    return omitidas


def copiar_vectores(c, plan: Plan, ofertas: dict) -> int:
    """Copy stored embeddings to the catalogue, without calling any model (R16). The winning
    page of each offer goes first. Old rows may hold the page id with dashes."""
    clave_de = {page_id: clave for page_id, clave, _ in plan.puente}
    for page_id in plan.paginas:
        c.execute(text(
            "INSERT INTO ofertas_embeddings (oferta_id, modelo, huella, vector, creado_en) "
            "SELECT :o, modelo, huella, vector, creado_en FROM embeddings_oferta "
            "WHERE replace(lower(notion_page_id), '-', '') = :p ORDER BY creado_en DESC "
            "ON CONFLICT (oferta_id, modelo) DO NOTHING"), {"o": ofertas[clave_de[page_id]], "p": page_id})
    return c.execute(text("SELECT count(*) FROM ofertas_embeddings WHERE oferta_id = ANY(CAST(:i AS uuid[]))"),
                     {"i": list(ofertas.values())}).scalar_one()


def comprobar_recuento(c, plan: Plan, borradas: set) -> Counter:
    """Compare what the database holds with what the pages say, or stop (R15). The rows she
    deleted are not expected."""
    esperado = Counter((u, fila["personal"]["estado"]) for (clave, u), fila in plan.filas.items()
                       if (clave, u) not in borradas)
    real = {(u, e): n for u, e, n in c.execute(text(
        "SELECT usuario_id::text, estado, count(*) FROM ofertas_usuaria "
        "WHERE usuario_id = ANY(CAST(:u AS uuid[])) GROUP BY 1, 2"),
        {"u": sorted({u for _, u in plan.filas})})}
    fallos = recuento(esperado, real)
    for que, sql, claves, hay in (
            ("offers", "SELECT count(*) FROM ofertas WHERE url_normalizada = ANY(:k)",
             list(plan.ofertas), len(plan.ofertas)),
            ("Notion page links", "SELECT count(*) FROM ofertas_notion WHERE notion_page_id = ANY(:k)",
             [p for p, _, _ in plan.puente], len(plan.puente))):
        total = c.execute(text(sql), {"k": claves}).scalar_one()
        if total != hay:
            fallos.append(f"{que}: expected {hay}, found {total}")
    if fallos:
        raise ParadaDeCopia("the recount does not add up:\n- " + "\n- ".join(fallos))
    return esperado


# `ficha_usuaria` column -> (key of `notion._perfil_de_pagina`, maximum length)
_FICHA = {"nombre_cv": ("nombre", 200), "email_cv": ("email_cv", 254), "telefono": ("telefono", 100),
          "linkedin": ("linkedin", 2000), "perfil_texto": ("perfil", 10000),
          "cv_master_url": ("cv_master_url", 2000), "cv_master_url_es": ("cv_master_url_es", 2000),
          "cv_master_file_id": ("cv_master_file_id", 200)}
# `perfil` column -> name in the report
_BUSQUEDA = {"rol": "rol", "stack": "stack", "modalidad": "modalidad", "ubicacion": "ciudad",
             "salario_min": "salario_min", "evitar": "evitar", "ciudades_hibrido": "ciudades_hibrido"}


def _activa(pagina) -> bool:
    props = pagina.get("properties", {})  # as `notion.usuario_activo`: no property means active
    return bool(props["Activo"].get("checkbox")) if "Activo" in props else True


def _de_la_pagina(pagina) -> tuple[dict, dict]:
    """(contact data, search preferences) of one Notion user page, read as the live adapter does."""
    perfil = notion._perfil_de_pagina(pagina)
    ficha = {columna: (perfil[clave] or "").strip()[:tope] for columna, (clave, tope) in _FICHA.items()}
    busqueda = {
        "rol": perfil["rol"].strip(), "stack": perfil["stack"],
        "modalidad": [m.lower() for m in perfil["modalidad"]],
        "ciudades_hibrido": perfil["ciudades_hibrido"],
        "ubicacion": perfil["ciudad"].strip(),
        "salario_min": max(int(perfil["salario_min"]), 0),
        "evitar": notion._texto_rico(pagina.get("properties", {}).get("Evitar")).strip()[:MAXIMO_EVITAR]}
    return ficha, busqueda


def perfiles_de(paginas, id_por_emails) -> tuple[dict, list, int]:
    """(account id -> (contact data, search preferences, active), names with no account, mailboxes
    of those users that their account does not have). Pure: `id_por_emails` only reads."""
    por_cuenta, sin_cuenta, alias = {}, [], 0
    for pagina in sorted(paginas, key=lambda p: p.get("last_edited_time", "")):
        emails = notion.emails_de_usuario(pagina.get("properties", {}))
        cuenta = id_por_emails(emails) if emails else None
        if not cuenta:
            sin_cuenta.append(_valor(pagina["properties"].get("Name")) or pagina["id"])
            continue
        alias += sum(1 for e in emails if str(id_por_emails([e]) or "") != str(cuenta))
        por_cuenta.setdefault(str(cuenta), []).append(pagina)
    perfiles = {}
    for cuenta, suyas in por_cuenta.items():
        activas = [p for p in suyas if _activa(p)]
        ficha, busqueda = {}, {}
        for pagina in activas or suyas:  # oldest first: the last edited wins, an empty field never
            nueva_ficha, nueva_busqueda = _de_la_pagina(pagina)
            ficha = {k: v or ficha.get(k) or None for k, v in nueva_ficha.items()}
            busqueda.update({k: v for k, v in nueva_busqueda.items() if v})
        perfiles[cuenta] = (ficha, busqueda, bool(activas))
    return perfiles, sin_cuenta, alias


def copiar_perfiles(c, paginas_usuarias) -> dict:
    """Bring each account's profile from Notion (D35). Notion is the truth until the cut: the
    contact data mirrors it (clearing included) and a search preference is overwritten, but an
    empty one never erases what she typed in the panel's sign-up. Only what differs is written,
    so a second run changes nothing. Returns the report: field names, never values."""
    paginas_usuarias = list(paginas_usuarias)
    perfiles, sin_cuenta, alias = perfiles_de(paginas_usuarias, lambda e: usuarias.id_por_emails(e, c))
    cambios = {}
    for usuario_id, (ficha, busqueda, activo) in perfiles.items():
        repo = RepositorioDeUsuaria(c, usuario_id)
        antes = repo.obtener_ficha()
        nueva = {**ficha, "activo": activo}
        distintos = [k for k, v in nueva.items() if v != (antes or {"activo": True}).get(k)]
        if antes is None or distintos:
            repo.guardar_ficha(nueva)
        nombres = ["perfil" if k == "perfil_texto" else k for k in distintos]

        previo = repo.obtener_perfil()
        nuevos = {k: v for k, v in busqueda.items() if previo is None or previo[k] != v}
        if nuevos:
            if "salario_min" in nuevos and not (previo or {}).get("salario_moneda"):
                nuevos["salario_moneda"] = "EUR"  # the Notion field is in euros
            columnas = list(nuevos)  # names from this module only
            c.execute(text(
                f"INSERT INTO perfil (usuario_id, {', '.join(columnas)}) "
                f"VALUES (:u, {', '.join(':' + k for k in columnas)}) ON CONFLICT (usuario_id) DO UPDATE SET "
                f"{', '.join(f'{k} = EXCLUDED.{k}' for k in columnas)}, actualizado_en = now()"),
                {**nuevos, "u": usuario_id})
            nombres += [_BUSQUEDA[k] for k in columnas if k in _BUSQUEDA]
        if nombres:
            cambios[usuario_id] = sorted(nombres)
    sin_reconocer = {}
    for pagina in paginas_usuarias:
        if notion.separar_modalidad(notion._opciones_de_modalidad(pagina))[2]:
            cuenta = usuarias.id_por_emails(notion.emails_de_usuario(pagina.get("properties", {})), c)
            if cuenta:
                sin_reconocer[str(cuenta)] = ["modalidad"]
    return {"cambios": cambios, "sin_cuenta": sin_cuenta, "alias_sin_cuenta": alias,
            "sin_reconocer": sin_reconocer}


def migrar(c, paginas_ofertas, paginas_usuarias, *, veronica_email: str, eliminadas=()) -> dict:
    """Translate, write and recount inside the caller's transaction. Returns the report."""
    veronica = usuarias.id_por_emails([veronica_email], c)
    if veronica is None:
        raise ParadaDeCopia("--veronica-email has no account")
    veronica = str(veronica)
    mapa = mapa_de_usuarias(paginas_usuarias, lambda emails: usuarias.id_por_emails(emails, c))
    vivas = [p for p in paginas_ofertas if not (p.get("archived") or p.get("in_trash"))]
    plan = planificar([traducir_ficha(p, mapa, veronica) for p in vivas])

    ofertas, borradas = copiar(c, plan)
    perfiles = copiar_perfiles(c, paginas_usuarias)
    omitidas = copiar_huellas(c, plan, eliminadas, veronica)
    vectores = copiar_vectores(c, plan, ofertas)
    esperado = comprobar_recuento(c, plan, borradas)
    return {
        "perfiles": perfiles,
        "paginas": len(vivas), "ofertas": len(ofertas), "filas": len(plan.filas) - len(borradas),
        "omitidas": {"skipped: deleted by the user": len(borradas)},
        "por_usuaria_y_estado": [[u, e, n] for (u, e), n in sorted(esperado.items())],
        "sin_relacion": plan.sin_relacion,
        "ambiguas": [p for p, _, u in plan.puente if u is None],
        "fusiones": plan.fusiones, "vectores": vectores,
        "huellas": len(eliminadas) - len(omitidas), "huellas_omitidas": omitidas}


def leer_notion(token: str, db_ofertas: str) -> tuple[list, list]:
    """(offer pages, user pages). Queries only: nothing here can write to Notion (R11). Without
    `db_ofertas` only the users are read."""
    notion.NOTION_TOKEN = token
    base = "https://api.notion.com/v1"
    ofertas = (notion._consultar_todo(f"{base}/databases/{db_ofertas}/query", {"page_size": 100})
               if db_ofertas else [])
    personas = notion._consultar_todo(f"{base}/data_sources/{notion.ds_usuarios()}/query",
                                      {"page_size": 100}, version=notion.VERSION_NOTION_DATA_SOURCES)
    return ofertas, personas


def _argumentos(argv):
    analizador = argparse.ArgumentParser(description="Copy the Notion offers into Postgres.")
    modo = analizador.add_mutually_exclusive_group(required=True)
    modo.add_argument("--simulacro", action="store_true", help="write, recount and roll back")
    modo.add_argument("--aplicar", action="store_true", help="commit the copy")
    analizador.add_argument("--veronica-email", required=True, help="owner of the pages with no user")
    analizador.add_argument("--eliminadas", type=Path, help="eliminadas.json of the local panel")
    analizador.add_argument("--solo-perfiles", action="store_true",
                            help="copy only the users' profiles; offers are not read or written")
    analizador.add_argument("--informe", type=Path, help="where to write the report (JSON)")
    return analizador.parse_args(argv)


def main(argv=None) -> int:
    args = _argumentos(argv)
    try:
        de_ofertas = () if args.solo_perfiles else ("NOTION_DB_OFERTAS",)
        for nombre in ("DATABASE_URL", "NOTION_TOKEN_LECTURA", *de_ofertas):
            if not os.getenv(nombre):
                raise ParadaDeCopia(f"set {nombre} in the environment")
        destino = os.environ["DATABASE_URL"]
        comprobar_destino(destino, os.getenv("DATABASE_URL_PRODUCCION", ""), simulacro=args.simulacro)
        eliminadas = json.loads(args.eliminadas.read_text()) if args.eliminadas else []
        paginas_ofertas, paginas_usuarias = leer_notion(os.environ["NOTION_TOKEN_LECTURA"],
                                                        None if args.solo_perfiles
                                                        else os.environ["NOTION_DB_OFERTAS"])
        motor = base_de_datos.crear_motor(destino)
        try:
            with motor.connect() as conexion:  # leaving without commit rolls everything back
                transaccion = conexion.begin()
                informe = ({"perfiles": copiar_perfiles(conexion, paginas_usuarias)} if args.solo_perfiles
                           else migrar(conexion, paginas_ofertas, paginas_usuarias,
                                       veronica_email=args.veronica_email, eliminadas=eliminadas))
                transaccion.rollback() if args.simulacro else transaccion.commit()
        finally:
            motor.dispose()
    except ParadaDeCopia as parada:
        print(f"error: {parada}", file=sys.stderr)
        return 1
    except Exception as error:  # third-party messages may carry URLs or tokens (R34)
        print(f"error: the copy failed: {describir_error(error)}", file=sys.stderr)
        return 1
    informe = {"simulacro": args.simulacro, **informe}
    salida = json.dumps(informe, ensure_ascii=False, indent=1)
    if args.informe:
        args.informe.write_text(salida)
    print(salida)
    return 0


if __name__ == "__main__":
    sys.exit(main())
