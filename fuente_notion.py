"""Notion adapter of the ports in `fuente_datos`: a thin wrapper of `notion.py`."""
import notion
from errores import CVError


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

    def crear(self, datos: dict) -> dict:
        return self._crear(datos)


class OfertasNotion:
    campo_id = "notion_page_id"
    etiqueta = "notion"

    def __init__(self, crear_oferta=None, buscar_oferta=None, anotar_cv=None):
        self._crear = crear_oferta or notion.crear_oferta_en_notion
        self._buscar = buscar_oferta or notion.buscar_oferta_en_notion
        self._anotar = anotar_cv or notion.guardar_link_cv_en_notion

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
        return email, {**ficha, "contacto": ficha["nombre_contacto"]}

    def guardar_documentos(self, id_opaco: str, link_cv: str, cv_usado: str) -> bool:
        return notion.anotar_cv_en_pagina(id_opaco, link_cv, cv_usado)

    def buscar_sin_id(self, empresa: str, puesto: str) -> dict | None:
        return self._buscar(empresa, puesto)

    def guardar_cv_sin_id(self, empresa: str, puesto: str, link_cv: str, cv_usado: str) -> bool:
        return self._anotar(empresa, puesto, link_cv, cv_usado)


def _resumen(pagina: dict) -> dict:
    props = pagina.get("properties", {})
    return {
        "id":     pagina["id"],
        "nombre": props.get("Name", {}).get("title", [{}])[0].get("plain_text", ""),
        "email":  props.get("Email", {}).get("email", ""),
        "activo": props.get("Activo", {}).get("checkbox", False),
    }
