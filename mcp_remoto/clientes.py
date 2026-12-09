"""Busqueda de clientes OAuth: prerregistro > CIMD > DCR (R13, D7).

- Prerregistrados: claude.ai, Claude Code y OpenCode (publicos) + `MCP_CLIENTES` (JSON en el entorno, solo lectura).
  Un secreto NUNCA va en el JSON: se nombra la variable (`secreto_var`) y su valor se lee al buscar, sin guardarlo.
- CIMD: el `client_id` es una URL https; se descarga con las defensas de `cimd.py`.
- DCR: clientes publicos guardados por `/register` (solo si el flag esta activo).
"""
import json
import logging
from collections.abc import Awaitable, Callable, Mapping

import anyio.to_thread
from mcp.shared.auth import OAuthClientInformationFull

from mcp_remoto import almacen
from mcp_remoto.oauth_puro import ErrorCIMD, _redirect_registrable

logger = logging.getLogger(__name__)

ALCANCE = "cv"
_FABRICA = (
    {"client_id": "claude-ai", "client_name": "Claude (claude.ai)",
     "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"]},
    {"client_id": "claude-code", "client_name": "Claude Code",
     "redirect_uris": ["http://localhost/callback", "http://127.0.0.1/callback"]},
    {"client_id": "opencode", "client_name": "OpenCode",
     "redirect_uris": ["http://127.0.0.1:19876/mcp/oauth/callback", "http://localhost:19876/mcp/oauth/callback"]},
)


def construir_cliente(client_id: str, nombre: str, redirect_uris: list[str], secreto: str | None = None):
    return OAuthClientInformationFull(
        client_id=client_id, client_name=nombre, redirect_uris=redirect_uris, scope=ALCANCE,
        grant_types=["authorization_code", "refresh_token"], response_types=["code"],
        token_endpoint_auth_method="client_secret_post" if secreto else "none", client_secret=secreto or None)


def _desde_entrada(entrada: object, entorno: Mapping[str, str]):
    """Cliente de una entrada de `MCP_CLIENTES`, o None si no es aceptable (nunca lanza)."""
    if not isinstance(entrada, dict):
        return None
    client_id, nombre, uris = entrada.get("client_id"), entrada.get("client_name"), entrada.get("redirect_uris")
    if (not isinstance(client_id, str) or not client_id or "client_secret" in entrada or not isinstance(uris, list)
            or not uris or not all(_redirect_registrable(u) for u in uris)):
        return None
    secreto = None
    if "secreto_var" in entrada:
        variable = entrada["secreto_var"]
        secreto = (entorno.get(variable) or "").strip() if isinstance(variable, str) else ""
        if not secreto:
            logger.warning("cliente prerregistrado omitido: falta la variable %s", variable)
            return None
    return construir_cliente(client_id, nombre if isinstance(nombre, str) and nombre else client_id, uris, secreto)


def prerregistrados(entorno: Mapping[str, str]) -> dict[str, OAuthClientInformationFull]:
    """De fabrica + `MCP_CLIENTES`; el entorno puede sustituir uno de fabrica. Se calcula en cada llamada."""
    extras: object = []
    if (entorno.get("MCP_CLIENTES") or "").strip():
        try:
            extras = json.loads(entorno["MCP_CLIENTES"])
        except ValueError:
            logger.warning("MCP_CLIENTES no es JSON valido: se ignora")
    if not isinstance(extras, list):
        extras = []
    resultado = {}
    for entrada in (*_FABRICA, *extras):
        cliente = _desde_entrada(entrada, entorno)
        if cliente is not None:
            resultado[cliente.client_id] = cliente
    return resultado


class BuscadorClientes:
    """`buscar` es el `buscar_cliente` del proveedor."""

    def __init__(self, *, descargador, leer_dcr: Callable[[str], Awaitable[OAuthClientInformationFull | None]],
                 entorno: Mapping[str, str]):
        self._descargador, self._leer_dcr, self._entorno = descargador, leer_dcr, entorno

    async def buscar(self, client_id: str) -> OAuthClientInformationFull | None:
        cliente = prerregistrados(self._entorno).get(client_id)
        if cliente is not None:
            return cliente
        if client_id.startswith("https://"):
            try:
                doc = await anyio.to_thread.run_sync(self._descargador.descargar, client_id)
                return construir_cliente(doc.client_id, doc.nombre, list(doc.redirect_uris))
            except ErrorCIMD as e:
                logger.info("CIMD rechazado: %s", e)
        return await self._leer_dcr(client_id)


def leer_dcr_de_bd(motor: Callable[[], object]):
    """`leer_dcr` real: busca el cliente en `mcp_clientes` (origen dcr) en un hilo."""
    def leer_sync(client_id: str):
        with motor().connect() as c:
            return almacen.leer_cliente_dcr(c, client_id)

    async def leer(client_id: str) -> OAuthClientInformationFull | None:
        metadatos = await anyio.to_thread.run_sync(leer_sync, client_id)
        return OAuthClientInformationFull.model_validate(metadatos) if metadatos else None

    return leer
