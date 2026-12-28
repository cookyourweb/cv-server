"""POST /extraccion without an upload: her own Drive master as the CV source (D37).

Only for an account that may link Drive (`cuota.es_exenta`, as `puede_enlazar_drive` in
GET /cuenta/ficha): the file is read with the OWNER's Google credentials, so a link left over on
any other account is ignored. The profile is looked up by the e-mail of her verified token,
never by anything in the request. Both apps use this module; neither logs more than the type
of a failure (no CV text, URL or file id, see privacidad).
"""
import logging

import cuota
from errores import CVError
from privacidad import registrar_fallo
from propuestas import PRESUPUESTO_DE_CV

logger = logging.getLogger(__name__)

_CAMPOS_DE_MASTER = ("cv_master_url", "cv_master_url_es", "cv_master_file_id")
_IDIOMAS = ("en", "es")  # the English master first


class MasterNoDisponible(Exception):
    """She may have a master, but it could not be read now."""


def perfil_con_master(usuario_id, email: str, buscar_usuario) -> dict | None:
    """Her profile when it names a Drive master she may use; None means "she has no CV".

    A CVError (the store is down: 503) goes through; any other failure is MasterNoDisponible.
    """
    if not cuota.es_exenta(email):
        return None
    try:
        perfil = buscar_usuario(email.strip().lower())
    except CVError:
        raise
    except Exception as error:
        registrar_fallo(logger, "profile lookup for the Drive master failed", error)
        raise MasterNoDisponible() from None
    # A Neon profile says whose it is: a mailbox that belongs to another account gives nothing.
    if not perfil or (perfil.get("user_id") and perfil["user_id"] != str(usuario_id)):
        return None
    return perfil if any((perfil.get(c) or "").strip() for c in _CAMPOS_DE_MASTER) else None


def leer_texto(perfil: dict, resolver_master) -> str:
    """The text of her master, cut to what the model will be sent, so the citations are checked
    against exactly that. Raises MasterNoDisponible when neither language gives any."""
    for idioma in _IDIOMAS:
        try:
            # No mailbox on purpose: the Neon masters were already looked up by user id.
            texto = resolver_master(perfil, idioma, "").texto
        except Exception as error:
            registrar_fallo(logger, "Drive master read failed", error)
            raise MasterNoDisponible() from None
        if texto.strip():
            return texto[:PRESUPUESTO_DE_CV]
    raise MasterNoDisponible()
