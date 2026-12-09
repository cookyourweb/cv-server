"""Limite de ritmo por usuaria, en memoria (R21, D17).

Ventana deslizante de una hora: 6 `generar_cv` y 60 `consultar_cv` por usuaria (la cuota
mensual de dinero va aparte, en `cuota.py`). No toca la base de datos ni el modelo: se
comprueba ANTES de reservar nada. Es por proceso; con una sola instancia en Render basta.
El reloj se inyecta para poder probarlo sin esperar.
"""
import time
from collections import deque
from threading import Lock

VENTANA = 3600
POR_DEFECTO = {"generar_cv": 6, "consultar_cv": 60}


class LimiteExcedido(Exception):
    def __init__(self, espera: int):
        super().__init__("limite de ritmo excedido")
        self.espera = espera  # segundos hasta que caduque la peticion mas antigua


class Limites:
    def __init__(self, *, generaciones: int = POR_DEFECTO["generar_cv"],
                 consultas: int = POR_DEFECTO["consultar_cv"], ahora=time.monotonic):
        self._maximos = {"generar_cv": generaciones, "consultar_cv": consultas}
        self._ahora = ahora
        self._peticiones: dict[tuple[str, object], deque] = {}
        self._cerrojo = Lock()

    @classmethod
    def desde_entorno(cls, entorno) -> "Limites":
        """`MCP_LIMITE_GENERACIONES_HORA`: entero > 0; si no, el valor por defecto."""
        texto = (entorno.get("MCP_LIMITE_GENERACIONES_HORA") or "").strip()
        valor = int(texto) if texto.isdigit() and int(texto) > 0 else POR_DEFECTO["generar_cv"]
        return cls(generaciones=valor)

    def comprobar(self, herramienta: str, usuario_id) -> None:
        """Registra la peticion o lanza `LimiteExcedido`. Un rechazo NO cuenta como peticion."""
        maximo = self._maximos[herramienta]  # KeyError: herramienta sin limite = bug nuestro
        ahora = self._ahora()
        with self._cerrojo:
            self._purgar(ahora)
            cola = self._peticiones.setdefault((herramienta, usuario_id), deque())
            if len(cola) >= maximo:
                raise LimiteExcedido(max(1, int(cola[0] + VENTANA - ahora)))
            cola.append(ahora)

    def usuarias_en_memoria(self) -> int:
        with self._cerrojo:
            return len({usuario for _h, usuario in self._peticiones})

    def _purgar(self, ahora: float) -> None:
        """Olvida lo caducado y las usuarias sin peticiones: la memoria no crece sin limite."""
        for clave in list(self._peticiones):
            cola = self._peticiones[clave]
            while cola and cola[0] <= ahora - VENTANA:
                cola.popleft()
            if not cola:
                del self._peticiones[clave]
