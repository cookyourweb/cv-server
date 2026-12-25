"""Machine API for n8n (migracion-notion-neon, F1-6a; R20, R22, R36, R37, R39). FastAPI only (D10).

Every route needs the machine key. `{id_opaco}` is a row uuid or the Notion page id of an old
e-mail link: its owner is resolved first and everything else runs bound to her. n8n names an
action, never a state (`transiciones`).

The offer routes see only the port: Postgres rows, or Notion pages while it is the source
(`notion_acciones`, D26).
"""
import logging

from fastapi import Depends, FastAPI
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text

import base_de_datos
import fuente_datos
import notion
import transiciones
from repositorio_candidaturas import motivo_de_no_envio
from rutas_ofertas import _registro as registro_del_panel
from server import CVError

logger = logging.getLogger(__name__)


class CuerpoAccion(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a `estado` sent by the caller is rejected
    intento: str | None = None


def _seguro(trabajo):
    """Run `trabajo`; anything unexpected is a generic 503, with no raw text (D17)."""
    try:
        return trabajo()
    except CVError:
        raise
    except Exception as error:
        logger.error("machine API failure: %s", type(error).__name__)
        raise CVError(503, "servicio no disponible")


def _ofertas():
    return fuente_datos.fuente().ofertas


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
        def _leer():
            fila = _ofertas().detalle_maquina(id_opaco)
            motivo = ("estado" if transiciones.destino("bloquear-envio", fila["estado"]) is None
                      else motivo_de_no_envio(fila))
            return {"oferta": registro_del_panel(fila), "puede_enviar": motivo is None, "motivo": motivo}

        return _seguro(_leer)

    @app.post("/maquina/ofertas/{id_opaco}/acciones/{accion}", dependencies=clave)
    def actuar(id_opaco: str, accion: str, cuerpo: CuerpoAccion | None = None):
        intento = cuerpo.intento if cuerpo else None
        if accion not in transiciones.ACCIONES:
            raise CVError(422, "accion no valida")
        if accion == "revertir-envio" and intento is None:
            raise CVError(422, "falta el intento")

        def _actuar():
            hecho = _ofertas().aplicar_accion(id_opaco, accion, intento)
            if not hecho["cambiado"]:
                raise CVError(409, "accion no permitida", hecho)
            respuesta = {"cambiado": True, "oferta": registro_del_panel(hecho["fila"])}
            if hecho["intento"]:
                respuesta["intento"] = hecho["intento"]
            return respuesta

        return _seguro(_actuar)
