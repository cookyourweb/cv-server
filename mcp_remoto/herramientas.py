"""Las herramientas `generar_cv` y `consultar_cv` como logica pura (R12, R18-R21, R29).

Sin MCP, sin red y sin base de datos propias: todo llega inyectado (`quien`, `email_de`,
`buscar_en_notion`, `trabajos`, `limites`). El adaptador MCP (J3b) solo registra estas dos
funciones con sus anotaciones y descripciones.

Orden obligatorio de `generar_cv`, TODO antes de tocar cuota o modelo:
  1. validar la entrada;  2. limite de ritmo;  3. perfil en Notion (Opcion A);  4. pedir el trabajo.
La cuota mensual vive dentro de `cuota.generar`, en el ejecutor (ADR-010): aqui no se duplica.

La usuaria sale SOLO del token (`quien`). Un `email` que llegue como argumento se ignora.
"""
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, TypedDict
from uuid import UUID

from mcp.types import ToolAnnotations

from mcp_remoto import errores
from mcp_remoto.ejecutor import Ocupado
from mcp_remoto.limites import LimiteExcedido
from mcp_remoto.trabajos_almacen import Trabajo
from seguridad_prompt import MAX_DESCRIPCION, MAX_EMPRESA, MAX_PUESTO

logger = logging.getLogger(__name__)

IDIOMAS = ("es", "en")
RECIENTES = 5

ANOTACIONES_GENERAR = ToolAnnotations(read_only_hint=False, destructive_hint=False,
                                      idempotent_hint=True, open_world_hint=True)
ANOTACIONES_CONSULTAR = ToolAnnotations(read_only_hint=True, destructive_hint=False,
                                        idempotent_hint=True, open_world_hint=False)

DESCRIPCION_GENERAR = (
    "Genera un CV adaptado a una oferta (empresa, puesto y descripción) a partir de tu CV maestro "
    "y lo guarda en tu Drive. Si el servidor estaba dormido tarda unos 50 s en despertar y luego "
    "1-2 min en generar. Si la respuesta es «en curso», o si la llamada se corta por tiempo, llama a "
    "consultar_cv sin argumentos para ver tus últimos CVs: repetir la misma petición no cobra dos veces."
)
DESCRIPCION_CONSULTAR = (
    "Consulta el estado de un CV que pediste (con su trabajo_id) o, sin argumentos, "
    "lista tus últimos CVs de las últimas 48 horas."
)


@dataclass(frozen=True)
class Quien:
    """Identidad de la llamada, tomada del token por el adaptador (nunca de los argumentos)."""

    usuario_id: object
    client_id: str


class ResultadoCV(TypedDict):
    estado: Literal["hecho", "en_curso", "fallido"]
    trabajo_id: str
    link: str | None
    idioma: str | None
    avisos: list[str]
    mensaje: str            # español, listo para enseñar
    empresa: str | None
    puesto: str | None
    fecha: str              # ISO 8601 de cuando se pidió


class Herramientas:
    def __init__(self, *, quien: Callable[[], Quien], email_de: Callable[[object], str | None],
                 buscar_en_notion: Callable[[str], object | None], trabajos, limites):
        self._quien = quien
        self._email_de = email_de
        self._buscar_en_notion = buscar_en_notion
        self._trabajos = trabajos
        self._limites = limites

    def generar_cv(self, empresa: str, puesto: str, descripcion: str, idioma: str | None = None,
                   **_ignorados) -> ResultadoCV:
        # `**_ignorados`: un `email` u otro argumento extra no cambia nada (R12).
        idioma = "es" if idioma is None else idioma
        empresa = _campo("empresa", empresa, MAX_EMPRESA)
        puesto = _campo("puesto", puesto, MAX_PUESTO)
        descripcion = _campo("descripcion", descripcion, MAX_DESCRIPCION)
        if idioma not in IDIOMAS:
            raise errores.validacion("idioma")

        quien = self._quien()
        self._comprobar_limite("generar_cv", quien.usuario_id)
        email = self._email_de(quien.usuario_id)
        if not email or not self._perfil_existe(email):
            raise errores.tool_error("sin_perfil_notion")
        try:
            pedido = self._trabajos.pedir(usuario_id=quien.usuario_id, client_id=quien.client_id,
                                          email=email, empresa=empresa, puesto=puesto,
                                          descripcion=descripcion, idioma=idioma)
        except Ocupado:
            raise errores.tool_error("ocupado") from None
        except Exception as error:  # nunca se reenvia su texto (R29b)
            logger.warning("fallo al pedir un trabajo: %s", type(error).__name__)
            raise errores.desde_excepcion(error) from None
        return _resultado(pedido.trabajo, repetido=pedido.repetido)

    def consultar_cv(self, trabajo_id: str | None = None) -> ResultadoCV | list[ResultadoCV]:
        quien = self._quien()
        self._comprobar_limite("consultar_cv", quien.usuario_id)
        if trabajo_id is None:
            return [_resultado(t) for t in self._trabajos.recientes(quien.usuario_id, RECIENTES)]
        try:
            identificador = UUID(trabajo_id)
        except (ValueError, AttributeError, TypeError):
            raise errores.tool_error("no_encontrado") from None
        trabajo = self._trabajos.consultar(quien.usuario_id, identificador)
        if trabajo is None:  # ajeno, inexistente o caducado: el MISMO mensaje (R29)
            raise errores.tool_error("no_encontrado")
        return _resultado(trabajo)

    def estado_de(self, trabajo_id: str) -> ResultadoCV | None:
        """Estado actual de un trabajo PROPIO, sin gastar limite: lo usa la espera hibrida del adaptador.

        Ajeno, inexistente o mal escrito -> None (el mismo caso, R29).
        """
        try:
            identificador = UUID(trabajo_id)
        except (ValueError, AttributeError, TypeError):
            return None
        trabajo = self._trabajos.consultar(self._quien().usuario_id, identificador)
        return None if trabajo is None else _resultado(trabajo)

    # --- internos --------------------------------------------------------------------------------
    def _comprobar_limite(self, herramienta: str, usuario_id) -> None:
        try:
            self._limites.comprobar(herramienta, usuario_id)
        except LimiteExcedido as exceso:
            raise errores.tool_error("limite", espera=exceso.espera) from None

    def _perfil_existe(self, email: str) -> bool:
        try:
            return self._buscar_en_notion(email) is not None
        except Exception as error:
            logger.warning("fallo al buscar el perfil en Notion: %s", type(error).__name__)
            raise errores.desde_excepcion(error) from None


def _campo(nombre: str, valor, maximo: int) -> str:
    texto = valor.strip() if isinstance(valor, str) else ""
    if not texto:
        raise errores.validacion("vacio", campo=nombre)
    if len(texto) > maximo:
        raise errores.validacion("largo", campo=nombre, maximo=maximo)
    return texto


def _resultado(trabajo: Trabajo, *, repetido: bool = False) -> ResultadoCV:
    guardado = trabajo.resultado or {}
    estado = {"listo": "hecho", "en_cola": "en_curso", "generando": "en_curso"}.get(trabajo.estado, "fallido")
    listo = trabajo.estado == "listo"
    avisos = list(guardado.get("avisos") or []) if listo else []
    link = guardado.get("link") if listo else None
    return {
        "estado": estado, "trabajo_id": str(trabajo.id), "link": link,
        "idioma": guardado.get("idioma") if listo else trabajo.idioma, "avisos": avisos,
        "mensaje": errores.mensaje_de_estado(trabajo.estado, codigo=trabajo.error_codigo,
                                             trabajo_id=trabajo.id, link=link, avisos=avisos,
                                             se_renueva=guardado.get("se_renueva"), repetido=repetido),
        "empresa": trabajo.empresa, "puesto": trabajo.puesto, "fecha": trabajo.creado_en.isoformat(),
    }
