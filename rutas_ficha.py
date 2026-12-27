"""`/cuenta/ficha` (D35): the signed-in user reads and edits by hand what the copy brought from
Notion. Owner-only: the account comes from the token and from nowhere else.

`rol`, `stack`, `modalidad`, city and salary stay in `PUT /perfil`.
"""
import logging
import re
from urllib.parse import urlsplit

from fastapi import Body, Depends, FastAPI
from sqlalchemy.exc import SQLAlchemyError

import base_de_datos
import cuota
from errores import CVError
from repositorio import MAXIMO_EVITAR, RepositorioDeUsuaria

logger = logging.getLogger(__name__)

MAXIMO_EXCLUSIONES = 100
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
# wire field -> (column, maximum length)
_TEXTOS = {"nombre_cv": ("nombre_cv", 200), "email_cv": ("email_cv", 254), "telefono": ("telefono", 100),
           "linkedin": ("linkedin", 2000), "perfil": ("perfil_texto", 10000),
           "cv_master_url": ("cv_master_url", 2000), "cv_master_url_es": ("cv_master_url_es", 2000)}
_URLS = ("linkedin", "cv_master_url", "cv_master_url_es")
_CAMPOS = (*_TEXTOS, "evitar", "activo")
# The server reads these files with the OWNER's Google credentials, so only an owner account may
# name one (anyone may clear it). Everybody else uploads her master: POST /cv.
_ENLACES_A_DRIVE = ("cv_master_url", "cv_master_url_es")


def _es_url(valor: str) -> bool:
    try:
        partes = urlsplit(valor)
    except ValueError:
        return False
    return partes.scheme in ("http", "https") and bool(partes.netloc) and not any(c.isspace() for c in valor)


def _texto(campo: str, valor) -> str | None:
    """The value to store (trimmed; blank and null clear it), or a 400. Never echoes it."""
    if valor is None:
        return None
    maximo = _TEXTOS[campo][1]
    if not isinstance(valor, str) or "\x00" in valor or len(valor.strip()) > maximo:
        raise CVError(400, f"{campo}: tiene que ser un texto de hasta {maximo} caracteres")
    valor = valor.strip()
    if not valor:
        return None
    if campo in _URLS and not _es_url(valor):
        raise CVError(400, f"{campo}: tiene que ser una dirección http o https")
    if campo == "email_cv" and not _EMAIL.fullmatch(valor):
        raise CVError(400, f"{campo}: no parece un email")
    return valor


def _evitar(valor) -> str | None:
    """The list as `perfil.evitar` stores it: one comma-separated text (what the search and the
    score already read), so an item cannot hold a comma."""
    valido = (isinstance(valor, list) and len(valor) <= MAXIMO_EXCLUSIONES
              and all(isinstance(v, str) and v.strip() and "," not in v and "\x00" not in v for v in valor))
    unido = ", ".join(v.strip() for v in valor) if valido else ""
    if not valido or len(unido) > MAXIMO_EVITAR:
        raise CVError(400, f"evitar: tiene que ser una lista de hasta {MAXIMO_EXCLUSIONES} textos, sin comas "
                           f"ni vacíos, y {MAXIMO_EVITAR} caracteres en total")
    return unido or None


def _validar(cambios: dict) -> dict:
    """Wire field -> value to store."""
    if not cambios:
        raise CVError(400, "no hay cambios que guardar")
    if set(cambios) - set(_CAMPOS):
        raise CVError(400, "hay campos que no se pueden editar")
    limpios = {}
    for campo, valor in cambios.items():
        if campo == "evitar":
            limpios[campo] = _evitar(valor)
        elif campo == "activo":
            if not isinstance(valor, bool):
                raise CVError(400, "activo: tiene que ser verdadero o falso")
            limpios[campo] = valor
        else:
            limpios[campo] = _texto(campo, valor)
    return limpios


def _leer(repo: RepositorioDeUsuaria) -> dict:
    ficha = repo.obtener_ficha() or {}
    evitar = (repo.obtener_perfil() or {}).get("evitar") or ""
    return {**{campo: ficha.get(columna) for campo, (columna, _) in _TEXTOS.items()},
            "evitar": [v.strip() for v in evitar.split(",") if v.strip()],
            "activo": ficha.get("activo", True)}


def _guardar(repo: RepositorioDeUsuaria, cambios: dict) -> None:
    if "evitar" in cambios and not repo.guardar_evitar(cambios["evitar"]):
        raise CVError(404, "no tienes perfil de búsqueda todavía")
    columnas = {_TEXTOS.get(campo, (campo,))[0]: valor for campo, valor in cambios.items() if campo != "evitar"}
    if "cv_master_url" in columnas:
        columnas["cv_master_file_id"] = None  # it pointed at the previous file
    if columnas:
        repo.guardar_ficha(columnas)


def registrar(app: FastAPI, autenticar) -> None:
    """Add the routes to `app`. `autenticar` is api.get_current_user."""

    def _con_repo(usuario_id, consulta):
        if usuario_id is None or not base_de_datos.configurada():
            raise CVError(503, "servicio no disponible")
        try:
            with base_de_datos.transaccion() as conexion:
                repo = RepositorioDeUsuaria(conexion, usuario_id)
                if not repo.existe():
                    raise CVError(404, "no existe")
                return consulta(repo)
        except (SQLAlchemyError, base_de_datos.ErrorDeBaseDeDatos) as error:
            logger.error("database error in /cuenta/ficha: %s", type(error).__name__)
            raise CVError(503, "servicio no disponible")

    @app.get("/cuenta/ficha")
    def leer(user=Depends(autenticar)):
        return _con_repo(user[1], _leer)

    @app.patch("/cuenta/ficha")
    def editar(cambios: dict = Body(...), user=Depends(autenticar)):
        limpios = _validar(cambios)
        for campo in _ENLACES_A_DRIVE:
            if limpios.get(campo) and not cuota.es_exenta(user[0].email):
                raise CVError(400, f"{campo}: tu cuenta no puede enlazar ficheros de Drive; sube tu CV")
        _con_repo(user[1], lambda repo: _guardar(repo, limpios))
        return {"ok": True, "campos": sorted(limpios)}
