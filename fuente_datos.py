"""Which store is live: `FUENTE_DATOS`, read on EVERY call (D1). The only place that chooses an adapter.

`fuente()` returns the adapters of the live store. TODO(F1-5b): add `ofertas`, the offers port
of the design (and the Notion offers adapter that `/maquina` is waiting for).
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


class Fuente(NamedTuple):
    usuarias: FuenteUsuarias


def actual() -> str:
    """`notion` while unset (today's behaviour); an unknown value is an error, never a guess."""
    valor = os.getenv("FUENTE_DATOS", "").strip() or "notion"
    if valor not in FUENTES:
        raise ValueError("FUENTE_DATOS must be 'notion' or 'postgres'")
    return valor


def fuente(**notion_) -> Fuente:
    """The live adapters. `notion_` lets a caller hand its own Notion functions to the Notion
    adapter (server.py's re-exports, which tests replace); Postgres ignores them."""
    if actual() == "postgres":
        from fuente_postgres import UsuariasPostgres
        return Fuente(UsuariasPostgres())
    from fuente_notion import UsuariasNotion
    return Fuente(UsuariasNotion(**notion_))
