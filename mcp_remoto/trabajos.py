"""Servicio de trabajos largos: idempotencia por huella y estados (R23, R24, R27).

La entrada (con la descripcion de la oferta) viaja en memoria hasta el ejecutor; en la
base de datos solo quedan la huella HMAC, los datos cortos y el resultado.

Reglas que sostiene este modulo:
- Misma entrada y aun en curso -> el MISMO trabajo y UNA sola reserva (R23).
- Misma entrada recien terminada -> el resultado guardado, sin cobrar otra vez (R23).
- Un fallo que no entrega el CV -> se cierra la reserva (unidades devueltas, R24/R31).
- Al arrancar/parar, el barrido interrumpe y devuelve (R27).
"""
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import Lock
from uuid import uuid4

from mcp_remoto import trabajos_almacen as almacen
from mcp_remoto.ejecutor import Latido, Ocupado
from mcp_remoto.huella import huella as calcular_huella
from mcp_remoto.reserva_trabajo import ErrorDobleReserva, ReservaUnica

VENTANA_LISTO = timedelta(minutes=30)
LATIDO_CADUCO = timedelta(minutes=3)
VENTANA_RECIENTES = timedelta(hours=48)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Entrada:
    usuario_id: object
    client_id: str
    email: str
    empresa: str
    puesto: str
    descripcion: str
    idioma: str


@dataclass(frozen=True)
class Pedido:
    """`nuevo`: se acaba de crear y encolar. `repetido`: se devuelve un resultado guardado."""

    trabajo: almacen.Trabajo
    nuevo: bool
    repetido: bool


def _codigo_de_error(error) -> str:
    """Codigo del catalogo (J3) a partir del estado con el que el nucleo cerro el CVError."""
    status = getattr(error, "status", None)
    if status == 429:
        return _motivo_de_rechazo(error)
    return {403: "byok_denegado", 404: "sin_perfil_notion", 500: "drive", 502: "master_ilegible",
            503: "modelo_no_disponible"}.get(status, "interno")


def _motivo_de_rechazo(error) -> str:
    """`cuota` (sus unidades) o `tope` (el gasto global del mes), segun el `motivo` del nucleo."""
    return "tope" if (getattr(error, "extra", None) or {}).get("motivo") == "tope" else "cuota"


class Trabajos:
    def __init__(self, abrir, ejecutor, *, generar=None, cerrar=None, ahora=None, instancia=None,
                 entorno=None, intervalo_latido=30.0):
        self._abrir = abrir                      # contextmanager: motor.begin o nullcontext en tests
        self._ejecutor = ejecutor
        self._generar = generar or _generar_por_defecto
        self._cerrar = cerrar or _cerrar_por_defecto
        self._ahora = ahora or _ahora_utc
        self._instancia = instancia or uuid4().hex
        self._entorno = entorno
        self._entradas = {}
        self._cerrojo = Lock()
        self._latido = Latido(self._latir, intervalo=intervalo_latido)

    @property
    def instancia(self) -> str:
        return self._instancia

    def arrancar(self):
        """Lifespan: barrido de lo que quedo a medias y latido periodico (R27)."""
        self.barrer()
        self._latido.arrancar()

    def pedir(self, *, usuario_id, client_id: str, email: str, empresa: str, puesto: str,
              descripcion: str = "", idioma: str = "") -> Pedido:
        """Crea (o engancha) el trabajo de esta entrada. La reserva solo la hace el ejecutor."""
        huella = calcular_huella(usuario_id, empresa, puesto, descripcion, idioma, entorno=self._entorno)
        ahora = self._ahora()
        with self._abrir() as c:
            almacen.borrar_vencidos(c, ahora)
            pedido = self._resolver(c, usuario_id, client_id, huella, empresa, puesto, idioma, ahora)
        if not pedido.nuevo:
            return pedido

        trabajo_id = pedido.trabajo.id
        with self._cerrojo:
            self._entradas[trabajo_id] = Entrada(usuario_id, client_id, email, empresa, puesto,
                                                 descripcion, idioma)
        try:
            self._ejecutor.encolar(trabajo_id)
        except Ocupado:
            with self._cerrojo:
                self._entradas.pop(trabajo_id, None)
            with self._abrir() as c:
                almacen.marcar_fallido(c, trabajo_id, "ocupado", self._ahora())
            raise
        with self._abrir() as c:  # estado real al salir de la peticion (puede estar ya listo)
            return Pedido(almacen.leer(c, trabajo_id, usuario_id=usuario_id) or pedido.trabajo, True, False)

    def consultar(self, usuario_id, trabajo_id) -> almacen.Trabajo | None:
        """Solo el trabajo de esa usuaria: un id ajeno se comporta como inexistente (IDOR)."""
        with self._abrir() as c:
            almacen.borrar_vencidos(c, self._ahora())
            return almacen.leer(c, trabajo_id, usuario_id=usuario_id)

    def recientes(self, usuario_id, limite: int = 5) -> list[almacen.Trabajo]:
        """Los ultimos trabajos de la usuaria en 48 h (`consultar_cv` sin id, R19)."""
        ahora = self._ahora()
        with self._abrir() as c:
            almacen.borrar_vencidos(c, ahora)
            return almacen.recientes(c, usuario_id, ahora - VENTANA_RECIENTES, limite)

    def barrer(self):
        """Interrumpe lo que lleva mas de 3 min sin latido y devuelve sus unidades (R27)."""
        ahora = self._ahora()
        with self._abrir() as c:
            caducados = almacen.interrumpir_caducados(c, ahora, ahora - LATIDO_CADUCO)
        for _trabajo_id, reserva_id in caducados:
            self._devolver(reserva_id)

    def parar(self):
        """Apagado (SIGTERM lo ejecuta uvicorn en el lifespan): cierra lo propio y devuelve (R27)."""
        self._latido.parar()
        self._ejecutor.parar()
        with self._abrir() as c:
            propios = almacen.interrumpir_instancia(c, self._instancia, self._ahora())
        for _trabajo_id, reserva_id in propios:
            self._devolver(reserva_id)

    # --- el hilo del ejecutor ---------------------------------------------------------------------
    def ejecutar(self, trabajo_id):
        """Entrada publica del trabajador: lo que J3 pasa como `ejecutar` al `Ejecutor`."""
        self._ejecutar(trabajo_id)

    def _ejecutar(self, trabajo_id):
        """Corre en el hilo del ejecutor, fuera de la peticion HTTP (R25)."""
        with self._cerrojo:
            entrada = self._entradas.pop(trabajo_id, None)
        if entrada is None:
            return
        with self._abrir() as c:
            if not almacen.marcar_generando(c, trabajo_id, self._instancia, self._ahora()):
                return  # lo interrumpio el barrido o la parada mientras esperaba

        reserva = ReservaUnica()
        try:
            resultado = self._generar(entrada, self._gancho(trabajo_id, reserva))
        except BaseException as error:  # tambien cierra la reserva si el hilo se corta
            self._devolver(reserva.id)
            codigo = _codigo_de_error(error)
            with self._abrir() as c:
                if getattr(error, "status", None) == 429:  # rechazo de cuota: no es un fallo (R32)
                    se_renueva = (getattr(error, "extra", None) or {}).get("se_renueva")
                    almacen.marcar_rechazado(c, trabajo_id, codigo, se_renueva, self._ahora())
                else:
                    almacen.marcar_fallido(c, trabajo_id, codigo, self._ahora())
            return
        with self._abrir() as c:
            almacen.marcar_listo(c, trabajo_id, resultado, self._ahora())

    def _gancho(self, trabajo_id, reserva: ReservaUnica):
        """`al_reservar` del trabajo: guarda el id UNA vez. El 2.o lanza (R24)."""
        def gancho(reserva_id):
            reserva(reserva_id)  # un segundo id revienta aqui, antes de tocar la base
            with self._abrir() as c:
                if not almacen.guardar_reserva(c, trabajo_id, reserva_id):
                    raise ErrorDobleReserva("el trabajo ya tenia una reserva de cuota")
        return gancho

    def _resolver(self, c, usuario_id, client_id, huella, empresa, puesto, idioma, ahora) -> Pedido:
        for _ in range(2):
            repetido = almacen.listo_reciente(c, usuario_id, huella, ahora - VENTANA_LISTO)
            if repetido is not None:
                return Pedido(repetido, False, True)
            nuevo = almacen.crear(c, usuario_id=usuario_id, client_id=client_id, huella=huella,
                                   empresa=empresa, puesto=puesto, idioma=idioma,
                                   instancia=self._instancia, ahora=ahora)
            if nuevo is not None:
                return Pedido(almacen.leer(c, nuevo, usuario_id=usuario_id), True, False)
            en_vuelo = almacen.en_vuelo(c, usuario_id, huella)
            if en_vuelo is not None:
                return Pedido(en_vuelo, False, False)
        # Carrera extrema: el trabajo termino entre el INSERT y la lectura, dos veces.
        raise RuntimeError("no se pudo crear ni enganchar el trabajo")

    def _latir(self):
        with self._abrir() as c:
            almacen.latir_instancia(c, self._instancia, self._ahora())

    def _devolver(self, reserva_id) -> bool:
        """Cierra la reserva. Devuelve si de verdad se devolvio (R32: no prometer de mas)."""
        if reserva_id is None:
            return False
        try:
            return bool(self._cerrar(reserva_id))
        except Exception as error:  # la base no puede tumbar el apagado; el barrido lo reintenta
            # R29b: solo el tipo; un traceback de SQLAlchemy puede traer parametros de la consulta.
            logger.warning("no se pudo cerrar la reserva de un trabajo interrumpido (%s)", type(error).__name__)
            return False


def _ahora_utc():
    return datetime.now(timezone.utc)


def _generar_por_defecto(entrada: Entrada, al_reservar):
    from server import generar_cv_core  # import perezoso: Flask no se carga al importar el modulo
    from mcp_remoto.resumen import resumir
    core = generar_cv_core(email=entrada.email, empresa=entrada.empresa, puesto=entrada.puesto,
                           descripcion=entrada.descripcion, idioma_in=entrada.idioma,
                           al_reservar=al_reservar)
    return resumir(core)  # a la base solo link, idioma y avisos: ni email ni nombres de archivo


def _cerrar_por_defecto(reserva_id):
    import cuota
    return cuota.cerrar_interrumpida(reserva_id)
