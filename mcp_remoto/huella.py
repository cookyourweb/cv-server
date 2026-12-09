"""Huella de una oferta (R23, R37): lógica pura, sin red ni base de datos.

HMAC-SHA256 con una clave del servidor (`MCP_HUELLA_SECRETO`, leída al llamar, nunca
registrada). Con un SHA-256 sin clave, quien consiguiera la tabla podría confirmar a
qué oferta se apuntó alguien calculando la huella de sus propias hipótesis.
"""
import hashlib
import hmac
import os
import unicodedata

_VARIABLE = "MCP_HUELLA_SECRETO"
_SEPARADOR = "\x1f"


class ErrorHuella(RuntimeError):
    """Falta la clave del servidor. Solo nombra la variable, nunca su valor."""


def normalizar(texto) -> str:
    """NFC, mayúsculas fuera (casefold) y espacios recortados y colapsados.

    `split()` también parte por los caracteres de control \\x1c-\\x1f, así que el
    separador de campos no se puede colar dentro de un campo.
    """
    compuesto = unicodedata.normalize("NFC", texto or "")
    return " ".join(compuesto.casefold().split())


def _clave(entorno) -> bytes:
    valor = ((os.environ if entorno is None else entorno).get(_VARIABLE) or "").strip()
    if not valor:
        raise ErrorHuella(f"Falta {_VARIABLE}")
    return valor.encode()


def huella(usuario_id, empresa: str, puesto: str, descripcion: str, idioma: str, entorno=None) -> str:
    campos = (normalizar(str(usuario_id)), normalizar(empresa), normalizar(puesto),
              normalizar(descripcion), normalizar(idioma))
    return hmac.new(_clave(entorno), _SEPARADOR.join(campos).encode(), hashlib.sha256).hexdigest()


def iguales(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())
