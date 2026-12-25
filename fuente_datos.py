"""Which store is live: `FUENTE_DATOS`, read on EVERY call (D1).

Only the piece F1-6a needs. TODO(F1-5a): the `FuenteUsuarias`/`FuenteOfertas` ports, their
Notion and Postgres adapters and `/health` come there.
"""
import os

FUENTES = ("notion", "postgres")


def actual() -> str:
    """`notion` while unset (today's behaviour); an unknown value is an error, never a guess."""
    valor = os.getenv("FUENTE_DATOS", "").strip() or "notion"
    if valor not in FUENTES:
        raise ValueError("FUENTE_DATOS must be 'notion' or 'postgres'")
    return valor
