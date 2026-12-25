"""Postgres adapter of the ports in `fuente_datos`: users are the Neon accounts.

Neon holds less than the Notion record (no phone, LinkedIn, CV e-mail or Drive master), so
those keys are absent. There is no "active" flag either: every account is active.
"""
import logging
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

import base_de_datos
from fuente_datos import AltaSinInvitacion
from repositorio import RepositorioDeUsuaria
from usuarias import BaseDeDatosNoDisponible, id_por_emails

logger = logging.getLogger(__name__)


@contextmanager
def _lectura():
    """A transaction whose failures carry no SQL, parameters or connection string."""
    try:
        with base_de_datos.transaccion() as conexion:
            yield conexion
    except (SQLAlchemyError, base_de_datos.ErrorDeBaseDeDatos) as error:
        logger.error("database error reading users: %s", type(error).__name__)
        raise BaseDeDatosNoDisponible() from None


class UsuariasPostgres:
    def perfil_por_email(self, email: str) -> dict | None:
        with _lectura() as c:
            usuario_id = id_por_emails([email or ""], c)
            if usuario_id is None:
                return None
            cuenta = c.execute(text(
                "SELECT u.nombre, e.email FROM usuarios u "
                "LEFT JOIN usuario_emails e ON e.usuario_id = u.id AND e.principal WHERE u.id = :usuario_id"),
                {"usuario_id": usuario_id}).first()
            perfil = RepositorioDeUsuaria(c, usuario_id).obtener_perfil() or {}
        return {
            "user_id":     str(usuario_id),
            "notion_id":   "",
            "nombre":      cuenta.nombre or "",
            "email":       cuenta.email or email.strip().lower(),
            "activo":      True,
            "rol":         perfil.get("rol") or "",
            "stack":       list(perfil.get("stack") or []),
            "modalidad":   list(perfil.get("modalidad") or []),
            "ciudad":      perfil.get("ubicacion") or "",
            "salario_min": perfil.get("salario_min") or 0,
        }

    def activas(self) -> list[dict]:
        with _lectura() as c:
            filas = c.execute(text(
                "SELECT e.usuario_id, u.nombre, e.email FROM usuarios u "
                "JOIN usuario_emails e ON e.usuario_id = u.id AND e.principal "
                "ORDER BY u.creado_en, e.email")).all()
        return [{"id": str(f.usuario_id), "nombre": f.nombre or "", "email": f.email, "activo": True}
                for f in filas]

    def crear(self, datos: dict) -> dict:
        raise AltaSinInvitacion()
