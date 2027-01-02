"""API of the panel (migracion-notion-neon, F1-8a read, F1-8b/c write; R25, R8, R36). FastAPI only (D10).

The wire format is the one the panel already maps (`RegistroLocal`, the contract of the local
bridge): camelCase, empty fields left out, state as stored. Every row comes from
`RepositorioCandidaturas`, bound to the user of the verified Google token.

Edits: her own fields go to their columns, catalogue fields to `correcciones` (D6, the shared
offer is never touched). The state moves through `transiciones` (R36) or is set by hand, which
only records it (F1-8c, D33). Every state change from here is kept in the row for the undo.
What the system fills in by itself she can edit too; what she types is never undone (D34).
"""
import logging
import re
from datetime import date, datetime, timezone

from fastapi import Body, Depends, FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

import base_de_datos
from cvserver.dominio import transiciones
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
    "avisoAutonoma": "aviso_autonoma", "creada": "creado_en", "encaje": "encaje", "avisos": "avisos",
    "fuente": "fuente",
}


# Where each editable panel field is written; the column names are the ones of `_CAMPOS`.
_PROPIAS = ("notas", "fase", "seguimiento", "fechaEntrevista", "formatoTecnico", "palabrasClave",
            "verificada", "prep", "encaje", "avisos")  # her row in `ofertas_usuaria`
_CORRECCIONES = ("empresa", "puesto", "enlace", "modalidad", "ubicacion", "salario", "fechaPublicacion",
                 "tipoContrato", "descripcion", "nombreContacto", "emailEmpresa", "telefonoContacto", "idioma", "fuente")
_CANDIDATURA = ("viaEnvio", "modoContratacion", "emailEnviado", "fechaEnvio")
_DOCUMENTOS = {"cv": ("cv", "link_drive"), "cvUsado": ("cv", "nombre"), "carta": ("carta", "texto"),
               "avisoAutonoma": ("carta", "aviso_autonoma")}
_EDITABLES = {*_PROPIAS, *_CORRECCIONES, *_CANDIDATURA, *_DOCUMENTOS, "estado"}
# The panel may only run these: the send lock belongs to n8n, which really sends (D15).
_ACCIONES_DEL_PANEL = ("aprobar", "descartar")
# Kept inside `correcciones` (no migration): [{"de", "a", "cuando", "puso", "deshecho"?}]
_HISTORIAL = "_historial_estado"
# Also inside `correcciones`: the send date she typed. It is shown over the send event, which is
# never rewritten; null means "back to the automatic one".
_FECHA_ENVIO_SUYA = "_fecha_envio"

_CASILLAS = ("verificada", "avisoAutonoma")
_FECHAS = ("seguimiento", "fechaEntrevista", "fechaPublicacion", "fechaEnvio")
_EMAILS = ("emailEmpresa", "emailEnviado")
_ENLACES = ("enlace", "cv", "prep")
_FECHA = re.compile(r"\d{4}-\d{2}-\d{2}")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
MAXIMO_TEXTO = 20_000
MAXIMO_IDS = 500
MAXIMO_ENCAJE = 2000  # a score is a difference of two cosines times 1000 (`puntuacion.ESCALA`)
MAXIMO_AVISOS, MAXIMO_AVISO = 50, 200
IDIOMAS = ("es", "en")  # the CHECK of `ofertas.idioma`


class CuerpoIds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[str] = Field(min_length=1, max_length=MAXIMO_IDS)


def _valor(campo: str, valor):
    """The value to store (text already trimmed), or a 400. Never echoes what was sent."""
    if campo == "encaje":
        if valor is None or (type(valor) is int and abs(valor) <= MAXIMO_ENCAJE):
            return valor
        raise CVError(400, f"{campo}: tiene que ser un número entero entre -{MAXIMO_ENCAJE} y {MAXIMO_ENCAJE}")
    if campo == "avisos":
        return _avisos(valor)
    if valor is None and campo in _FECHAS:
        return ""
    if campo in _CASILLAS:
        if isinstance(valor, bool):
            return valor
        raise CVError(400, f"{campo}: tiene que ser verdadero o falso")
    if not isinstance(valor, str) or len(valor) > MAXIMO_TEXTO:
        raise CVError(400, f"{campo}: tiene que ser un texto de hasta {MAXIMO_TEXTO} caracteres")
    texto = valor.strip()
    if campo == "modalidad" and texto == "Sin confirmar":  # the panel's name for no modality
        return ""
    if not texto:
        if campo in ("empresa", "estado"):
            raise CVError(400, f"{campo}: no puede quedar vacío")
        return ""
    if campo in _FECHAS:
        try:
            if _FECHA.fullmatch(texto):
                return date.fromisoformat(texto).isoformat()
        except ValueError:
            pass
        raise CVError(400, f"{campo}: la fecha va como AAAA-MM-DD")
    if campo in _EMAILS and not _EMAIL.fullmatch(texto):
        raise CVError(400, f"{campo}: no parece un email")
    if campo in _ENLACES and not texto.startswith(("https://", "http://")):
        raise CVError(400, f"{campo}: tiene que empezar por https://")
    if campo == "idioma" and texto not in IDIOMAS:
        raise CVError(400, f"{campo}: tiene que ser es o en")
    if campo == "modalidad" and texto not in MODALIDADES:
        raise CVError(400, f"{campo}: no es una modalidad")
    return texto


def _avisos(valor) -> list[str]:
    """The whole list of warnings she keeps, trimmed and without repeats. null empties it."""
    avisos = [] if valor is None else valor
    if (isinstance(avisos, list) and len(avisos) <= MAXIMO_AVISOS
            and all(isinstance(a, str) and a.strip() and len(a) <= MAXIMO_AVISO for a in avisos)):
        return list(dict.fromkeys(a.strip() for a in avisos))
    raise CVError(400, f"avisos: tiene que ser una lista de hasta {MAXIMO_AVISOS} textos")


def _validar(cambios: dict) -> dict:
    if not cambios:
        raise CVError(400, "no hay cambios que guardar")
    if not set(cambios) <= _EDITABLES:
        raise CVError(400, "hay campos que no se pueden editar")
    return {campo: _valor(campo, valor) for campo, valor in cambios.items()}


def _no_reabrir(fila: dict, pedido: str, enviada: bool) -> None:
    """What already reached the company does not go back to a state it can be sent from."""
    if enviada and pedido in transiciones.ESTADOS_SIN_ENVIAR:
        raise CVError(409, "ya llegó a la empresa: no vuelve a un estado desde el que se pueda enviar",
                      {"estado_actual": fila["estado"]})


def _cambiar_estado(repo: RepositorioCandidaturas, fila: dict, pedido: str) -> None:
    """A panel action when one leads there; otherwise a manual change, or a 409."""
    de = fila["estado"]
    accion = next((a for a in _ACCIONES_DEL_PANEL if transiciones.destino(a, de) == pedido), None)
    puso = {}
    if accion:
        repo.aplicar_accion(fila["id"], accion)
    elif pedido in transiciones.ESTADOS_MANUALES:
        _no_reabrir(fila, pedido, de == "Enviado a empresa" or fila["enviado_empresa"] is not None)
        puso = repo.marcar_estado(fila, pedido)
    else:
        raise CVError(409, "ese cambio de estado no se puede hacer desde el panel", {"estado_actual": de})
    cambio = {"de": de, "a": pedido, "cuando": datetime.now(timezone.utc).isoformat(), "puso": puso}
    repo.corregir(fila["id"], {_HISTORIAL: [*fila["correcciones"].get(_HISTORIAL, []), cambio]})


def _deshacer(repo: RepositorioCandidaturas, fila_id: str) -> str:
    """Back to the state before the last change not yet undone."""
    fila = repo.detalle(fila_id, bloquear=True)
    if fila is None:
        raise CVError(404, "no existe")
    historial = fila["correcciones"].get(_HISTORIAL, [])
    cambio = next((c for c in reversed(historial) if not c.get("deshecho")), None)
    if cambio is None or cambio["a"] != fila["estado"]:
        raise CVError(409, "no hay ningún cambio de estado que deshacer", {"estado_actual": fila["estado"]})
    # The send the change itself added does not count: the undo removes it.
    _no_reabrir(fila, cambio["de"], repo.enviada_salvo(fila["id"], cambio["puso"].get("enviado_empresa")))
    repo.devolver_estado(fila["id"], cambio["de"], cambio["puso"])
    cambio["deshecho"] = True
    repo.corregir(fila["id"], {_HISTORIAL: historial})
    return cambio["de"]


def _hacer_suya(repo: RepositorioCandidaturas, fila_id: str, columna: str) -> None:
    """A date she types is hers, also when it matches the one a change filled: no undo removes it.
    Every column `marcar_estado` fills and she can edit goes through here."""
    historial = repo.detalle(fila_id)["correcciones"].get(_HISTORIAL, [])
    if any([c["puso"].pop(columna, None) for c in historial]):
        repo.corregir(fila_id, {_HISTORIAL: historial})


def _guardar(repo: RepositorioCandidaturas, fila_id: str, cambios: dict) -> None:
    fila = repo.detalle(fila_id, bloquear=True)  # hers, and locked until the transaction ends
    if fila is None:
        raise CVError(404, "no existe")
    if cambios.get("estado") not in (None, fila["estado"]):
        _cambiar_estado(repo, fila, cambios["estado"])  # first: a 409 writes nothing
    tal_cual = (*_CASILLAS, "encaje", "avisos")  # 0 and [] are values, not "empty"
    propias = {_CAMPOS[c]: (v if c in tal_cual else v or None) for c, v in cambios.items() if c in _PROPIAS}
    if propias:
        repo.editar(fila_id, **propias)
    if "fecha_entrevista" in propias:  # after the state change, which may have just filled it
        _hacer_suya(repo, fila_id, "fecha_entrevista")
    # An empty correction stays as "": it hides the catalogue value instead of bringing it back.
    repo.corregir(fila_id, {_CAMPOS[c]: v for c, v in cambios.items() if c in _CORRECCIONES})
    candidatura = {_CAMPOS[c]: v or None for c, v in cambios.items() if c in _CANDIDATURA}
    documentos: dict = {}
    for campo, (tipo, columna) in _DOCUMENTOS.items():
        if campo in cambios:
            valor = cambios[campo]
            documentos.setdefault(tipo, {})[columna] = valor if campo in _CASILLAS else valor or None
    if candidatura or documentos:
        candidatura_id = repo.registrar_candidatura(fila_id, **candidatura)
        for tipo, columnas in documentos.items():
            repo.editar_documento(candidatura_id, tipo, **columnas)
    if "fecha_envio" in candidatura:
        repo.corregir(fila_id, {_FECHA_ENVIO_SUYA: candidatura["fecha_envio"]})
        _hacer_suya(repo, fila_id, "fecha_envio")


def _eliminar(repo: RepositorioCandidaturas, fila_id: str) -> bool:
    return repo.eliminar(fila_id)


def _restaurar(repo: RepositorioCandidaturas, fila_id: str) -> bool:
    huella = repo.huella_de(fila_id)
    return huella is not None and repo.restaurar(huella) is not None


def _registro(fila: dict) -> dict:
    """One row as the panel record. Her corrections win over the shared catalogue (D6). The send
    date is the one she typed, else the day it really reached the company, else the application's."""
    datos = {**fila, **(fila.get("correcciones") or {})}
    datos["fecha_envio"] = (datos.get(_FECHA_ENVIO_SUYA) or datos.get("enviado_empresa")
                            or datos.get("fecha_envio"))
    registro = {}
    for campo, columna in _CAMPOS.items():
        valor = datos.get(columna)
        if valor is not None and valor is not False and valor != "" and valor != []:  # 0 is a score
            registro[campo] = valor.isoformat() if isinstance(valor, date) else valor
    return registro


def _colgado(copia: dict) -> dict:
    """What hung from a deleted row, with the column names of `listar`."""
    datos = {}
    for candidatura in copia.get("_candidaturas", []):
        datos.update({k: candidatura[k] for k in ("via_envio", "modo_contratacion", "fecha_envio", "email_enviado")})
    for documento in copia.get("_documentos", []):
        if documento["tipo"] == "cv":
            datos.update(cv=documento["link_drive"], cv_usado=documento["nombre"])
        else:
            datos.update(carta=documento["texto"], aviso_autonoma=documento["aviso_autonoma"])
    enviado = [e["fecha"] for e in copia.get("_eventos", []) if e["tipo"] == "enviado_empresa"]
    return {**datos, "enviado_empresa": max(enviado, default=None)}


def _eliminada(huella: dict) -> dict:
    copia = huella["copia"]
    # A row deleted here stores its columns; one imported from Notion is already a panel record.
    registro = _registro({**huella, **copia, **_colgado(copia)}) if "oferta_id" in copia else copia
    if registro.get("creada"):  # jsonb text ("….28595+00:00"): write it like a live row does
        registro = {**registro, "creada": datetime.fromisoformat(registro["creada"]).isoformat()}
    return {"cuando": huella["eliminada_en"].isoformat(), "registro": registro}


def registrar(app: FastAPI, autenticar) -> None:
    """Add the routes to `app` itself, like the rest of api.py: newer FastAPI versions do not
    list the routes of an included router in `app.routes`. `autenticar` is api.get_current_user."""

    def _con_repo(usuario_id, consulta):
        """Run `consulta(repository)` for this user, or a generic 503: never a guess."""
        if usuario_id is None or not base_de_datos.configurada():
            raise CVError(503, "servicio no disponible")
        try:
            with base_de_datos.transaccion() as conexion:
                return consulta(RepositorioCandidaturas(conexion, usuario_id))
        except (SQLAlchemyError, base_de_datos.ErrorDeBaseDeDatos) as error:
            logger.error("database error in the panel API: %s", type(error).__name__)
            raise CVError(503, "servicio no disponible")

    @app.get("/candidaturas")
    def listar(user=Depends(autenticar)):
        return _con_repo(user[1], lambda repo: [_registro(f) for f in repo.listar()])

    @app.get("/candidaturas/eliminadas")
    def eliminadas(user=Depends(autenticar)):
        return _con_repo(user[1], lambda repo: [_eliminada(h) for h in repo.eliminadas()])

    @app.get("/opciones")
    def opciones(user=Depends(autenticar)):
        return _con_repo(user[1], lambda repo: {"modalidad": list(MODALIDADES), **repo.valores_usados()})

    @app.patch("/candidaturas/{fila_id}")
    def editar(fila_id: str, cambios: dict = Body(...), user=Depends(autenticar)):
        limpios = _validar(cambios)
        _con_repo(user[1], lambda repo: _guardar(repo, fila_id, limpios))
        return {"ok": True, "campos": sorted(limpios)}

    @app.post("/candidaturas/{fila_id}/deshacer-estado")
    def deshacer_estado(fila_id: str, user=Depends(autenticar)):
        return {"ok": True, "estado": _con_repo(user[1], lambda repo: _deshacer(repo, fila_id))}

    def _en_lote(usuario_id, ids: list[str], accion) -> JSONResponse:
        """`accion` on each id: 200 all done, 207 some, 404 none. Someone else's id and a missing
        one are reported alike."""
        def _todas(repo):
            return {i: accion(repo, i) for i in dict.fromkeys(ids)}

        resultados = _con_repo(usuario_id, _todas)
        hechas = [i for i, hecha in resultados.items() if hecha]
        if not hechas:
            raise CVError(404, "no existe")
        fallidas = [{"id": i, "error": 404} for i, hecha in resultados.items() if not hecha]
        return JSONResponse({"hechas": hechas, "fallidas": fallidas}, status_code=207 if fallidas else 200)

    @app.post("/candidaturas/eliminar")
    def eliminar(cuerpo: CuerpoIds, user=Depends(autenticar)):
        return _en_lote(user[1], cuerpo.ids, _eliminar)

    @app.post("/candidaturas/restaurar")
    def restaurar(cuerpo: CuerpoIds, user=Depends(autenticar)):
        return _en_lote(user[1], cuerpo.ids, _restaurar)
