"""Seguridad del prompt: el texto de una oferta es de un TERCERO, nunca de confianza.

Modulo puro (solo `re` y `unicodedata`, sin Flask ni red). Es la unica fuente de verdad para
normalizar el texto, neutralizar etiquetas falsas y fijar los topes de longitud. Ver
openspec/changes/prompt-injection-ofertas/design.md.
"""
import re
import unicodedata
from dataclasses import dataclass


def normalizar(texto: str, *, una_linea: bool = False) -> str:
    """NFKC y sin caracteres invisibles (Cf) ni de control (Cc), salvo `\\n` y `\\t`.

    `una_linea=True` (empresa, puesto, contacto): saltos y tabuladores pasan a espacio y los
    espacios se colapsan, para que un valor no abra una linea nueva con un rol falso."""
    texto = (texto or "").replace("\r\n", "\n").replace("\r", "\n")
    texto = unicodedata.normalize("NFKC", texto)
    texto = "".join(c for c in texto
                    if c in "\n\t" or unicodedata.category(c) not in ("Cf", "Cc"))
    return " ".join(texto.split()) if una_linea else texto


def neutralizar_etiqueta(texto: str, nombre: str) -> str:
    """El `<` de una etiqueta tipo `nombre` (apertura o cierre, cualquier caja, con espacios
    dentro) pasa a `(`. Ocupa lo mismo y el texto sigue ahi: el bloque no se puede cerrar
    desde dentro, y nunca se borra nada."""
    patron = re.compile(r"<(\s*/?\s*" + re.escape(nombre) + r")", re.IGNORECASE)
    return patron.sub(r"(\1", texto)


# Topes de longitud (D7): una sola fuente para FastAPI, Flask y MCP.
MAX_DESCRIPCION = 20_000
MAX_EMPRESA = 200
MAX_PUESTO = 200
MAX_CONTACTO = 200

_TOPES = (("empresa", MAX_EMPRESA), ("puesto", MAX_PUESTO), ("descripcion", MAX_DESCRIPCION),
          ("contacto", MAX_CONTACTO), ("nombre_contacto", MAX_CONTACTO))

_BLOQUE_DE_LA_OFERTA = "oferta_datos"


@dataclass(frozen=True)
class OfertaEncuadrada:
    """Valores de la oferta SOLO para el prompt. Notion, Drive y los nombres de archivo siguen
    usando los originales."""
    empresa: str
    puesto: str
    descripcion: str
    contacto: str


def _preparar(texto, tope: int, *, una_linea: bool = False) -> str:
    seguro = normalizar(texto if isinstance(texto, str) else "", una_linea=una_linea)
    return neutralizar_etiqueta(seguro, _BLOQUE_DE_LA_OFERTA)[:tope]


def encuadrar_oferta(empresa: str, puesto: str, descripcion: str, contacto: str = "") -> OfertaEncuadrada:
    """Normaliza, neutraliza la etiqueta del bloque y recorta al tope (DESPUES de normalizar:
    NFKC puede alargar el texto). Es el unico punto que prepara los valores seguros."""
    return OfertaEncuadrada(
        empresa=_preparar(empresa, MAX_EMPRESA, una_linea=True),
        puesto=_preparar(puesto, MAX_PUESTO, una_linea=True),
        descripcion=_preparar(descripcion, MAX_DESCRIPCION),
        contacto=_preparar(contacto, MAX_CONTACTO, una_linea=True),
    )


def campo_de_oferta(texto) -> str:
    """Any other short field of an offer (tag, location, salary): one line, same treatment."""
    return _preparar(texto, MAX_CONTACTO, una_linea=True)


def exceso_de_longitud(datos: dict) -> str | None:
    """Mensaje de error 400 si algun campo de texto supera su tope; `None` si todo cabe."""
    for campo, tope in _TOPES:
        valor = datos.get(campo)
        if isinstance(valor, str) and len(valor) > tope:
            return f"{campo} supera el máximo de {tope} caracteres"
    return None
