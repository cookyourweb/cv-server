"""Machine API for n8n (migracion-notion-neon, F1-6a; R20, R22, R36, R37, R39). FastAPI only (D10).

Every route needs the machine key. `{id_opaco}` is a row uuid or the Notion page id of an old
e-mail link: its owner is resolved first and everything else runs bound to her. n8n names an
action, never a state (`transiciones`).

TODO(F1-5a): the offer routes only work with `FUENTE_DATOS=postgres`. The Notion adapter
("read, then PATCH", Phase A) needs the port; until then they answer 501 rather than act on
the Postgres copy while Notion is the source of truth.
"""
import logging
import uuid

from fastapi import Depends, FastAPI
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text

import base_de_datos
import fuente_datos
import notion
import transiciones
from repositorio_candidaturas import RepositorioCandidaturas, motivo_de_no_envio
from rutas_ofertas import _registro as registro_del_panel
from server import CVError

logger = logging.getLogger(__name__)

NO_ENCONTRADA = "oferta no encontrada"


class CuerpoAccion(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a `estado` sent by the caller is rejected
    intento: str | None = None


def resolver_id_maquina(conexion, id_opaco: str) -> tuple[str, str]:
    """(owner, row) of an opaque id. Unknown, deleted and malformed ids give the same 404."""
    plano = notion.normalizar_id(id_opaco)  # a uuid without hyphens has the same shape
    fila = None
    if plano is not None:
        fila = conexion.execute(text(
            "SELECT usuario_id, oferta_usuaria_id AS fila_id, ambigua FROM ofertas_notion "
            "WHERE notion_page_id = :p"), {"p": plano}).first()
        if fila is None:
            fila = conexion.execute(text(
                "SELECT usuario_id, id AS fila_id, false AS ambigua FROM ofertas_usuaria "
                "WHERE id = CAST(:p AS uuid)"), {"p": str(uuid.UUID(plano))}).first()
    if fila is not None and fila.ambigua:
        raise CVError(409, "oferta ambigua", {"motivo": "ambigua"})
    if fila is None or fila.fila_id is None:  # NULL without `ambigua`: a tombstone (D21)
        raise CVError(404, NO_ENCONTRADA)
    return str(fila.usuario_id), str(fila.fila_id)


def _seguro(trabajo):
    """Run `trabajo`; anything unexpected is a generic 503, with no raw text (D17)."""
    try:
        return trabajo()
    except CVError:
        raise
    except Exception as error:
        logger.error("machine API failure: %s", type(error).__name__)
        raise CVError(503, "servicio no disponible")


def _con_oferta(id_opaco: str, trabajo):
    """`trabajo(repository_of_the_owner, row_id)` in one transaction."""
    def _en_postgres():
        if fuente_datos.actual() != "postgres":
            raise CVError(501, "no disponible con FUENTE_DATOS=notion")
        with base_de_datos.transaccion() as conexion:
            duena, fila_id = resolver_id_maquina(conexion, id_opaco)
            return trabajo(RepositorioCandidaturas(conexion, duena), fila_id)

    return _seguro(_en_postgres)


def registrar(app: FastAPI, requiere_clave) -> None:
    """Add the routes to `app` itself (as `rutas_ofertas`). `requiere_clave` is
    api.requiere_clave_maquina and goes on every route."""
    clave = [Depends(requiere_clave)]

    @app.get("/maquina/salud", dependencies=clave)
    def salud():
        """Touches the live store, so a broken secret shows the same day (R39, D16)."""
        fuente = _seguro(fuente_datos.actual)
        try:
            if fuente == "notion":
                notion.comprobar_ofertas()
            else:
                with base_de_datos.transaccion() as conexion:
                    conexion.execute(text("SELECT 1"))
        except Exception as error:
            logger.error("health check failed: %s", type(error).__name__)
            raise CVError(503, "servicio no disponible", {"fuente_datos": fuente})
        return {"ok": True, "fuente_datos": fuente}

    @app.get("/maquina/ofertas/{id_opaco}", dependencies=clave)
    def leer(id_opaco: str):
        """What the confirmation page shows. Never changes anything (R20)."""
        def _leer(repo, fila_id):
            fila = repo.detalle(fila_id)
            if fila is None:
                raise CVError(404, NO_ENCONTRADA)
            motivo = ("estado" if transiciones.destino("bloquear-envio", fila["estado"]) is None
                      else motivo_de_no_envio(fila))
            return {"oferta": registro_del_panel(fila), "puede_enviar": motivo is None, "motivo": motivo}

        return _con_oferta(id_opaco, _leer)

    @app.post("/maquina/ofertas/{id_opaco}/acciones/{accion}", dependencies=clave)
    def actuar(id_opaco: str, accion: str, cuerpo: CuerpoAccion | None = None):
        intento = cuerpo.intento if cuerpo else None
        if accion not in transiciones.ACCIONES:
            raise CVError(422, "accion no valida")
        if accion == "revertir-envio" and intento is None:
            raise CVError(422, "falta el intento")

        def _actuar(repo, fila_id):
            hecho = repo.aplicar_accion(fila_id, accion, intento=intento)
            if hecho is None:
                raise CVError(404, NO_ENCONTRADA)
            if not hecho["cambiado"]:
                raise CVError(409, "accion no permitida", hecho)
            respuesta = {"cambiado": True, "oferta": registro_del_panel(repo.detalle(fila_id))}
            if hecho["intento"]:
                respuesta["intento"] = hecho["intento"]
            return respuesta

        return _con_oferta(id_opaco, _actuar)
