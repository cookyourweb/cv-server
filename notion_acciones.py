"""The `/maquina` actions on a Notion offer page (F1-6b, D14/D15/D26). Phase A only.

"Read, then PATCH": Notion has no conditional update. One lock serialises the actions of this
process, so two clicks cannot both pass the check (a hand edit in Notion still can, as today).

Notion has no property for the send attempt and none is added: it is derived from the page id and
the `Fecha Envio Empresa` that the lock itself wrote, read back as Notion stored it. Reverting
clears the date, so the same attempt cannot revert twice.
"""
import threading
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import requests

import notion
from cvserver.dominio import transiciones
from errores import CVError
from repositorio_candidaturas import motivo_de_no_envio

NO_ENCONTRADA = "oferta no encontrada"
_CERROJO = threading.Lock()
_TROZO = 1900  # Notion caps one rich_text piece at 2000 characters; n8n cuts at 1900 today
# row column (as `RepositorioCandidaturas.detalle`) -> Notion property
_PROPIEDADES = {
    "empresa": "Empresa", "puesto": "Puesto", "estado": "Estado", "idioma": "Idioma",
    "descripcion": "Descripción", "url": "Link oferta", "ubicacion": "Ubicación", "modalidad": "Modalidad",
    "salario_publicado": "Salario", "tipo_contrato": "Tipo Contrato", "contacto_nombre": "Nombre Contacto",
    "contacto_email": "Email empresa", "contacto_telefono": "Teléfono Contacto", "notas": "Notas",
    "carta": "Carta Enviada", "cv": "Link CV Drive", "cv_usado": "CV usado", "fecha_envio": "Fecha envio",
    "enviado_empresa": "Fecha Envio Empresa", "email_enviado": "Email Enviado",
}


def _valor(prop: dict | None):
    """The plain value of a property, whatever its type."""
    prop = prop or {}
    for tipo in ("title", "rich_text"):
        if tipo in prop:
            return "".join(t.get("plain_text", "") for t in prop[tipo] or [])
    for tipo in ("select", "date"):
        if tipo in prop:
            return (prop[tipo] or {}).get("name" if tipo == "select" else "start")
    return prop.get("email") or prop.get("url") or prop.get("phone_number")


def _fila(pagina_id: str, props: dict) -> dict:
    fila = {columna: _valor(props.get(nombre)) for columna, nombre in _PROPIEDADES.items()}
    return {**fila, "id": pagina_id, "estado": fila["estado"] or "", "correcciones": {}}


def _leer(id_opaco: str) -> tuple[str, dict]:
    """(plain page id, properties). Unknown, foreign and malformed ids give the same 404."""
    base = notion._exigir_configuracion()
    pagina_id = notion.normalizar_id(id_opaco)
    props = None if pagina_id is None else notion._propiedades_de_oferta(pagina_id, base)
    if props is None:
        raise CVError(404, NO_ENCONTRADA)
    if len(notion._duenas(props)) > 1:
        raise CVError(409, "oferta ambigua", {"motivo": "ambigua"})
    return pagina_id, props


def _escribir(pagina_id: str, propiedades: dict) -> dict:
    """PATCH the page and return its properties as Notion stored them. ErrorDeNotion on failure."""
    try:
        resp = requests.patch(f"https://api.notion.com/v1/pages/{pagina_id}",
                              headers=notion.notion_headers(), json={"properties": propiedades}, timeout=15)
        if resp.status_code != 200:
            raise notion.ErrorDeNotion()
        return resp.json()["properties"]
    except (requests.RequestException, ValueError, KeyError):
        raise notion.ErrorDeNotion() from None


def _intento(pagina_id: str, enviada: str) -> str:
    return str(uuid.uuid5(uuid.UUID(pagina_id), enviada))


def detalle(id_opaco: str) -> dict:
    """The row plus the account e-mail of its owner (D28), None for a page without one."""
    pagina_id, props = _leer(id_opaco)
    duenas = notion._duenas(props)  # never more than one: `_leer`
    email = notion.email_de_usuaria(duenas[0]) if duenas else None
    return {**_fila(pagina_id, props), "email_usuaria": email}


def aplicar_accion(id_opaco: str, accion: str, intento: str | None = None) -> dict:
    regla = transiciones.ACCIONES[accion]
    with _CERROJO:
        pagina_id, props = _leer(id_opaco)
        fila = _fila(pagina_id, props)
        estado = fila["estado"]
        rechazo = {"cambiado": False, "estado_actual": estado}
        if estado not in regla.desde:
            return {**rechazo, "motivo": "estado"}
        cambios = {"Estado": {"select": {"name": regla.a}}}
        if accion == "bloquear-envio":
            motivo = motivo_de_no_envio(fila)
            if motivo:
                return {**rechazo, "motivo": motivo}
            ahora = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            cambios["Fecha Envio Empresa"] = {"date": {"start": ahora}}
        elif accion == "revertir-envio":
            enviada = fila["enviado_empresa"]
            if not enviada or _intento(pagina_id, enviada) != intento:
                return {**rechazo, "motivo": "intento"}
            cambios["Fecha Envio Empresa"] = {"date": None}
        nueva = _fila(pagina_id, _escribir(pagina_id, cambios))
    nuevo_intento = None
    if accion == "bloquear-envio":
        nuevo_intento = _intento(pagina_id, nueva["enviado_empresa"])
    return {"cambiado": True, "estado_actual": nueva["estado"], "intento": nuevo_intento, "fila": nueva}


def _rico(valor: str) -> dict:
    return {"rich_text": [{"text": {"content": valor[i:i + _TROZO]}} for i in range(0, len(valor), _TROZO)]}


def poner_documentos(id_opaco: str, carta: str | None, link_cv: str | None, cv_usado: str | None) -> None:
    """The properties n8n writes today on "Guardar Link CV", keeping an application date already set."""
    with _CERROJO:
        pagina_id, props = _leer(id_opaco)
        cambios = {}
        if carta:
            cambios["Carta Enviada"] = _rico(carta)
        if link_cv:
            cambios["Link CV Drive"] = {"url": link_cv}
            if cv_usado:
                cambios["CV usado"] = _rico(cv_usado)
        if not _fila(pagina_id, props)["fecha_envio"]:
            hoy = datetime.now(ZoneInfo("Europe/Madrid")).date().isoformat()
            cambios["Fecha envio"] = {"date": {"start": hoy}}
        _escribir(pagina_id, cambios)


def por_estado(estado: str, limite: int) -> list[dict]:
    """TEMPORARY (D20, deleted in F1-11b): `{id, usuario_id}` of every user, for the Phase A cron."""
    base = notion._exigir_configuracion()
    try:
        resp = requests.post(f"https://api.notion.com/v1/databases/{base}/query", headers=notion.notion_headers(),
                             json={"filter": {"property": "Estado", "select": {"equals": estado}},
                                   "page_size": limite}, timeout=15)
        if resp.status_code != 200:
            raise notion.ErrorDeNotion()
        paginas = resp.json()["results"]
    except (requests.RequestException, ValueError, KeyError):
        raise notion.ErrorDeNotion() from None
    return [{"id": notion.normalizar_id(p["id"]),
             "usuario_id": next(iter(notion._duenas(p.get("properties") or {})), None)} for p in paginas]
