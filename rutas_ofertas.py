"""Read API of the panel (migracion-notion-neon, F1-8a; R25, R8). FastAPI only (D10).

The wire format is the one the panel already maps (`RegistroLocal`, the contract of the local
bridge): camelCase, empty fields left out, state as stored. Every row comes from
`RepositorioCandidaturas`, bound to the user of the verified Google token.
"""
import logging
from datetime import date

from fastapi import Depends, FastAPI
from sqlalchemy.exc import SQLAlchemyError

import base_de_datos
from repositorio_candidaturas import RepositorioCandidaturas
from server import CVError

logger = logging.getLogger(__name__)

MODALIDADES = ("Remoto", "Hibrido", "Presencial")  # the CHECK of `ofertas.modalidad`

# panel field -> column
_CAMPOS = {
    "id": "id", "empresa": "empresa", "puesto": "puesto", "estado": "estado", "idioma": "idioma",
    "descripcion": "descripcion", "enlace": "url", "ubicacion": "ubicacion", "modalidad": "modalidad",
    "salario": "salario_publicado", "tipoContrato": "tipo_contrato", "fechaPublicacion": "fecha_publicacion",
    "nombreContacto": "contacto_nombre", "emailEmpresa": "contacto_email",
    "telefonoContacto": "contacto_telefono", "notas": "notas", "fase": "fase",
    "formatoTecnico": "formato_tecnico", "palabrasClave": "palabras_clave", "seguimiento": "seguimiento",
    "fechaEntrevista": "fecha_entrevista", "verificada": "verificada", "prep": "link_prep",
    "viaEnvio": "via_envio", "modoContratacion": "modo_contratacion", "fechaEnvio": "fecha_envio",
    "emailEnviado": "email_enviado", "cv": "cv", "cvUsado": "cv_usado", "carta": "carta",
    "avisoAutonoma": "aviso_autonoma", "creada": "creado_en",
}


def _registro(fila: dict) -> dict:
    """One row as the panel record. Her corrections win over the shared catalogue (D6), and the
    day it really reached the company wins over the application date."""
    datos = {**fila, **(fila.get("correcciones") or {})}
    datos["fecha_envio"] = datos.get("enviado_empresa") or datos.get("fecha_envio")
    registro = {}
    for campo, columna in _CAMPOS.items():
        valor = datos.get(columna)
        if valor not in (None, "", False):
            registro[campo] = valor.isoformat() if isinstance(valor, date) else valor
    return registro


def _eliminada(huella: dict) -> dict:
    copia = huella["copia"]
    # A row deleted here stores its columns; one imported from Notion is already a panel record.
    registro = _registro({**huella, **copia}) if "oferta_id" in copia else copia
    return {"cuando": huella["eliminada_en"].isoformat(), "registro": registro}


def registrar(app: FastAPI, autenticar) -> None:
    """Add the routes to `app` itself, like the rest of api.py: newer FastAPI versions do not
    list the routes of an included router in `app.routes`. `autenticar` is api.get_current_user."""

    def _leer(usuario_id, consulta):
        """Run `consulta(repository)` for this user, or a generic 503: never a guess."""
        if usuario_id is None or not base_de_datos.configurada():
            raise CVError(503, "servicio no disponible")
        try:
            with base_de_datos.transaccion() as conexion:
                return consulta(RepositorioCandidaturas(conexion, usuario_id))
        except (SQLAlchemyError, base_de_datos.ErrorDeBaseDeDatos) as error:
            logger.error("database error in the panel read API: %s", type(error).__name__)
            raise CVError(503, "servicio no disponible")

    @app.get("/candidaturas")
    def listar(user=Depends(autenticar)):
        return _leer(user[1], lambda repo: [_registro(f) for f in repo.listar()])

    @app.get("/candidaturas/eliminadas")
    def eliminadas(user=Depends(autenticar)):
        return _leer(user[1], lambda repo: [_eliminada(h) for h in repo.eliminadas()])

    @app.get("/opciones")
    def opciones(user=Depends(autenticar)):
        return _leer(user[1], lambda repo: {"modalidad": list(MODALIDADES), **repo.valores_usados()})
