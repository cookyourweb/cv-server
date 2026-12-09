"""Ejecutor desacoplado de trabajos (R25): un hilo, cola corta y latido.

La generacion corre fuera de la peticion HTTP. Si el cliente se desconecta, el trabajo
sigue: el handler nunca hace `await` del future (D10) porque cancelarlo cancelaria lo
que aun esta en la cola.

`ThreadPoolExecutor(max_workers=1)` y no async: el nucleo (`generar_cv_core`) es sincrono
y `googleapiclient` no es thread-safe. La cola es corta a proposito: cada trabajo gasta
cuota y tarda 1-2 minutos.
"""
import logging
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock, Thread

COLA_MAXIMA = 3

logger = logging.getLogger(__name__)


class Ocupado(RuntimeError):
    """La cola esta llena: la usuaria debe reintentar (hay 3 trabajos delante)."""


class Parado(RuntimeError):
    """El ejecutor ya se cerro (apagado del proceso): no acepta mas trabajos."""


class Ejecutor:
    """Un solo hilo de generacion y una cola de `cola_maxima` trabajos en vuelo."""

    def __init__(self, ejecutar, *, max_workers=1, cola_maxima=COLA_MAXIMA):
        self._ejecutar = ejecutar
        self._cola_maxima = cola_maxima
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="trabajo-cv")
        self._futuros = set()
        self._cerrojo = Lock()
        self._parado = False

    @property
    def activos(self) -> int:
        with self._cerrojo:
            self._futuros = {f for f in self._futuros if not f.done()}
            return len(self._futuros)

    def encolar(self, trabajo_id):
        """Encola el trabajo y devuelve su future. `Ocupado` si ya hay `cola_maxima` en vuelo."""
        with self._cerrojo:
            if self._parado:
                raise Parado("el ejecutor esta cerrado")
            self._futuros = {f for f in self._futuros if not f.done()}
            if len(self._futuros) >= self._cola_maxima:
                raise Ocupado(f"hay {self._cola_maxima} trabajos en curso")
            futuro = self._pool.submit(self._ejecutar, trabajo_id)
            self._futuros.add(futuro)
            return futuro

    def parar(self, *, esperar=False):
        """Cierra la cola. Lo encolado se cancela; quien llama marca esos trabajos interrumpidos."""
        with self._cerrojo:
            self._parado = True
        self._pool.shutdown(wait=esperar, cancel_futures=True)


class Latido:
    """Hilo aparte que avisa cada `intervalo` segundos (30 por defecto, D13).

    Un fallo del aviso no mata el hilo: el barrido del siguiente arranque es la red.
    """

    def __init__(self, paso, *, intervalo=30.0):
        self._paso = paso
        self._intervalo = intervalo
        self._parar = Event()
        self._hilo = None

    def paso(self):
        self._paso()

    def arrancar(self):
        if self._hilo is not None:
            return
        self._parar.clear()
        self._hilo = Thread(target=self._bucle, name="latido-trabajos", daemon=True)
        self._hilo.start()

    def _bucle(self):
        while not self._parar.wait(self._intervalo):
            try:
                self._paso()
            except Exception as error:  # el latido no puede tumbar el proceso
                # R29b: solo el tipo; un traceback de SQLAlchemy puede traer parametros de la consulta.
                logger.warning("el latido de trabajos fallo (%s)", type(error).__name__)

    def parar(self):
        self._parar.set()
        if self._hilo is not None:
            self._hilo.join(timeout=max(1.0, self._intervalo))
            self._hilo = None
