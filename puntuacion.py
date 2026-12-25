"""Batch semantic-fit score for the offers n8n created (ADR-011).

`puntuar_ofertas_core` is the Flask-independent core behind `POST /puntuar-ofertas`
(ADR-001: the route only delegates). For each active user of the live store (`fuente_datos`) it
scores her pending offers and writes the score and the warnings back to the same store.

Privacy (ADR-010): her profile text goes to Gemini only when she is exempt
(`cuota.es_exenta`). Anybody else is skipped BEFORE any text is built. Logs carry counts
and exception class names, never profile, offer or error text.

Never creates a Neon account. When a vector cannot be stored or compared the offer is still
scored and written, but duplicates are not looked for (`sin_vectores`).
"""
import logging

import requests

import cuota
import encaje_semantico
import fuente_datos
from usuarias import BaseDeDatosNoDisponible

logger = logging.getLogger(__name__)

ESCALA = 1000   # +25, -13... instead of 0.025, -0.013


def _puntuar_usuaria(puerto, usuaria: dict, balance: dict) -> None:
    try:
        ofertas = puerto.por_puntuar(usuaria)
    except (requests.RequestException, BaseDeDatosNoDisponible) as e:
        logger.warning("puntuar: listing offers failed (%s)", type(e).__name__)
        balance["errores"] += 1
        return
    if not ofertas:
        return

    texto_perfil = encaje_semantico.texto_de_perfil(usuaria)
    if not texto_perfil:
        balance["errores"] += len(ofertas)
        return
    anti = (usuaria.get("evitar") or "").strip() or None
    try:
        vs_perfil, v_ofertas = puerto.vectores([texto_perfil] + ([anti] if anti else []), ofertas)
    except Exception as e:  # Gemini, network or key: the batch of this user is lost, not the run
        logger.warning("puntuar: embeddings failed (%s)", type(e).__name__)
        balance["errores"] += len(ofertas)
        return
    v_perfil = vs_perfil[0]
    v_anti = vs_perfil[1] if anti else None

    for oferta, vector in zip(ofertas, v_ofertas):
        try:
            encaje = round(encaje_semantico.puntuar(v_perfil, v_anti, vector) * ESCALA)
            avisos = encaje_semantico.reglas_duras(oferta, usuaria)
            duplicada = puerto.es_duplicada(usuaria, oferta, vector)
            if duplicada is None:
                balance["sin_vectores"] += 1
            elif duplicada:
                avisos.append("posible_duplicada")
            puerto.escribir_encaje(usuaria, oferta["id"], encaje, avisos)
            balance["puntuadas"] += 1
        except Exception as e:  # one offer never stops the batch
            logger.warning("puntuar: one offer failed (%s)", type(e).__name__)
            balance["errores"] += 1


def puntuar_ofertas_core() -> dict:
    """Score every exempt active user's pending offers.

    Raises only when the user list itself cannot be read (`requests.RequestException` on Notion,
    `BaseDeDatosNoDisponible` on Postgres).
    `saltadas` counts users skipped because they are not exempt.
    """
    balance = {"puntuadas": 0, "saltadas": 0, "errores": 0, "sin_vectores": 0}
    fuente = fuente_datos.fuente()
    for usuaria in fuente.usuarias.para_puntuar():
        emails = usuaria.get("emails") or [usuaria.get("email", "")]
        if not any(cuota.es_exenta(e) for e in emails):
            balance["saltadas"] += 1
            continue
        _puntuar_usuaria(fuente.ofertas, usuaria, balance)
    return {"ok": True, **balance}
