"""Postgres adapter of the ports in `fuente_datos`: users are the Neon accounts.

Offers are a shared catalogue row plus her personal row (F1-5b).

Neon holds less than the Notion record (no phone, LinkedIn, CV e-mail or Drive master), so
those keys are absent. There is no "active" flag either: every account is active.
"""
import logging
from contextlib import contextmanager
from datetime import date

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

import base_de_datos
import embeddings
import encaje_semantico
import vectores
from catalogo_ofertas import CatalogoOfertas
from fuente_datos import AltaSinInvitacion
from repositorio import RepositorioDeUsuaria
from repositorio_candidaturas import RepositorioCandidaturas
from usuarias import BaseDeDatosNoDisponible, id_por_emails

logger = logging.getLogger(__name__)


@contextmanager
def _transaccion():
    """A transaction whose failures carry no SQL, parameters or connection string."""
    try:
        with base_de_datos.transaccion() as conexion:
            yield conexion
    except (SQLAlchemyError, base_de_datos.ErrorDeBaseDeDatos) as error:
        logger.error("database error: %s", type(error).__name__)
        raise BaseDeDatosNoDisponible() from None


class UsuariasPostgres:
    def perfil_por_email(self, email: str) -> dict | None:
        with _transaccion() as c:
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
        with _transaccion() as c:
            filas = c.execute(text(
                "SELECT e.usuario_id, u.nombre, e.email FROM usuarios u "
                "JOIN usuario_emails e ON e.usuario_id = u.id AND e.principal "
                "ORDER BY u.creado_en, e.email")).all()
        return [{"id": str(f.usuario_id), "nombre": f.nombre or "", "email": f.email, "activo": True}
                for f in filas]

    def crear(self, datos: dict) -> dict:
        raise AltaSinInvitacion()


def _fecha(valor) -> date | None:
    try:
        return date.fromisoformat(str(valor or "")[:10])
    except ValueError:
        return None


def _para_catalogo(oferta: dict, idioma: str) -> dict:
    """A search result as catalogue columns. A value the schema rejects is left out."""
    modalidad = oferta.get("modalidad")
    return {
        "descripcion":       oferta.get("descripcion") or "",
        "ubicacion":         oferta.get("ubicacion") or None,
        "modalidad":         modalidad if modalidad in ("Remoto", "Hibrido", "Presencial") else None,
        "salario_publicado": oferta.get("salario") or None,
        "tipo_contrato":     oferta.get("tipo_contrato") or None,
        "idioma":            idioma if idioma in ("es", "en") else None,
        "fuente":            oferta.get("fuente") or None,
        "fecha_publicacion": _fecha(oferta.get("fecha_publicacion")),
    }


def _vectorizar(usuario_id, fila_id: str, oferta_id: str, nueva: bool) -> None:
    """Embed the catalogue text unless it is already stored (R19), then flag a near duplicate
    among HER offers (R10). Best effort: the offer is already saved."""
    try:
        with _transaccion() as c:
            catalogo = CatalogoOfertas(c)
            texto = encaje_semantico.texto_de_oferta(catalogo.leer(oferta_id))
            huella = vectores.huella(texto)
            guardada = catalogo.huella_de_vector(oferta_id, embeddings.MODELO)
        if guardada != huella:
            [vector] = embeddings.embeddings([texto])  # no connection held during the call
            with _transaccion() as c:
                CatalogoOfertas(c).guardar_vector(oferta_id, embeddings.MODELO, huella, vector)
        if nueva:
            with _transaccion() as c:
                RepositorioCandidaturas(c, usuario_id).marcar_si_duplicada(fila_id, oferta_id, embeddings.MODELO)
    except Exception as error:
        logger.warning("embedding an offer failed: %s", type(error).__name__)


class OfertasPostgres:
    campo_id = "id"
    etiqueta = "oferta"

    def crear_para_usuaria(self, usuaria: dict, oferta: dict, idioma: str) -> tuple[str | None, bool]:
        with _transaccion() as c:
            oferta_id, _ = CatalogoOfertas(c).obtener_o_crear(
                oferta.get("link"), oferta.get("empresa") or "", oferta.get("puesto") or "",
                **_para_catalogo(oferta, idioma))
            creada = RepositorioCandidaturas(c, usuaria["user_id"]).crear_fila(oferta_id)
        if creada is None:
            return None, False
        fila_id, nueva = creada
        _vectorizar(usuaria["user_id"], fila_id, oferta_id, nueva)
        return fila_id, nueva
