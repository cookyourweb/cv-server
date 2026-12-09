"""Logica OAuth pura: sin red, sin base de datos, sin framework (R37)."""
import hashlib
import secrets
from urllib.parse import urlsplit
from dataclasses import dataclass

PREFIJO_ACCESO = "cvmcp_at_"
PREFIJO_REFRESCO = "cvmcp_rt_"


@dataclass(frozen=True)
class TokenEmitido:
    token: str
    hash: str


def hash_token(token: str) -> str:
    """SHA-256 en hex. Es lo unico que se guarda: la base de datos nunca ve el token."""
    if not token:
        raise ValueError("token vacio")
    return hashlib.sha256(token.encode()).hexdigest()


def emitir_token(tipo: str) -> TokenEmitido:
    """Token opaco de 256 bits (`secrets`, no `random`) con prefijo para detectar fugas."""
    prefijos = {"acceso": PREFIJO_ACCESO, "refresco": PREFIJO_REFRESCO}
    if tipo not in prefijos:
        raise ValueError("tipo de token desconocido")
    token = prefijos[tipo] + secrets.token_urlsafe(32)
    return TokenEmitido(token, hash_token(token))


class ErrorOAuth(Exception):
    """Error con codigo OAuth estandar (RFC 6749 / 8707), p. ej. `invalid_target`."""

    def __init__(self, codigo: str, descripcion: str = ""):
        super().__init__(f"{codigo}: {descripcion}")
        self.codigo = codigo
        self.descripcion = descripcion


_PUERTOS_POR_DEFECTO = {"http": 80, "https": 443}


def canonicalizar_recurso(valor: object) -> str | None:
    """Forma unica de una URL de recurso, o None si no es aceptable.

    Normaliza: esquema y host en minusculas, host unicode a punycode, puerto por
    defecto fuera, una barra final fuera. Rechaza (None): fragmento, query,
    userinfo, `%`, `\\`, espacios o controles, segmentos `.`/`..`/vacios, punto
    final del host y rutas no ASCII. Lo dudoso se rechaza: dos textos distintos
    nunca deben acabar pareciendo el mismo recurso.
    """
    if not isinstance(valor, str) or not valor:
        return None
    if any(c in valor for c in "\\%#?@") or any(ord(c) <= 32 or ord(c) == 127 for c in valor):
        return None
    try:
        partes = urlsplit(valor)
        puerto = partes.port
        host = partes.hostname
    except ValueError:
        return None
    esquema = partes.scheme.lower()
    if esquema not in _PUERTOS_POR_DEFECTO or not host or host.endswith("."):
        return None
    if puerto == 0:
        return None
    if ":" in host:
        host = f"[{host}]"
    else:
        try:
            host = host.encode("idna").decode("ascii").lower()
        except UnicodeError:
            return None
    ruta = partes.path or "/"
    if not ruta.isascii() or not ruta.startswith("/"):
        return None
    if len(ruta) > 1:
        segmentos = ruta[1:].removesuffix("/").split("/")
        if any(sg in ("", ".", "..") for sg in segmentos):
            return None
        ruta = "/" + "/".join(segmentos)
    sufijo = "" if puerto in (None, _PUERTOS_POR_DEFECTO[esquema]) else f":{puerto}"
    return f"{esquema}://{host}{sufijo}{ruta}"


def resolver_recurso(solicitado: str | None, propio: str) -> str:
    """`resource` del cliente -> nuestro recurso, o `invalid_target`.

    Si el cliente no lo manda se liga igual a nuestro unico recurso (D5).
    """
    canonico_propio = canonicalizar_recurso(propio)
    if canonico_propio is None:
        raise ValueError("recurso propio mal configurado")
    if solicitado is None:
        return canonico_propio
    if canonicalizar_recurso(solicitado) != canonico_propio:
        raise ErrorOAuth("invalid_target", "resource no corresponde a este servidor")
    return canonico_propio


def audiencia_valida(aud: object, propio: str) -> bool:
    """El token solo vale si su audiencia es exactamente nuestro recurso."""
    canonico = canonicalizar_recurso(propio)
    return canonico is not None and canonicalizar_recurso(aud) == canonico
