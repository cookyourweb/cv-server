"""Notion adapter of the ports in `cvserver.puertos`: a thin wrapper of `notion.py`."""
import logging

from sqlalchemy.exc import SQLAlchemyError

import base_de_datos
import embeddings
import encaje_semantico
import notion
import notion_acciones
import notion_resumen
import usuarias
import vectores
from errores import CVError

logger = logging.getLogger(__name__)


class UsuariasNotion:
    perfil_basta_sin_master = True  # today's behaviour: the Notion record carries a profile text

    def __init__(self, buscar=None, paginas=None, crear=None):
        # Looked up on each use, so replacing a function in `notion` still takes effect.
        self._buscar = buscar or notion.buscar_usuario_por_email
        self._paginas = paginas or notion.paginas_usuarios_activos
        self._crear = crear or notion.crear_usuario_en_notion

    def perfil_por_email(self, email: str) -> dict | None:
        return self._buscar(email)

    def activas(self) -> list[dict]:
        return [_resumen(pagina) for pagina in self._paginas()]

    def paginas(self) -> list:
        """The raw pages (`/usuarios?formato=notion`). Notion only: not part of the port."""
        return self._paginas()

    def configurada(self) -> bool:
        return bool(notion.NOTION_DB_USUARIOS)

    def para_puntuar(self) -> list[dict]:
        return notion.usuarios_activos()

    def crear(self, datos: dict) -> dict:
        return self._crear(datos)


class OfertasNotion:
    campo_id = "notion_page_id"
    etiqueta = "notion"

    def __init__(self, crear_oferta=None, buscar_oferta=None, anotar_cv=None):
        self._crear = crear_oferta or notion.crear_oferta_en_notion
        self._buscar = buscar_oferta or notion.buscar_oferta_en_notion
        self._anotar = anotar_cv or notion.guardar_link_cv_en_notion
        self._neon = {}  # Notion page of a user -> her Neon id, for this run

    def crear_para_usuaria(self, usuaria: dict, oferta: dict, idioma: str) -> tuple[str | None, bool]:
        """Always a new page, as before: Phase A does not look for it in Notion (D18)."""
        pagina = self._crear(oferta, idioma, usuaria.get("notion_id", ""))
        return (pagina.get("id") if isinstance(pagina, dict) else None) or None, True


    def exige_id(self) -> bool:
        return False  # n8n sends `oferta_id` from F1-7 on; until then nothing changes

    def leer_por_id(self, id_opaco: str) -> tuple[str, dict] | None:
        try:
            ficha = notion.leer_oferta_por_id(id_opaco)
            if ficha is None:
                return None
            if len(ficha["duenas"]) > 1:
                raise CVError(409, "oferta ambigua", {"motivo": "ambigua"})
            email = notion.email_de_usuaria(ficha["duenas"][0]) if ficha["duenas"] else None
        except notion.ErrorDeNotion:
            raise CVError(502, "servicio no disponible") from None
        if not email:
            raise CVError(422, "la oferta no tiene dueña")  # never a default mailbox (D19)
        return email, {**ficha, "contacto": ficha["nombre_contacto"],
                       "descripcion": ficha.get("descripcion") or ficha.get("notas", "")}  # as n8n did (D29)

    def guardar_documentos(self, id_opaco: str, link_cv: str, cv_usado: str) -> bool:
        return notion.anotar_cv_en_pagina(id_opaco, link_cv, cv_usado)

    def por_puntuar(self, usuaria: dict, limite: int = 100) -> list[dict]:
        return [{**o, "id": o["page_id"]} for o in notion.ofertas_por_puntuar(usuaria["notion_id"], limite)]

    def vectores(self, textos_perfil: list[str], ofertas: list[dict]) -> tuple[list, list]:
        """One call per user: profile, optional anti-profile, then every offer."""
        vs = embeddings.embeddings(textos_perfil + [encaje_semantico.texto_de_oferta(o) for o in ofertas])
        return vs[:len(textos_perfil)], vs[len(textos_perfil):]

    def es_duplicada(self, usuaria: dict, oferta: dict, vector: list[float]) -> bool | None:
        """Compare with her stored vectors, then store this one (`embeddings_oferta`).
        None without a Neon account or when the database fails."""
        clave = usuaria.get("notion_id")
        if clave not in self._neon:
            self._neon[clave] = _usuario_neon(usuaria.get("emails") or [usuaria.get("email", "")])
        usuario_id = self._neon[clave]
        if usuario_id is None:
            return None
        huella = vectores.huella(encaje_semantico.texto_de_oferta(oferta))
        try:
            with base_de_datos.transaccion() as conexion:
                parecida = vectores.mas_parecida(conexion, usuario_id, vector, oferta["page_id"])
                vectores.guardar(conexion, oferta["page_id"], usuario_id, embeddings.MODELO, huella, vector)
        except (SQLAlchemyError, base_de_datos.ErrorDeBaseDeDatos) as e:
            logger.warning("puntuar: storing a vector failed (%s)", type(e).__name__)
            return None
        return parecida is not None and encaje_semantico.es_duplicada(parecida[1])

    def escribir_encaje(self, usuaria: dict, id_opaco: str, encaje: int, avisos: list[str]) -> None:
        notion.escribir_encaje(id_opaco, encaje, avisos)

    def leer_de_usuaria(self, usuaria: dict, ids: list[str]) -> dict:
        notion_id = usuaria.get("notion_id")
        return notion.leer_ofertas_de_usuaria(ids, notion_id) if notion_id else {}

    def pendientes(self, email: str | None) -> list[dict]:
        return notion_resumen.listar_ofertas_pendientes()

    def detalle_maquina(self, id_opaco: str) -> dict:
        return notion_acciones.detalle(id_opaco)

    def aplicar_accion(self, id_opaco: str, accion: str, intento: str | None = None) -> dict:
        return notion_acciones.aplicar_accion(id_opaco, accion, intento)

    def poner_documentos(self, id_opaco: str, carta: str | None, link_cv: str | None,
                         cv_usado: str | None) -> None:
        notion_acciones.poner_documentos(id_opaco, carta, link_cv, cv_usado)

    def por_estado(self, estado: str, limite: int) -> list[dict]:  # temporary: F1-11b (D20)
        return notion_acciones.por_estado(estado, limite)

    def buscar_sin_id(self, empresa: str, puesto: str) -> dict | None:
        return self._buscar(empresa, puesto)

    def guardar_cv_sin_id(self, empresa: str, puesto: str, link_cv: str, cv_usado: str) -> bool:
        return self._anotar(empresa, puesto, link_cv, cv_usado)


def _usuario_neon(emails):
    """Neon user id of a Notion user, or None (no database, no row, or database down)."""
    if not base_de_datos.configurada():
        return None
    try:
        with base_de_datos.transaccion() as conexion:
            return usuarias.id_por_emails(emails, conexion)
    except (SQLAlchemyError, base_de_datos.ErrorDeBaseDeDatos) as e:
        logger.warning("puntuar: Neon user lookup failed (%s)", type(e).__name__)
        return None


def _resumen(pagina: dict) -> dict:
    props = pagina.get("properties", {})
    return {
        "id":     pagina["id"],
        "nombre": props.get("Name", {}).get("title", [{}])[0].get("plain_text", ""),
        "email":  props.get("Email", {}).get("email", ""),
        "activo": props.get("Activo", {}).get("checkbox", False),
    }
