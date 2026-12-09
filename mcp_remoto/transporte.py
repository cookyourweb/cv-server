"""Adaptador MCP (J3b): registra `generar_cv` y `consultar_cv` en el SDK y protege `/mcp`.

La logica esta en `herramientas.py` (pura, con todo inyectado). Aqui solo hay cableado:
- la identidad sale del token (`quien_del_token`), nunca de los argumentos (R12);
- las funciones son sincronas y tocan base de datos: van a un hilo (`to_thread`), que NO se cancela al
  desconectarse el cliente (el trabajo, ademas, vive en el ejecutor: R25, D10);
- espera hibrida (R26) con progreso, consultando la base y sin esperar nunca al future del ejecutor;
- un `ToolError` sale tal cual (`isError`); cualquier otra excepcion, con el mensaje generico del
  catalogo, sin su texto (R29b).
"""
import logging
from dataclasses import dataclass
from functools import partial
from typing import Annotated, Callable

import anyio
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field

from mcp_remoto import errores, espera
from mcp_remoto.config import ConfiguracionMCP
from mcp_remoto.herramientas import (ANOTACIONES_CONSULTAR, ANOTACIONES_GENERAR, DESCRIPCION_CONSULTAR,
                                     DESCRIPCION_GENERAR, Herramientas, Quien)
from mcp_remoto.identidad import usuario_id_de

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Servicios:
    """Lo que necesitan las herramientas: ya construido y listo para inyectar."""

    trabajos: object
    email_de: Callable[[object], str | None]
    buscar_en_notion: Callable[[str], object | None]
    limites: object


def quien_del_token() -> Quien:
    """Usuaria y cliente del token de acceso de ESTA peticion. Sin token valido no hay identidad."""
    token = get_access_token()
    if token is None:
        raise ToolError(errores.mensaje("interno"))
    try:
        return Quien(usuario_id=usuario_id_de(token.subject), client_id=token.client_id)
    except ValueError:
        raise ToolError(errores.mensaje("interno")) from None


class Adaptador:
    def __init__(self, servicios: Servicios, *, espera: float, quien: Callable[[], Quien] = quien_del_token):
        self._espera = espera
        self._herramientas = Herramientas(
            quien=quien, email_de=lambda usuario_id: servicios.email_de(usuario_id),
            buscar_en_notion=servicios.buscar_en_notion, trabajos=servicios.trabajos, limites=servicios.limites)

    async def generar_cv(
        self,
        empresa: Annotated[str, Field(description="Nombre de la empresa de la oferta.")],
        puesto: Annotated[str, Field(description="Puesto al que te presentas.")],
        descripcion: Annotated[str, Field(description="Texto de la oferta de empleo (descripción del puesto).")],
        idioma: Annotated[str | None, Field(description="Idioma del CV: «es» (por defecto) o «en».")] = None,
        ctx: Context | None = None,
    ):
        inicial = await self._en_hilo(self._herramientas.generar_cv, empresa, puesto, descripcion, idioma)
        if inicial["estado"] != "en_curso" or self._espera <= 0:
            return inicial
        return await espera.esperar(
            partial(self._en_hilo, self._herramientas.estado_de, inicial["trabajo_id"]), inicial,
            segundos=self._espera, progreso=_progreso(ctx))

    async def consultar_cv(
        self,
        trabajo_id: Annotated[str | None, Field(description="Id del trabajo; sin él, lista tus últimos CVs.")] = None,
    ):
        return await self._en_hilo(self._herramientas.consultar_cv, trabajo_id)

    async def _en_hilo(self, funcion, *args):
        try:
            return await anyio.to_thread.run_sync(funcion, *args)
        except ToolError:
            raise
        except Exception as error:  # nunca se reenvia su texto (R29b): solo el tipo en el log
            logger.warning("fallo inesperado en una herramienta MCP: %s", type(error).__name__)
            raise errores.desde_excepcion(error) from None


def _progreso(ctx):
    """Aviso de progreso al cliente. Sin `Context` (o sin `progressToken`) el SDK no envia nada."""
    if ctx is None:
        return None

    async def avisar(segundos: float, mensaje: str) -> None:
        await ctx.report_progress(segundos, None, mensaje)
    return avisar


def crear_servidor(adaptador: Adaptador) -> MCPServer:
    servidor = MCPServer("CV Generator")
    servidor.add_tool(adaptador.generar_cv, name="generar_cv", description=DESCRIPCION_GENERAR,
                      annotations=ANOTACIONES_GENERAR, structured_output=False)
    servidor.add_tool(adaptador.consultar_cv, name="consultar_cv", description=DESCRIPCION_CONSULTAR,
                      annotations=ANOTACIONES_CONSULTAR, structured_output=False)
    return servidor


def seguridad(config: ConfiguracionMCP) -> TransportSecuritySettings:
    """Host y Origin (R16): un Host no listado da 421; un Origin presente y no listado, 403; sin Origin pasa."""
    return TransportSecuritySettings(enable_dns_rebinding_protection=True,
                                     allowed_hosts=list(config.hosts_permitidos),
                                     allowed_origins=list(config.origenes_permitidos))


def endpoint_mcp(adaptador: Adaptador, config: ConfiguracionMCP):
    """(app ASGI de `/mcp`, gestor de sesiones). Sin sesion (R15): cada peticion se sirve sola."""
    servidor = crear_servidor(adaptador)
    sdk = servidor.streamable_http_app(streamable_http_path="/mcp", stateless_http=True,
                                       transport_security=seguridad(config))
    return sdk.routes[0].endpoint, servidor.session_manager
