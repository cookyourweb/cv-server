"""Descarga del documento CIMD con defensas SSRF (R13, D8).

SSRF = obligar a NUESTRO servidor a pedir direcciones internas (la metadata de la nube, Redis, la base de datos...).
Como el `client_id` lo escribe un extrano, la URL no es de fiar. Defensas, en orden:
  1. solo https y puerto 443;  2. el DNS se resuelve UNA vez y TODAS las IP deben ser publicas;
  3. la conexion va a esa IP ya comprobada (no se vuelve a resolver: cierra el DNS rebinding) y el certificado
     se verifica contra el nombre; 4. sin redirecciones; 5. cuerpo cortado a 64 KB leyendo en streaming;
  6. tiempos: 3 s para conectar, 5 s en total.
Despues se reutiliza `validar_documento_cimd` (client_id == URL, cliente publico, redirect_uris).
Riesgo residual aceptado (D8): el DNS contesta una vez y nos fiamos de esa respuesta; no se valida contra una
lista de hosts (no implementado, no existe `MCP_CIMD_HOSTS_PERMITIDOS`).
"""
import http.client
import ipaddress
import socket
import ssl
import time
from collections.abc import Callable
from urllib.parse import urlsplit

from mcp_remoto.oauth_puro import CIMD_TAMANO_MAXIMO, DocumentoCIMD, ErrorCIMD, validar_documento_cimd

TIMEOUT_CONEXION = 3
TIMEOUT_TOTAL = 5
TTL_CACHE_SEGUNDOS = 300
_TROZO = 8192


def _resolver_dns(host: str) -> list[str]:
    return sorted({i[4][0] for i in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)})


class _ConexionFija(http.client.HTTPSConnection):
    """HTTPS que abre el socket contra una IP ya comprobada, pero valida el certificado y envia el Host del nombre."""

    def __init__(self, host: str, ip: str, timeout: float):
        super().__init__(host, 443, timeout=timeout)
        self._ip, self._contexto = ip, ssl.create_default_context()

    def connect(self) -> None:
        sock = socket.create_connection((self._ip, 443), self.timeout)
        self.sock = self._contexto.wrap_socket(sock, server_hostname=self.host)


def _conectar_https(host: str, ip: str, timeout: float) -> _ConexionFija:
    return _ConexionFija(host, ip, timeout)


def _es_publica(ip: str) -> bool:
    try:
        direccion = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    if isinstance(direccion, ipaddress.IPv6Address) and direccion.ipv4_mapped is not None:
        direccion = direccion.ipv4_mapped  # ::ffff:10.0.0.1 es la 10.0.0.1 con otro disfraz
    return direccion.is_global and not direccion.is_multicast


def _ip_literal(host: str) -> str | None:
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return None


class DescargadorCIMD:
    def __init__(self, resolver: Callable[[str], list[str]] = _resolver_dns,
                 conectar: Callable = _conectar_https, reloj: Callable[[], float] = time.monotonic,
                 ttl_segundos: float = TTL_CACHE_SEGUNDOS):
        self._resolver, self._conectar, self._reloj, self._ttl = resolver, conectar, reloj, ttl_segundos
        self._cache: dict[str, tuple[float, DocumentoCIMD]] = {}

    def descargar(self, url: str) -> DocumentoCIMD:
        ahora = self._reloj()
        en_cache = self._cache.get(url)
        if en_cache and en_cache[0] > ahora:
            return en_cache[1]
        documento = validar_documento_cimd(url, self._leer(url, ahora))
        self._cache[url] = (ahora + self._ttl, documento)
        return documento

    def _leer(self, url: str, inicio: float) -> bytes:
        partes = urlsplit(url)
        try:
            puerto = partes.port
        except ValueError as e:
            raise ErrorCIMD("puerto no valido") from e
        if partes.scheme != "https" or not partes.hostname:
            raise ErrorCIMD("el documento CIMD solo se descarga por https")
        if puerto not in (None, 443):
            raise ErrorCIMD("el documento CIMD solo se descarga por el puerto 443")
        host = partes.hostname
        try:
            ips = [_ip_literal(host)] if _ip_literal(host) else self._resolver(host)
        except OSError as e:
            raise ErrorCIMD("no se pudo resolver el host") from e
        if not ips or not all(_es_publica(ip) for ip in ips):
            raise ErrorCIMD("el host no resuelve solo a direcciones publicas")
        try:
            return self._pedir(host, ips[0], partes.path or "/", inicio)
        except (OSError, http.client.HTTPException) as e:  # incluye TimeoutError y fallos TLS
            raise ErrorCIMD("no se pudo descargar el documento") from e

    def _pedir(self, host: str, ip: str, ruta: str, inicio: float) -> bytes:
        conexion = self._conectar(host, ip, TIMEOUT_CONEXION)
        try:
            conexion.request("GET", ruta, headers={"Accept": "application/json", "User-Agent": "cv-server-mcp"})
            respuesta = conexion.getresponse()
            if respuesta.status != 200:  # las redirecciones (3xx) NO se siguen
                raise ErrorCIMD(f"respuesta {respuesta.status}, se esperaba 200")
            cuerpo = b""
            while len(cuerpo) <= CIMD_TAMANO_MAXIMO:  # no se confia en Content-Length: se lee y se corta
                if self._reloj() - inicio > TIMEOUT_TOTAL:
                    raise ErrorCIMD("la descarga tardo demasiado")
                trozo = respuesta.read(min(_TROZO, CIMD_TAMANO_MAXIMO + 1 - len(cuerpo)))
                if not trozo:
                    return cuerpo
                cuerpo += trozo
            raise ErrorCIMD("documento demasiado grande")
        finally:
            conexion.close()
