"""POST /rag/preguntar: questions about the owner's CV, answered with citations.

Behind `@con_usuaria`. The rules live in `rag.preguntar_de_duena`, shared with FastAPI;
this module only translates HTTP. Nothing logs an email, a question or CV text.
"""
import logging

from flask import Blueprint, g, jsonify, request

import rag
from errores import CVError

logger = logging.getLogger(__name__)

IDIOMAS = ("es", "en")


def crear_blueprint(con_usuaria, buscar_usuario, resolver_master):
    """`buscar_usuario` and `resolver_master` arrive as callables so server.py stays the seam."""
    bp = Blueprint("rag", __name__)

    @bp.post("/rag/preguntar")
    @con_usuaria
    def preguntar():
        cuerpo = request.get_json(silent=True)
        if not isinstance(cuerpo, dict):
            return jsonify({"ok": False, "error": "datos no validos"}), 400
        pregunta, idioma, email = cuerpo.get("pregunta"), cuerpo.get("idioma", "es"), cuerpo.get("email", "")
        if not isinstance(pregunta, str) or not isinstance(email, str) or idioma not in IDIOMAS:
            return jsonify({"ok": False, "error": "datos no validos"}), 400
        try:
            return jsonify(rag.preguntar_de_duena(g.identidad, pregunta, idioma, email,
                                                  buscar_usuario, resolver_master))
        except CVError as e:
            return jsonify({"ok": False, "error": e.message}), e.status
        except Exception as e:
            logger.warning("rag: fallo inesperado: %s", type(e).__name__)
            return jsonify({"ok": False, "error": "servicio no disponible"}), 503

    return bp
