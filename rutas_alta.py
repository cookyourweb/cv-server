"""Owner-scoped routes of the sign-up flow: /perfil, /consentimientos, /cv, /extraccion, /interes and /cuenta.

Every route runs behind `@con_usuaria`, which resolves the caller to `g.usuario_id`;
the data comes only from `RepositorioDeUsuaria(conexion, g.usuario_id)`, so there is no
path or body field that names another user (REQ-1.4). The wire format is the panel's:
snake_case fields, 404 when there is no profile, 201 for a recorded consent.

Without DATABASE_URL (production until the database exists) every route answers a
generic 503; `/yo` and `/health` do not depend on it. Errors never carry submitted
values, driver messages or connection details.
"""
from typing import Literal
import logging
from functools import wraps

from flask import Blueprint, g, jsonify, request
from pydantic import BaseModel, ConfigDict, StrictBool, ValidationError, field_validator
from sqlalchemy.exc import SQLAlchemyError

import base_de_datos
import cv_de_drive
import extraccion
import llm
import privacidad
import propuestas
from cifrado import ErrorDeCifrado, cifrar, descifrar
from errores import CVError
from lectura_cv import LIMITE_BYTES, ErrorDeLectura, leer_cv
from repositorio import (TIPOS_DE_CONSENTIMIENTO, ConsentimientoEntrada, InteresEntrada, PerfilEntrada,
                         RepositorioDeUsuaria)

logger = logging.getLogger(__name__)

_NO_ENCONTRADO = ({"ok": False, "error": "no encontrado"}, 404)
_NO_DISPONIBLE = ({"ok": False, "error": "servicio no disponible"}, 503)
_SIN_CONSENTIMIENTO = ({"ok": False, "error": "consentimiento necesario"}, 403)

# How a CV that cannot be used is reported: (status, fixed message). The panel maps the
# status (413 size, 415 type, 422 unreadable); `motivo` lets it tell a scan from a corrupt file.
_RECHAZOS_DE_CV = {
    "tamano": (413, "archivo demasiado grande"),
    "tipo": (415, "tipo de archivo no admitido"),
    "ilegible": (422, "no se pudo leer el archivo"),
    "largo": (422, "el archivo es demasiado largo"),
    "sin_texto": (422, "el archivo no tiene texto"),
}
IDIOMAS = ("es", "en")


def _rechazo_de_cv(motivo: str):
    estado, mensaje = _RECHAZOS_DE_CV[motivo]
    return _respuesta(({"ok": False, "error": mensaje, "motivo": motivo}, estado))


def _respuesta(cuerpo_y_estado):
    cuerpo, estado = cuerpo_y_estado
    return jsonify(cuerpo), estado


def _con_repositorio(vista):
    """Open one transaction for the request and hand the view an owner-scoped repository."""
    @wraps(vista)
    def envuelta(*args, **kwargs):
        if g.usuario_id is None or not base_de_datos.configurada():
            return _respuesta(_NO_DISPONIBLE)
        try:
            with base_de_datos.transaccion() as conexion:
                return vista(RepositorioDeUsuaria(conexion, g.usuario_id), *args, **kwargs)
        except (SQLAlchemyError, base_de_datos.ErrorDeBaseDeDatos) as error:
            logger.error("database error in %s: %s", request.endpoint, type(error).__name__)
            return _respuesta(_NO_DISPONIBLE)
    return envuelta


def _leer(modelo: type[BaseModel]):
    """The validated body, or a 422 response. Reports field names, never values."""
    cuerpo = request.get_json(silent=True)
    if not isinstance(cuerpo, dict):
        return None, _respuesta(({"ok": False, "error": "datos no validos", "campos": []}, 422))
    try:
        return modelo(**cuerpo), None
    except ValidationError as error:
        campos = sorted({str(e["loc"][0]) for e in error.errors()
                         if e["loc"] and str(e["loc"][0]) in modelo.model_fields})
        return None, _respuesta(({"ok": False, "error": "datos no validos", "campos": campos}, 422))


class AjusteDeExtraccion(BaseModel):
    """Body of PUT /ajustes/extraccion."""

    model_config = ConfigDict(extra="forbid")

    activa: StrictBool


def _manual(motivo: str):
    return jsonify({"estado": "manual", "motivo": motivo}), 200


def _coste_de(respuesta, modelo: str, reserva):
    """(cost, tokens in, tokens out) of an answered call: the reported usage at list prices,
    or the reservation's estimate when the provider did not report usage (never a made-up zero)."""
    if respuesta.tokens_entrada is None or respuesta.tokens_salida is None:
        return reserva.estimado_eur, None, None
    coste = extraccion.coste_real_eur(respuesta.tokens_entrada, respuesta.tokens_salida,
                                      primario=respuesta.modelo == modelo)
    return coste, respuesta.tokens_entrada, respuesta.tokens_salida


def _extraer(usuario_id, email, buscar_usuario, resolver_master):
    """The extraction, step by step. No database transaction is open while the model is called."""
    with base_de_datos.transaccion() as conexion:
        # The kill switch answers first of all: a switched-off extraction asks nothing of her
        # (no consent, no CV). `reservar_en` asks again under the lock, with the same function.
        if extraccion.desactivada(conexion):
            return _manual("desactivada")
        repo = RepositorioDeUsuaria(conexion, usuario_id)
        if not repo.tiene_consentimiento("enviar_cv_a_ia"):
            return _respuesta(_SIN_CONSENTIMIENTO)
        guardado = repo.cv_mas_reciente()
    try:
        perfil = None
        if guardado is None:  # no upload: her own Drive master, if her account may link Drive (D37)
            perfil = cv_de_drive.perfil_con_master(usuario_id, email, buscar_usuario)
            if perfil is None:
                return _respuesta(_NO_ENCONTRADO)

        # Fail closed: without the dedicated sign-up key the extraction is unavailable, before any
        # reservation or provider call (the general CLAUDE_API_KEY never stands in for it).
        if not llm.clave_de_extraccion_configurada():
            return _manual("indisponible")

        # Drive is read before reserving: a failed read writes nothing in the ledger.
        texto = None if perfil is None else cv_de_drive.leer_texto(perfil, resolver_master)
    except cv_de_drive.MasterNoDisponible:
        return _manual("cv_no_disponible")

    # The model id comes from the server's configuration only, never from the request.
    modelo = llm.CV_MODEL
    caracteres = guardado.caracteres if texto is None else len(texto)
    reserva = extraccion.reservar(usuario_id, propuestas.largo_del_prompt(caracteres), modelo=modelo)
    if isinstance(reserva, extraccion.Rechazo):
        return _manual(reserva.motivo)

    # From here the reservation is always closed: completed with its cost, or failed.
    cerrada = False
    try:
        if guardado is not None:
            try:
                texto = descifrar(guardado.clave_version, guardado.nonce, guardado.cifrado, usuario_id,
                                  guardado.idioma)
            except ErrorDeCifrado as error:
                privacidad.registrar_fallo(logger, "cv decryption unavailable", error)
                return _respuesta(_NO_DISPONIBLE)
        try:
            # Claude then Groq only: the chain the consent text names (never the general cascade).
            respuesta = llm.call_llm_extraccion(propuestas.construir_prompt(texto), model=modelo)
        except Exception as error:  # the whole chain failed: she keeps her attempt (ADR-004 amendment)
            privacidad.registrar_fallo(logger, "extraction provider chain failed", error)
            return _manual("proveedor")
        coste, tokens_entrada, tokens_salida = _coste_de(respuesta, modelo, reserva)
        extraccion.marcar_completada(reserva.id, coste, tokens_entrada, tokens_salida)
        cerrada = True
        encontradas = propuestas.validar(respuesta.contenido, texto)
    finally:
        if not cerrada:
            extraccion.marcar_fallida(reserva.id)
    if not encontradas:
        return _manual("indisponible")
    fuente = "drive" if guardado is None else "subido"
    return jsonify({"estado": "propuesta", "propuestas": encontradas, "fuente": fuente}), 200


def crear_blueprint(con_usuaria, requiere_clave_maquina, buscar_usuario, resolver_master) -> Blueprint:
    """Build the blueprint around the app's `@con_usuaria` (user routes) and
    `@requiere_clave_maquina` (the one machine route) decorators. `buscar_usuario` and
    `resolver_master` are `server.perfil_de` and `server._resolver_master` (the Drive master)."""
    alta = Blueprint("alta", __name__)

    @alta.get("/perfil")
    @con_usuaria
    @_con_repositorio
    def leer_perfil(repo):
        perfil = repo.obtener_perfil()
        return _respuesta(_NO_ENCONTRADO) if perfil is None else (jsonify(perfil), 200)

    @alta.put("/perfil")
    @con_usuaria
    @_con_repositorio
    def guardar_perfil(repo):
        perfil, error = _leer(PerfilEntrada)
        if error:
            return error
        repo.guardar_perfil(perfil)
        return jsonify(repo.obtener_perfil()), 200

    @alta.post("/consentimientos")
    @con_usuaria
    @_con_repositorio
    def registrar_consentimiento(repo):
        consentimiento, error = _leer(ConsentimientoEntrada)
        if error:
            return error
        repo.registrar_consentimiento(consentimiento.tipo, consentimiento.version)
        return jsonify({"tipo": consentimiento.tipo, "version": consentimiento.version}), 201

    @alta.delete("/consentimientos/<tipo>")
    @con_usuaria
    @_con_repositorio
    def revocar_consentimiento(repo, tipo):
        """Withdraw a consent. 204 also when it was already revoked or never given (idempotent)."""
        if tipo not in TIPOS_DE_CONSENTIMIENTO:
            return _respuesta(({"ok": False, "error": "datos no validos", "campos": ["tipo"]}, 422))
        repo.revocar_consentimiento(tipo)
        return "", 204

    @alta.post("/interes")
    @con_usuaria
    @_con_repositorio
    def registrar_interes(repo):
        """Lead of the "tell me if there are packs / access through my academy" button (ADR-010)."""
        interes, error = _leer(InteresEntrada)
        if error:
            return error
        organizacion = repo.registrar_interes(interes.tipo, interes.organizacion)
        return jsonify({"tipo": interes.tipo, "organizacion": organizacion}), 201

    @alta.errorhandler(413)
    def peticion_demasiado_grande(_error):
        # Flask refuses the body (MAX_CONTENT_LENGTH) before the upload is read.
        return _rechazo_de_cv("tamano")

    @alta.post("/cv")
    @con_usuaria
    @_con_repositorio
    def subir_cv(repo):
        # Consent first: a CV of someone who has not agreed to store it is not even parsed.
        if not repo.tiene_consentimiento("almacenar_cv"):
            return _respuesta(_SIN_CONSENTIMIENTO)
        archivo = request.files.get("archivo")
        if archivo is None:
            return _respuesta(({"ok": False, "error": "falta el archivo"}, 422))
        try:
            leido = leer_cv(archivo.read(LIMITE_BYTES + 1))
        except ErrorDeLectura as error:
            return _rechazo_de_cv(error.codigo)
        try:
            version, nonce, protegido = cifrar(leido.texto, g.usuario_id, leido.idioma)
        except ErrorDeCifrado as error:
            privacidad.registrar_fallo(logger, "cv encryption unavailable", error)
            return _respuesta(_NO_DISPONIBLE)
        # Only the encrypted text is stored; the uploaded file itself is dropped here (REQ-3.4).
        repo.guardar_cv(leido.idioma, leido.formato, version, nonce, protegido, leido.caracteres)
        return jsonify({"idioma": leido.idioma, "formato": leido.formato, "caracteres": leido.caracteres}), 201

    @alta.get("/cv")
    @con_usuaria
    @_con_repositorio
    def listar_cvs(repo):
        return jsonify(repo.listar_cvs()), 200

    @alta.delete("/cv/<idioma>")
    @con_usuaria
    @_con_repositorio
    def borrar_cv(repo, idioma):
        return ("", 204) if idioma in IDIOMAS and repo.borrar_cv(idioma) else _respuesta(_NO_ENCONTRADO)

    @alta.put("/ajustes/extraccion")
    @requiere_clave_maquina
    def fijar_extraccion():
        """Kill switch of the owner-paid extraction: flips the `ajustes` row, no redeploy."""
        if not base_de_datos.configurada():
            return _respuesta(_NO_DISPONIBLE)
        ajuste, error = _leer(AjusteDeExtraccion)
        if error:
            return error
        try:
            with base_de_datos.transaccion() as conexion:
                extraccion.fijar_interruptor(conexion, ajuste.activa)
        except (SQLAlchemyError, base_de_datos.ErrorDeBaseDeDatos) as error:
            privacidad.registrar_fallo(logger, "database error setting the extraction switch", error)
            return _respuesta(_NO_DISPONIBLE)
        return jsonify({"activa": ajuste.activa}), 200

    @alta.post("/extraccion")
    @con_usuaria
    def extraer_perfil():
        """Owner-paid extraction of profile proposals from her stored CV or Drive master (spec section 4).

        The body is ignored on purpose: nothing in the request chooses the model, the CV or the limits.
        """
        if g.usuario_id is None or not base_de_datos.configurada():
            return _respuesta(_NO_DISPONIBLE)
        try:
            return _extraer(g.usuario_id, g.identidad.email, buscar_usuario, resolver_master)
        except CVError as error:
            return _respuesta(({"ok": False, "error": error.message}, error.status))
        except (SQLAlchemyError, base_de_datos.ErrorDeBaseDeDatos) as error:
            privacidad.registrar_fallo(logger, "database error in the extraction", error)
            return _respuesta(_NO_DISPONIBLE)

    class ClaveApiEntrada(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)

        proveedor: Literal["anthropic", "groq"] = "anthropic"
        api_key: str

        @field_validator("api_key")
        @classmethod
        def _validar_key(cls, value: str) -> str:
            if not value or not value.strip() or len(value.strip()) < 10:
                raise ValueError("API key no válida")
            return value.strip()

    @alta.get("/clave-api")
    @con_usuaria
    @_con_repositorio
    def estado_clave_api(repo):
        proveedor = request.args.get("proveedor", "anthropic")
        if proveedor not in {"anthropic", "groq"}:
            return _respuesta(({"ok": False, "error": "proveedor no válido"}, 422))
        return jsonify({
            "proveedor": proveedor,
            "configurada": repo.tiene_clave_api(proveedor),
            "trial_restante": repo.trial_restante(),
        }), 200

    @alta.put("/clave-api")
    @con_usuaria
    @_con_repositorio
    def guardar_clave_api(repo):
        entrada, error = _leer(ClaveApiEntrada)
        if error:
            return error
        try:
            repo.guardar_clave_api(entrada.proveedor, entrada.api_key)
        except (ValueError, Exception):
            logger.error("error guardando API key BYOK")
            return _respuesta(({"ok": False, "error": "no se pudo guardar la clave"}, 422))
        return jsonify({"configurada": True, "proveedor": entrada.proveedor}), 200

    @alta.delete("/clave-api/<proveedor>")
    @con_usuaria
    @_con_repositorio
    def borrar_clave_api(repo, proveedor):
        if proveedor not in {"anthropic", "groq"}:
            return _respuesta(({"ok": False, "error": "proveedor no válido"}, 422))
        repo.borrar_clave_api(proveedor)
        return jsonify({"ok": True}), 200

    @alta.delete("/cuenta")
    @con_usuaria
    @_con_repositorio
    def borrar_cuenta(repo):
        # One transaction (opened by _con_repositorio): it commits only if every step
        # succeeded, so a failure midway leaves the account exactly as it was (REQ-2.3).
        return ("", 204) if repo.borrar_cuenta() else _respuesta(_NO_ENCONTRADO)

    return alta
