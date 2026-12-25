"""Which store is live: `FUENTE_DATOS`, read on EVERY call (D1). The only place that chooses an adapter.

`fuente()` returns the adapters of the live store.
"""
import os
from typing import NamedTuple, Protocol

FUENTES = ("notion", "postgres")


class AltaSinInvitacion(Exception):
    """This store cannot create a user from a form: an account needs an invitation and a sign-in."""


class FuenteUsuarias(Protocol):
    perfil_basta_sin_master: bool  # False: generating without a CV master is refused (D24)

    def perfil_por_email(self, email: str) -> dict | None:
        """The profile behind any of her mailboxes, or None when there is no such user."""

    def activas(self) -> list[dict]:
        """`{id, nombre, email, activo}` of every active user."""

    def configurada(self) -> bool:
        """False when the store has no users to read: then "no such user" means "unknown"."""

    def para_puntuar(self) -> list[dict]:
        """The active users with what scoring needs: `emails`, `rol`, `stack`, `ciudad`,
        `salario_min`, and the adapter's own id (`user_id` or `notion_id`)."""

    def crear(self, datos: dict) -> dict:
        """Create a user from the registration form, or raise `AltaSinInvitacion`."""


class FuenteOfertas(Protocol):
    campo_id: str   # the key under which the search response reports the new id
    etiqueta: str   # how the search errors name this store

    def crear_para_usuaria(self, usuaria: dict, oferta: dict, idioma: str) -> tuple[str | None, bool]:
        """`(id, new)` of her offer. `usuaria` has `user_id` (Neon) and `notion_id`, and each
        adapter uses its own. `(None, False)`: she deleted it, so it is not imported again."""

    def exige_id(self) -> bool:
        """True when generating needs an `oferta_id` (R42)."""

    def leer_por_id(self, id_opaco: str) -> tuple[str, dict] | None:
        """`(owner's e-mail, {empresa, puesto, descripcion, idioma, contacto})`, or None."""

    def guardar_documentos(self, id_opaco: str, link_cv: str, cv_usado: str) -> bool:
        """Note the generated CV on that offer. Best effort: False if it could not."""

    def por_puntuar(self, usuaria: dict, limite: int = 100) -> list[dict]:
        """Her pending offers without a score: `{id, empresa, puesto, descripcion, salario,
        modalidad, ubicacion}` plus whatever the adapter needs back."""

    def vectores(self, textos_perfil: list[str], ofertas: list[dict]) -> tuple[list, list]:
        """(vectors of the profile texts, one vector per offer)."""

    def es_duplicada(self, usuaria: dict, oferta: dict, vector: list[float]) -> bool | None:
        """Near-identical to another of HER offers? None when it cannot be checked."""

    def escribir_encaje(self, usuaria: dict, id_opaco: str, encaje: int, avisos: list[str]) -> None:
        """Save the score and the warnings on HER offer, or raise."""

    def leer_de_usuaria(self, usuaria: dict, ids: list[str]) -> dict:
        """`{plain id: {puesto, descripcion, idioma, tags}}` for the ids that are HERS; the rest
        are silently absent."""

    def pendientes(self, email: str | None) -> list[dict]:
        """The `Pendiente` offers for the summary. Postgres: of one user only (`email`, or the
        only account there is). Notion keeps listing them all."""

    def detalle_maquina(self, id_opaco: str) -> dict:
        """One offer for the machine key, as `RepositorioCandidaturas.detalle`. CVError 404 for an
        unknown id, 409 for an ambiguous one."""

    def aplicar_accion(self, id_opaco: str, accion: str, intento: str | None = None) -> dict:
        """Run a named action (D14/D15) on it: `{cambiado, estado_actual, intento, fila}`, or
        `{cambiado: False, estado_actual, motivo}` when it may not run."""

    def poner_documentos(self, id_opaco: str, carta: str | None, link_cv: str | None,
                         cv_usado: str | None) -> None:
        """Save the letter and/or the CV link on that offer and date the application if it had no
        date. A part not given is left alone. Raises: never a silent loss."""

    def por_estado(self, estado: str, limite: int) -> list[dict]:
        """`{id, usuario_id}` across users. TEMPORARY, Phase A cron only: removed in F1-11b (D20)."""

    def buscar_sin_id(self, empresa: str, puesto: str) -> dict | None:
        """Notion only, for callers without an `oferta_id` (until F1-7)."""

    def guardar_cv_sin_id(self, empresa: str, puesto: str, link_cv: str, cv_usado: str) -> bool:
        """Same, by company and position."""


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
    ofertas = {k: notion_.pop(k) for k in ("crear_oferta", "buscar_oferta", "anotar_cv") if k in notion_}
    return Fuente(UsuariasNotion(**notion_), OfertasNotion(**ofertas))
