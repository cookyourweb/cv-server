"""A Postgres row as Notion properties: the way back of the copy (F1-9, R27). Pure.

Each value takes the type the offers database really has. Used by `scripts/exportar_a_notion.py`.
"""
import json

# Inside `correcciones` (written by the panel API, D34): the send date she typed; null = automatic.
_FECHA_ENVIO_SUYA = "_fecha_envio"
_TROZO = 1900  # Notion caps one rich_text piece at 2000 characters
# column -> Notion property. A catalogue column is only sent when it holds a value (or she hid it):
# an empty one may be a value the copy could not take, and must not wipe the Notion one.
_CATALOGO = {"empresa": "Empresa", "puesto": "Puesto", "descripcion": "Descripción", "url": "Link oferta",
             "ubicacion": "Ubicación", "modalidad": "Modalidad", "salario_publicado": "Salario",
             "tipo_contrato": "Tipo Contrato", "idioma": "Idioma", "fecha_publicacion": "Fecha Publicacion",
             "contacto_nombre": "Nombre Contacto", "contacto_email": "Email empresa",
             "contacto_telefono": "Teléfono Contacto"}
# Her own columns: empty means she (or an undo) cleared it, so Notion is cleared too.
_SUYAS = {"estado": "Estado", "notas": "Notas", "encaje": "Encaje", "avisos": "Avisos",
          "verificada": "Verificada", "fase": "Fase", "seguimiento": "Seguimiento",
          "fecha_entrevista": "Fecha entrevista", "formato_tecnico": "Formato técnico",
          "palabras_clave": "Palabras clave", "link_prep": "Link Prep", "via_envio": "Via envio",
          "modo_contratacion": "Modo contratación", "fecha_envio": "Fecha envio",
          "email_enviado": "Email Enviado", "enviado_empresa": "Fecha Envio Empresa", "cv": "Link CV Drive",
          "cv_usado": "CV usado", "carta": "Carta Enviada", "aviso_autonoma": "Aviso autónoma en carta"}


def _opcion(nombre: str) -> str:
    """Notion rejects the whole write when an option name has a comma, and she types these."""
    return nombre.replace(",", ";")


def _propiedad(tipo: str, valor) -> dict:
    """A value in the shape of a property of that type; an empty value clears it."""
    if tipo in ("title", "rich_text"):
        texto = str(valor or "")
        return {tipo: [{"text": {"content": texto[i:i + _TROZO]}} for i in range(0, len(texto), _TROZO)]}
    if tipo == "multi_select":
        return {tipo: [{"name": v} for v in dict.fromkeys(map(_opcion, valor or []))]}
    if tipo == "checkbox":
        return {tipo: bool(valor)}
    if tipo == "number":
        return {tipo: valor}
    if not valor:
        return {tipo: None}
    if tipo == "select":
        return {tipo: {"name": _opcion(valor)}}
    if tipo == "date":
        return {tipo: {"start": str(valor)[:10]}}
    return {tipo: str(valor)}


def _datos(fila) -> tuple[dict, set]:
    """(effective values of a row, catalogue columns she hid). Her corrections win (D6); keys that
    are not catalogue columns, like `_historial_estado`, never get out."""
    datos = dict(fila)
    correcciones, avisos = datos.pop("correcciones", None) or {}, datos.get("avisos") or []
    if isinstance(correcciones, str):
        correcciones = json.loads(correcciones)
    datos["avisos"] = json.loads(avisos) if isinstance(avisos, str) else avisos
    suyas = {k: v for k, v in correcciones.items() if k in _CATALOGO}
    datos.update(suyas)
    fecha = correcciones.get(_FECHA_ENVIO_SUYA)
    if fecha:
        # Whoever reads Notion shows "Fecha Envio Empresa" over "Fecha envio", so her date goes in
        # both; the first only if it reached the company, which is what that property records.
        datos["fecha_envio"] = fecha
        if datos.get("enviado_empresa"):
            datos["enviado_empresa"] = fecha
    return datos, {k for k, v in suyas.items() if v == ""}


def propiedades(fila, tipos: dict, *, nueva: bool) -> tuple[dict, set]:
    """(Notion properties of a row, mapped properties the database does not have)."""
    datos, ocultas = _datos(fila)
    salida, ausentes = {}, set()
    for columna, nombre in {**_CATALOGO, **_SUYAS}.items():
        valor = datos.get(columna)
        vacio = valor in (None, "", [])
        if vacio and (nueva or (columna in _CATALOGO and columna not in ocultas)):
            continue
        if nombre not in tipos:
            ausentes.add(nombre)
            continue
        salida[nombre] = _propiedad(tipos[nombre], valor)
    return salida, ausentes
