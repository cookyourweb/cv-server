"""Identidad de la llamada MCP: la usuaria sale SOLO del token (R12, D15)."""
from uuid import UUID

from sqlalchemy import text


def usuario_id_de(subject) -> UUID:
    """`subject` del token de acceso (`str(usuarios.id)`). Algo que no sea un UUID lanza ValueError."""
    if not isinstance(subject, str):
        raise ValueError("subject del token no valido")
    return UUID(subject)


def email_principal(c, usuario_id) -> str | None:
    """Buzon principal de la usuaria, leido en cada llamada (ADR-003: puede tener varios)."""
    return c.execute(text(
        "SELECT email FROM usuario_emails WHERE usuario_id=:u ORDER BY principal DESC, email LIMIT 1"),
        {"u": usuario_id}).scalar_one_or_none()
