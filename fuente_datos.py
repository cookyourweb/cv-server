"""Which store is live: `FUENTE_DATOS`, read on EVERY call (D1). The only place that chooses an adapter.

`fuente()` returns the adapters of the live store. The offers port does not have the `/maquina`
actions yet: see the TODO in `rutas_maquina`.
"""
import os
from typing import NamedTuple, Protocol

FUENTES = ("notion", "postgres")


class AltaSinInvitacion(Exception):
    """This store cannot create a user from a form: an account needs an invitation and a sign-in."""


class FuenteUsuarias(Protocol):
    def perfil_por_email(self, email: str) -> dict | None:
        """The profile behind any of her mailboxes, or None when there is no such user."""

    def activas(self) -> list[dict]:
        """`{id, nombre, email, activo}` of every active user."""

    def crear(self, datos: dict) -> dict:
        """Create a user from the registration form, or raise `AltaSinInvitacion`."""


class FuenteOfertas(Protocol):
    campo_id: str   # the key under which the search response reports the new id
    etiqueta: str   # how the search errors name this store

    def crear_para_usuaria(self, usuaria: dict, oferta: dict, idioma: str) -> tuple[str | None, bool]:
        """`(id, new)` of her offer. `usuaria` has `user_id` (Neon) and `notion_id`, and each
        adapter uses its own. `(None, False)`: she deleted it, so it is not imported again."""


class Fuente(NamedTuple):
    usuarias: FuenteUsuarias
    ofertas: FuenteOfertas


def actual() -> str:
    """`notion` while unset (today's behaviour); an unknown value is an error, never a guess."""
    valor = os.getenv("FUENTE_DATOS", "").strip() or "notion"
    if valor not in FUENTES:
        raise ValueError("FUENTE_DATOS must be 'notion' or 'postgres'")
    return valor


def fuente(**notion_) -> Fuente:
    """The live adapters. `notion_` lets a caller hand its own Notion functions to the Notion
    adapters (server.py's re-exports, which tests replace); Postgres ignores them."""
    if actual() == "postgres":
        from fuente_postgres import OfertasPostgres, UsuariasPostgres
        return Fuente(UsuariasPostgres(), OfertasPostgres())
    from fuente_notion import OfertasNotion, UsuariasNotion
    crear_oferta = notion_.pop("crear_oferta", None)
    return Fuente(UsuariasNotion(**notion_), OfertasNotion(crear_oferta))
