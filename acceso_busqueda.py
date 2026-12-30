"""What one account's job search may use. The daily run goes through every active account.

Owner accounts (BYOK_PROPIETARIAS, or exempt from the quota: CUOTA_EXENTAS) may run on the
server's keys. Everybody else ranks with her own Groq key, or without an LLM. Without the
`enviar_cv_a_ia` consent nobody's profile goes to an LLM.
"""
import logging
import os

import base_de_datos
import byok
import cuota
from repositorio import RepositorioDeUsuaria

logger = logging.getLogger(__name__)


def acceso_de_busqueda(usuario_id) -> dict:
    """The `buscar_ofertas_reales` arguments for this account. Fails closed: no server key."""
    try:
        with base_de_datos.motor().begin() as conexion:
            repo = RepositorioDeUsuaria(conexion, usuario_id)
            # Decided from the mailboxes of the account, never from an email in the request.
            propietaria = (cuota.es_usuaria_exenta(conexion, usuario_id, "")
                           or any(byok.es_propietaria(e) for e in repo.correos()))
            con_consentimiento = repo.tiene_consentimiento("enviar_cv_a_ia")
            propia = byok.resolver_clave_propia(repo, "groq")
    except Exception as error:
        logger.warning("search access check failed: %s", type(error).__name__)
        return {"api_key": None, "usar_serpapi": False}
    if not con_consentimiento:  # her profile is not sent to an LLM, whoever pays
        api_key = None
    elif propia is not None:
        api_key = propia["clave"]  # None when unreadable: never replaced by the server's
    else:
        api_key = os.getenv("GROQ_API_KEY") if propietaria else None
    return {"api_key": api_key, "usar_serpapi": propietaria}
