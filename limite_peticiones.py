"""Per-IP request limits and security headers, shared by Flask (production) and FastAPI.

One module for both servers, so the move from gunicorn to uvicorn changes nothing (the same
idea as CORS in server.cabeceras_cors / api._cabeceras_cors).

Limits
------
A sliding window per client IP: at most N requests in the last `VENTANA_S` seconds.
- `MAXIMO_GENERAL` for every route, `MAXIMO_IA` (much lower) for the routes that call an LLM.
- `/health` is exempt: Render's health check and the keep-alive ping hit it constantly.
- A valid machine key (n8n) is exempt: the daily run calls many times from one IP.

The state lives in memory, which is right while the service runs ONE worker (the executor and
the quota reservations already assume it). With N workers each would count on its own, so the
effective limit would be N times higher: move it to Redis then.

The client IP
-------------
Behind Render every request arrives from the proxy, so the socket address is useless. And
Render's proxy APPENDS to a caller-supplied X-Forwarded-For, so that header can be forged.
CF-Connecting-IP is set by Cloudflare, in front of Render, which overwrites whatever the client
sent. Without it (local, tests without the header) the socket address is used.
"""
import threading
import time
from collections import deque

VENTANA_S = 60
MAXIMO_GENERAL = 60  # a person clicking around never gets near 1 request per second
MAXIMO_IA = 10       # each one spends money on an LLM; the monthly quota is the second wall
# All clients together on the LLM routes. The per-IP limit trusts CF-Connecting-IP, which only
# holds if every request goes through Cloudflare (Render's documented setup). If one ever did not,
# a forged IP per request would dodge the per-IP limit; this ceiling does not care about IPs.
# Its price, accepted: such an attacker could use up the 30 and block the LLM routes for other
# web users for a minute. n8n (machine key) is exempt, so the daily run is never blocked, and
# the alternative was an unbounded bill.
MAXIMO_IA_GLOBAL = 30
_TODAS = "*"  # the key of the global window

RUTAS_EXENTAS = ("/health",)
RUTAS_IA = ("/generar-cv", "/generar-carta", "/cv-master/check", "/extraccion")

_ahora = time.monotonic  # indirection so tests can use a fake clock
_LIMPIAR_CADA = 10_000   # forget idle IPs when the table grows past this


class _Ventana:
    """Timestamps of the recent requests of each key, in a sliding window."""

    def __init__(self, maximo: int):
        self.maximo = maximo
        self._vistas: dict[str, deque] = {}
        self._cerrojo = threading.Lock()

    def admitir(self, clave: str) -> int | None:
        """None if the request is allowed, else the seconds to wait (Retry-After)."""
        ahora = _ahora()
        with self._cerrojo:
            vistas = self._vistas.setdefault(clave, deque())
            while vistas and ahora - vistas[0] >= VENTANA_S:
                vistas.popleft()
            if len(vistas) >= self.maximo:
                return max(1, int(VENTANA_S - (ahora - vistas[0])) + 1)
            vistas.append(ahora)
            if len(self._vistas) > _LIMPIAR_CADA:
                self._olvidar_inactivas(ahora)
            return None

    def _olvidar_inactivas(self, ahora: float) -> None:
        for clave in [c for c, v in self._vistas.items() if not v or ahora - v[-1] >= VENTANA_S]:
            del self._vistas[clave]

    def reiniciar(self) -> None:
        with self._cerrojo:
            self._vistas.clear()


_general = _Ventana(MAXIMO_GENERAL)
_ia = _Ventana(MAXIMO_IA)
_ia_global = _Ventana(MAXIMO_IA_GLOBAL)


def reiniciar() -> None:
    """Empties every window. For tests."""
    _general.reiniciar()
    _ia.reiniciar()
    _ia_global.reiniciar()


def ip_del_cliente(cabeceras, direccion_socket: str | None) -> str:
    ip = (cabeceras.get("CF-Connecting-IP") or "").strip()
    return ip or direccion_socket or "desconocida"


def esperar_antes_de(ruta: str, ip: str, clave_maquina_valida: bool) -> int | None:
    """None if the request may go on, else the seconds the client must wait."""
    if clave_maquina_valida or ruta in RUTAS_EXENTAS:
        return None
    espera = _general.admitir(ip)
    if espera is None and ruta.startswith(RUTAS_IA):
        espera = _ia.admitir(ip)
        if espera is None:
            espera = _ia_global.admitir(_TODAS)
    return espera


MENSAJE_429 = "Demasiadas peticiones. Espera un momento y vuelve a intentarlo."

# Instructions to the browser. The service is a JSON API plus one static landing page.
_COMUNES = {
    "X-Content-Type-Options": "nosniff",      # do not guess a type: a JSON is never run as script
    "X-Frame-Options": "DENY",                # never inside someone else's <iframe> (clickjacking)
    "Referrer-Policy": "no-referrer",         # links never leak our URLs to other sites
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",  # HTTPS only, for a year
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}
# A JSON response loads nothing, so it may forbid everything. The landing page has an inline
# <style>, so it only forbids being framed.
_CSP_API = "default-src 'none'; frame-ancestors 'none'"
_CSP_HTML = "frame-ancestors 'none'"


def cabeceras_de_seguridad(tipo_de_contenido: str | None) -> dict:
    es_html = (tipo_de_contenido or "").startswith("text/html")
    return {**_COMUNES, "Content-Security-Policy": _CSP_HTML if es_html else _CSP_API}
