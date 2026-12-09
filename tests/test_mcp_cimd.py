"""4.1: descarga del documento CIMD con defensas SSRF (R13). Sin red: resolver y conexion inyectados."""
import json

import pytest

from mcp_remoto import cimd
from mcp_remoto.oauth_puro import CIMD_TAMANO_MAXIMO, DocumentoCIMD, ErrorCIMD

URL = "https://app.example.com/oauth/client.json"
IP_PUBLICA = "93.184.216.34"
DOC = json.dumps({"client_id": URL, "client_name": "App", "redirect_uris": ["https://app.example.com/cb"],
                  "token_endpoint_auth_method": "none"}).encode()


class RespuestaFalsa:
    def __init__(self, cuerpo=DOC, status=200, cabeceras=None, reloj=None, lentitud=0.0):
        self.status, self.cabeceras, self._cuerpo = status, cabeceras or {}, cuerpo
        self.leidos, self._reloj, self._lentitud = 0, reloj, lentitud

    def getheader(self, nombre, defecto=None):
        return self.cabeceras.get(nombre, defecto)

    def read(self, n=-1):
        if self._reloj is not None:
            self._reloj.t += self._lentitud
        trozo = self._cuerpo[self.leidos:] if n is None or n < 0 else self._cuerpo[self.leidos:self.leidos + n]
        self.leidos += len(trozo)
        return trozo


class ConexionFalsa:
    def __init__(self, respuesta):
        self.respuesta, self.pedidos, self.cerrada = respuesta, [], False

    def request(self, metodo, ruta, headers=None):
        self.pedidos.append((metodo, ruta, headers or {}))

    def getresponse(self):
        return self.respuesta

    def close(self):
        self.cerrada = True


class Reloj:
    t = 1000.0

    def __call__(self):
        return self.t


class Entorno:
    """Resolver + conexion falsos que apuntan cuantas veces se uso cada uno."""

    def __init__(self, ips=(IP_PUBLICA,), respuesta=None, error_conexion=None):
        self.ips, self.respuesta, self.error_conexion = list(ips), respuesta or RespuestaFalsa(), error_conexion
        self.resoluciones, self.conexiones, self.conexion = [], [], None

    def resolver(self, host):
        self.resoluciones.append(host)
        return list(self.ips)

    def conectar(self, host, ip, timeout):
        self.conexiones.append((host, ip, timeout))
        if self.error_conexion:
            raise self.error_conexion
        self.respuesta.leidos = 0  # cada conexion lee el cuerpo desde el principio
        self.conexion = ConexionFalsa(self.respuesta)
        return self.conexion


def descargador(entorno, reloj=None, **kw):
    return cimd.DescargadorCIMD(resolver=entorno.resolver, conectar=entorno.conectar, reloj=reloj or Reloj(), **kw)


def rechaza(entorno, url=URL, reloj=None):
    with pytest.raises(ErrorCIMD):
        descargador(entorno, reloj).descargar(url)
    return entorno


# ---------------------------------------------------------------- camino feliz

def test_descarga_y_valida_el_documento():
    e = Entorno()
    doc = descargador(e).descargar(URL)
    assert doc == DocumentoCIMD(URL, "App", ("https://app.example.com/cb",))


def test_pide_la_ruta_con_el_host_correcto():
    e = Entorno()
    descargador(e).descargar(URL)
    metodo, ruta, cabeceras = e.conexion.pedidos[0]
    assert (metodo, ruta) == ("GET", "/oauth/client.json")
    assert cabeceras.get("Accept") == "application/json"
    assert e.conexion.cerrada


# ---------------------------------------------------------------- esquema y puerto

@pytest.mark.parametrize("url", ["http://app.example.com/c.json", "ftp://app.example.com/c.json",
                                 "file:///etc/passwd", "//app.example.com/c.json"])
def test_solo_https(url):
    e = rechaza(Entorno(), url)
    assert e.conexiones == [] and e.resoluciones == []


@pytest.mark.parametrize("puerto", [80, 8443, 6379, 22])
def test_puerto_distinto_de_443_se_rechaza_sin_conectar(puerto):
    e = rechaza(Entorno(), f"https://app.example.com:{puerto}/c.json")
    assert e.conexiones == [] and e.resoluciones == []


# ---------------------------------------------------------------- IPs no publicas

IPS_MALAS = [
    "127.0.0.1", "127.1.2.3", "10.0.0.5", "172.16.0.1", "172.31.255.255", "192.168.1.1", "169.254.169.254",
    "0.0.0.0", "100.64.0.1", "192.0.0.1", "198.18.0.1", "224.0.0.1", "239.255.255.250", "240.0.0.1",
    "255.255.255.255", "::1", "::", "fe80::1", "fc00::1", "fd12:3456::1", "ff02::1", "2001:db8::1",
    "::ffff:127.0.0.1", "::ffff:10.0.0.1", "::ffff:169.254.169.254", "::ffff:0.0.0.0", "::ffff:192.168.0.1",
]


@pytest.mark.parametrize("ip", IPS_MALAS)
def test_dns_que_resuelve_a_ip_no_publica_se_rechaza(ip):
    e = rechaza(Entorno(ips=[ip]))
    assert e.conexiones == []


@pytest.mark.parametrize("ip", IPS_MALAS)
def test_host_que_es_una_ip_no_publica_se_rechaza_sin_dns(ip):
    literal = f"[{ip}]" if ":" in ip else ip
    e = rechaza(Entorno(), f"https://{literal}/c.json")
    assert e.conexiones == [] and e.resoluciones == []


def test_basta_una_ip_privada_entre_varias():
    e = rechaza(Entorno(ips=[IP_PUBLICA, "10.0.0.5"]))
    assert e.conexiones == []
    e = rechaza(Entorno(ips=["10.0.0.5", IP_PUBLICA]))
    assert e.conexiones == []


def test_sin_resolucion_o_con_error_de_dns_se_rechaza():
    assert rechaza(Entorno(ips=[])).conexiones == []

    def explota(host):
        raise OSError("sin DNS")
    with pytest.raises(ErrorCIMD):
        cimd.DescargadorCIMD(resolver=explota, conectar=Entorno().conectar, reloj=Reloj()).descargar(URL)


def test_una_respuesta_de_dns_que_no_es_ip_se_rechaza():
    assert rechaza(Entorno(ips=["no-es-una-ip"])).conexiones == []


@pytest.mark.parametrize("puerto", ["abc", "99999", "-1"])
def test_puerto_no_numerico_o_fuera_de_rango_se_rechaza(puerto):
    e = rechaza(Entorno(), f"https://app.example.com:{puerto}/c.json")
    assert e.conexiones == []


def test_ip_publica_ipv6_se_acepta():
    e = Entorno(ips=["2606:2800:220:1:248:1893:25c8:1946"])
    assert descargador(e).descargar(URL).client_id == URL


# ---------------------------------------------------------------- DNS rebinding: una sola resolucion, IP fijada

def test_resuelve_una_vez_y_conecta_a_esa_ip():
    e = Entorno(ips=[IP_PUBLICA, "93.184.216.35"])
    descargador(e).descargar(URL)
    assert e.resoluciones == ["app.example.com"]
    assert e.conexiones == [("app.example.com", IP_PUBLICA, e.conexiones[0][2])]


# ---------------------------------------------------------------- redirecciones y estado

@pytest.mark.parametrize("estado", [301, 302, 303, 307, 308])
def test_no_sigue_redirecciones_aunque_traigan_un_documento_valido(estado):
    e = rechaza(Entorno(respuesta=RespuestaFalsa(status=estado, cabeceras={"Location": "http://169.254.169.254/"})))
    assert len(e.conexiones) == 1


@pytest.mark.parametrize("estado", [204, 400, 404, 500])
def test_solo_200(estado):
    rechaza(Entorno(respuesta=RespuestaFalsa(status=estado)))


# ---------------------------------------------------------------- tamano

def test_cuerpo_mayor_de_64kb_se_corta_y_se_rechaza():
    grande = b" " * (CIMD_TAMANO_MAXIMO * 50) + DOC
    resp = RespuestaFalsa(cuerpo=grande, cabeceras={"Content-Length": "10"})
    rechaza(Entorno(respuesta=resp))
    assert resp.leidos <= CIMD_TAMANO_MAXIMO + 1  # lee a lo sumo un byte de mas, no los 3 MB


def test_cuerpo_justo_en_el_limite_se_acepta():
    relleno = CIMD_TAMANO_MAXIMO - len(DOC)
    cuerpo = DOC[:-1] + b" " * relleno + DOC[-1:]
    assert len(cuerpo) == CIMD_TAMANO_MAXIMO
    assert descargador(Entorno(respuesta=RespuestaFalsa(cuerpo=cuerpo))).descargar(URL).client_id == URL


def test_content_length_que_miente_a_la_baja_no_se_confia():
    resp = RespuestaFalsa(cabeceras={"Content-Length": "999999999"})
    assert descargador(Entorno(respuesta=resp)).descargar(URL).client_id == URL


# ---------------------------------------------------------------- documento

def test_client_id_distinto_de_la_url_se_rechaza():
    otro = json.dumps({"client_id": "https://otro.example/x.json", "redirect_uris": ["https://a.example/cb"]}).encode()
    rechaza(Entorno(respuesta=RespuestaFalsa(cuerpo=otro)))


def test_no_json_se_rechaza():
    rechaza(Entorno(respuesta=RespuestaFalsa(cuerpo=b"<html>")))


# ---------------------------------------------------------------- tiempo

def test_error_de_conexion_o_timeout_se_rechaza():
    for error in (TimeoutError("lento"), OSError("rechazada"), ConnectionResetError()):
        rechaza(Entorno(error_conexion=error))


def test_conexion_con_tiempo_de_3_segundos():
    e = Entorno()
    descargador(e).descargar(URL)
    assert e.conexiones[0][2] == 3


def test_cuerpo_goteando_lento_supera_el_limite_total_de_5_segundos():
    reloj = Reloj()
    # cada lectura "tarda" 2 s; el documento necesita varias lecturas porque se lee en trozos de 1 byte
    resp = RespuestaFalsa(reloj=reloj, lentitud=2.0)
    resp.read_original = resp.read
    pequeno = resp.read
    resp.read = lambda n=-1: pequeno(1)
    rechaza(Entorno(respuesta=resp), reloj=reloj)
    assert resp.leidos <= 4  # se rinde en cuanto pasa del limite, no espera al final


def test_cierra_la_conexion_tambien_si_falla():
    e = Entorno(respuesta=RespuestaFalsa(status=500))
    rechaza(e)
    assert e.conexion.cerrada


# ---------------------------------------------------------------- cache

def test_cache_evita_volver_a_descargar_y_caduca():
    e, reloj = Entorno(), Reloj()
    d = descargador(e, reloj, ttl_segundos=300)
    d.descargar(URL)
    reloj.t += 299
    d.descargar(URL)
    assert len(e.conexiones) == 1
    reloj.t += 2
    d.descargar(URL)
    assert len(e.conexiones) == 2


def test_los_fallos_no_se_guardan_en_cache():
    e = Entorno(respuesta=RespuestaFalsa(status=500))
    d = descargador(e)
    for _ in range(2):
        with pytest.raises(ErrorCIMD):
            d.descargar(URL)
    assert len(e.conexiones) == 2


def test_la_cache_no_salta_las_defensas_de_otra_url():
    e = Entorno()
    d = descargador(e)
    d.descargar(URL)
    with pytest.raises(ErrorCIMD):
        d.descargar("http://app.example.com/oauth/client.json")


# ---------------------------------------------------------------- adaptador real (sin red)

def test_la_conexion_real_se_abre_contra_la_ip_fijada_y_verifica_el_nombre(monkeypatch):
    llamadas = {}

    class Ctx:
        def wrap_socket(self, sock, server_hostname=None):
            llamadas["sni"] = server_hostname
            return "socket-tls"

    monkeypatch.setattr(cimd.socket, "create_connection",
                        lambda direccion, timeout=None: llamadas.update(direccion=direccion, timeout=timeout) or "socket")
    monkeypatch.setattr(cimd.ssl, "create_default_context", lambda: Ctx())
    con = cimd._conectar_https("app.example.com", IP_PUBLICA, 3)
    con.connect()
    assert llamadas == {"direccion": (IP_PUBLICA, 443), "timeout": 3, "sni": "app.example.com"}
    assert con.host == "app.example.com" and con.sock == "socket-tls"
