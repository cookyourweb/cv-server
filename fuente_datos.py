"""Stable import path for the live store: the same objects as `cvserver`, re-exported.

To replace the store, patch `fuente_datos.fuente` or set `FUENTE_DATOS`. Patching
`fuente_datos.actual` would not reach `fuente()`, which resolves it in `cvserver.composicion`.
"""
from cvserver.composicion import FUENTES, actual, fuente
from cvserver.puertos import AltaSinInvitacion, Fuente, FuenteOfertas, FuenteUsuarias

__all__ = ["FUENTES", "AltaSinInvitacion", "Fuente", "FuenteOfertas", "FuenteUsuarias", "actual", "fuente"]
