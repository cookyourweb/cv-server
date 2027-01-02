"""Composition root: `FUENTE_DATOS`, read on EVERY call (D1), picks the adapter of each port.

Adapters are imported inside `fuente()`, so importing this module loads none of them.
"""
import os

from cvserver.puertos import Fuente

FUENTES = ("notion", "postgres")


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
