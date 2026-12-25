"""Notion adapter of the ports in `fuente_datos`: a thin wrapper of `notion.py`."""
import notion


class UsuariasNotion:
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

    def __init__(self, crear=None):
        self._crear = crear or notion.crear_oferta_en_notion

    def crear_para_usuaria(self, usuaria: dict, oferta: dict, idioma: str) -> tuple[str | None, bool]:
        """Always a new page, as before: Phase A does not look for it in Notion (D18)."""
        pagina = self._crear(oferta, idioma, usuaria.get("notion_id", ""))
        return (pagina.get("id") if isinstance(pagina, dict) else None) or None, True


def _resumen(pagina: dict) -> dict:
    props = pagina.get("properties", {})
    return {
        "id":     pagina["id"],
        "nombre": props.get("Name", {}).get("title", [{}])[0].get("plain_text", ""),
        "email":  props.get("Email", {}).get("email", ""),
        "activo": props.get("Activo", {}).get("checkbox", False),
    }
