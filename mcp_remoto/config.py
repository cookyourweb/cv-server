"""Configuracion del MCP remoto. Se lee al LLAMAR, nunca al importar (R17, R38).

Falla cerrado: con el flag activo pero sin URL publica, base de datos o secreto
de Google, no se monta nada. Solo se nombran las variables, nunca sus valores.
"""
import os
from dataclasses import dataclass, field

from mcp_remoto.oauth_puro import _loopback, canonicalizar_recurso

_ACTIVO = {"1", "true", "yes", "on"}


def _texto(entorno, nombre: str) -> str:
    return (entorno.get(nombre) or "").strip()


def _url_publica_aceptable(url: str) -> bool:
    canonica = canonicalizar_recurso(url)
    return canonica is not None and (canonica.startswith("https://") or _loopback(canonica) is not None)


@dataclass(frozen=True)
class ConfiguracionMCP:
    activo: bool
    dcr_activo: bool = False
    url_publica: str = field(default="", repr=False)
    database_url: str = field(default="", repr=False)
    google_secreto: str = field(default="", repr=False)

    @classmethod
    def desde_entorno(cls, entorno=None) -> "ConfiguracionMCP":
        e = os.environ if entorno is None else entorno
        return cls(
            activo=_texto(e, "MCP_REMOTO_ACTIVO").lower() in _ACTIVO,
            dcr_activo=_texto(e, "MCP_DCR_ACTIVO").lower() in _ACTIVO,
            url_publica=_texto(e, "MCP_URL_PUBLICA"),
            database_url=_texto(e, "DATABASE_URL"),
            google_secreto=_texto(e, "GOOGLE_OAUTH_CLIENT_SECRET"),
        )

    def faltantes(self) -> tuple[str, ...]:
        """Nombres (nunca valores) de lo que falta o no es aceptable."""
        pares = (
            ("MCP_URL_PUBLICA", _url_publica_aceptable(self.url_publica)),
            ("DATABASE_URL", bool(self.database_url)),
            ("GOOGLE_OAUTH_CLIENT_SECRET", bool(self.google_secreto)),
        )
        return tuple(nombre for nombre, bien in pares if not bien)

    def recurso(self) -> str:
        """URL canonica del recurso protegido: la audiencia de los tokens."""
        base = canonicalizar_recurso(self.url_publica)
        if base is None:
            raise ValueError("MCP_URL_PUBLICA no es aceptable")
        return base.removesuffix("/") + "/mcp"


@dataclass(frozen=True)
class Montaje:
    montar: bool
    faltantes: tuple[str, ...] = ()

    @property
    def mensaje(self) -> str:
        if self.faltantes:
            return "MCP remoto NO montado (falta o no es valido: " + ", ".join(self.faltantes) + ")"
        return "MCP remoto montado" if self.montar else "MCP remoto apagado"


def decidir_montaje(config: ConfiguracionMCP) -> Montaje:
    if not config.activo:
        return Montaje(False)
    faltantes = config.faltantes()
    return Montaje(not faltantes, faltantes)
