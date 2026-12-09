"""Logica OAuth pura: sin red, sin base de datos, sin framework (R37)."""
import hashlib
import json
import re
from datetime import datetime, timedelta
from enum import Enum
import secrets
from collections.abc import Iterable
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


_LOOPBACK = re.compile(
    r"http://(localhost|127\.0\.0\.1|\[::1\])(?::([0-9]{1,5}))?(/\S*)", re.IGNORECASE
)


def _loopback(uri: str) -> tuple[str, str] | None:
    """(host, ruta) si `uri` es una URL http de loopback sin nada raro; si no, None."""
    m = _LOOPBACK.fullmatch(uri)
    if m is None or (m.group(2) is not None and not 1 <= int(m.group(2)) <= 65535):
        return None
    return m.group(1).lower(), m.group(3)


def redirect_uri_valida(solicitada: object, registradas: Iterable[str]) -> bool:
    """Coincidencia EXACTA con una registrada (sin prefijos ni comodines).

    Unica excepcion (RFC 8252 7.3): si la registrada es http de loopback
    (localhost, 127.0.0.1, [::1]), la solicitada puede traer otro puerto, pero
    mismo host literal, mismo esquema y misma ruta, sin query ni fragmento.
    """
    if not isinstance(solicitada, str) or not solicitada:
        return False
    pedida = _loopback(solicitada)
    for registrada in registradas:
        if solicitada == registrada:
            return True
        propia = _loopback(registrada)
        if pedida is not None and propia is not None and pedida == propia:
            return True
    return False


TTL_CODIGO_SEGUNDOS = 300
TTL_CODIGO_MAXIMO_SEGUNDOS = 600


class DecisionCodigo(Enum):
    CANJEAR = "canjear"
    CADUCADO = "caducado"
    REUTILIZADO = "reutilizado"
    INVALIDO = "invalido"


class DecisionRefresh(Enum):
    ROTAR = "rotar"
    CADUCADO = "caducado"
    REVOCAR_FAMILIA = "revocar_familia"
    RECHAZAR = "rechazar"


def _con_zona(*fechas: datetime | None) -> None:
    if any(f is not None and f.tzinfo is None for f in fechas):
        raise ValueError("las fechas deben llevar zona horaria")


def caducidad_codigo(ahora: datetime, ttl_segundos: int = TTL_CODIGO_SEGUNDOS) -> datetime:
    """Cuando caduca un codigo emitido ahora. Nunca mas de 10 minutos (R8)."""
    _con_zona(ahora)
    if ttl_segundos <= 0:
        raise ValueError("ttl no positivo")
    return ahora + timedelta(seconds=min(ttl_segundos, TTL_CODIGO_MAXIMO_SEGUNDOS))


def decidir_canje_codigo(estado: str, caduca_en: datetime, ahora: datetime) -> DecisionCodigo:
    """Que hacer con un codigo que llega a /token (el reloj lo pone quien llama).

    Un codigo ya canjeado que vuelve a presentarse es REUTILIZADO: quien lo use
    debe revocar los tokens de esa familia (R8), aunque ya haya caducado.
    """
    _con_zona(caduca_en, ahora)
    if estado == "canjeado":
        return DecisionCodigo.REUTILIZADO
    if estado != "emitido":
        return DecisionCodigo.INVALIDO
    if caduca_en <= ahora:
        return DecisionCodigo.CADUCADO
    return DecisionCodigo.CANJEAR


def decidir_refresh(
    caduca_en: datetime, usado_en: datetime | None, revocado_en: datetime | None, ahora: datetime
) -> DecisionRefresh:
    """Rotacion del refresh (R9). Orden: revocado > ya usado > caducado > rotar.

    Un refresh ya usado que reaparece indica robo (el ladron o la dueña usan una
    copia vieja): se revoca la familia entera.
    """
    _con_zona(caduca_en, usado_en, revocado_en, ahora)
    if revocado_en is not None:
        return DecisionRefresh.RECHAZAR
    if usado_en is not None:
        return DecisionRefresh.REVOCAR_FAMILIA
    if caduca_en <= ahora:
        return DecisionRefresh.CADUCADO
    return DecisionRefresh.ROTAR


CIMD_TAMANO_MAXIMO = 64 * 1024
CIMD_MAX_REDIRECTS = 10


class ErrorCIMD(Exception):
    """El documento de metadatos del cliente no es aceptable."""


@dataclass(frozen=True)
class DocumentoCIMD:
    client_id: str
    nombre: str
    redirect_uris: tuple[str, ...]


_REDIRECT_HTTPS = re.compile(
    r"https://(?:[A-Za-z0-9-]+\.)*[A-Za-z0-9-]+(?::[0-9]{1,5})?(?:/[^\s\\#@]*)?"
)


def _redirect_registrable(uri: object) -> bool:
    """https con host normal, o loopback http. Sin fragmento, userinfo ni comodines."""
    return isinstance(uri, str) and (
        _REDIRECT_HTTPS.fullmatch(uri) is not None or _loopback(uri) is not None
    )


def _url_de_cliente_valida(url: str) -> bool:
    """https, sin puerto, con ruta propia, ya en forma canonica (D8)."""
    partes = urlsplit(url) if isinstance(url, str) else None
    return (
        partes is not None
        and partes.scheme == "https"
        and partes.path not in ("", "/")
        and canonicalizar_recurso(url) == url
        and partes.port is None
    )


def validar_documento_cimd(url_cliente: str, cuerpo: bytes) -> DocumentoCIMD:
    """Valida un Client ID Metadata Document YA descargado (la descarga es otro modulo).

    Comprueba: tamano, JSON objeto, `client_id` igual a la URL de la que vino,
    redirect URIs registrables y cliente publico (sin secreto).
    """
    if len(cuerpo) > CIMD_TAMANO_MAXIMO:
        raise ErrorCIMD("documento demasiado grande")
    if not _url_de_cliente_valida(url_cliente):
        raise ErrorCIMD("la URL del cliente no es aceptable")
    try:
        datos = json.loads(cuerpo.decode("utf-8"))
    except (ValueError, RecursionError) as e:
        raise ErrorCIMD("no es JSON valido") from e
    if not isinstance(datos, dict):
        raise ErrorCIMD("el documento debe ser un objeto JSON")
    if datos.get("client_id") != url_cliente:
        raise ErrorCIMD("client_id distinto de la URL del documento")
    uris = datos.get("redirect_uris")
    if (
        not isinstance(uris, list)
        or not 1 <= len(uris) <= CIMD_MAX_REDIRECTS
        or not all(_redirect_registrable(u) for u in uris)
    ):
        raise ErrorCIMD("redirect_uris ausente o no valido")
    if any(k.startswith("client_secret") for k in datos):
        raise ErrorCIMD("un cliente CIMD no puede traer secreto")
    if datos.get("token_endpoint_auth_method", "none") != "none":
        raise ErrorCIMD("solo clientes publicos")
    nombre = datos.get("client_name")
    nombre = "".join(c for c in nombre if c.isprintable()).strip()[:100] if isinstance(nombre, str) else ""
    return DocumentoCIMD(url_cliente, nombre or urlsplit(url_cliente).hostname, tuple(uris))
