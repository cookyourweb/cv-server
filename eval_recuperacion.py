"""Retrieval eval for the RAG over the CV: does the search bring back the right fragment?

The answer an LLM writes can only be as good as the fragments it is given, so this measures
the step before it, with the standard retrieval metrics:

- hit@1: the first fragment is the right one.
- recall@k: the right fragment is among the k that reach the LLM (rag.TOP_K).
- MRR (mean reciprocal rank): 1/position of the right fragment, averaged; 0 if missing.

Questions with no answer in the CV do not count in those metrics. They report how similar the
best (irrelevant) fragment looks, which is what a similarity threshold has to sit above.

The embedding function is injected: the tests use a fake one and no network;
`evals/rag/run_rag_eval.py` uses the real one.
"""
from dataclasses import dataclass
from typing import Callable, Sequence

Embedder = Callable[[list[str]], list[list[float]]]


@dataclass
class Resultado:
    id: str
    tiene_respuesta: bool
    posicion: int | None          # 1-based position of the first right fragment, None if absent
    similitud_top: float          # cosine similarity of the best-ranked fragment


def posicion_del_acierto(recuperados: Sequence[str], esperado: Sequence[str]) -> int | None:
    for i, texto in enumerate(recuperados, start=1):
        if any(e in texto for e in esperado):
            return i
    return None


def _coseno(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))  # vectors are already unit length


def evaluar(preguntas: list[dict], chunks: list[str], embed_preguntas: Embedder, k: int,
            vectores_chunks: list[list[float]] | None = None,
            embed_chunks: Embedder | None = None) -> list[Resultado]:
    """Ranks the chunks for every question, like rag.recuperar, and records where the hit is."""
    if vectores_chunks is None:
        vectores_chunks = (embed_chunks or embed_preguntas)(chunks)
    vectores_preguntas = embed_preguntas([p["pregunta"] for p in preguntas])
    resultados = []
    for p, vq in zip(preguntas, vectores_preguntas):
        ranking = sorted(((_coseno(vq, vc), c) for vc, c in zip(vectores_chunks, chunks)), reverse=True)[:k]
        resultados.append(Resultado(
            id=p["id"],
            tiene_respuesta=bool(p["esperado"]),
            posicion=posicion_del_acierto([c for _, c in ranking], p["esperado"]) if p["esperado"] else None,
            similitud_top=ranking[0][0] if ranking else 0.0,
        ))
    return resultados


def resumir(resultados: list[Resultado], k: int) -> dict:
    con = [r for r in resultados if r.tiene_respuesta]
    sin = [r for r in resultados if not r.tiene_respuesta]
    n = len(con) or 1
    return {
        "preguntas": len(con),
        "hit@1": sum(1 for r in con if r.posicion == 1) / n,
        f"recall@{k}": sum(1 for r in con if r.posicion is not None) / n,
        "mrr": sum(1 / r.posicion for r in con if r.posicion) / n,
        "fallos": [r.id for r in con if r.posicion is None],
        "con_respuesta_similitud_min": min((r.similitud_top for r in con), default=None),
        "sin_respuesta_similitud_max": max((r.similitud_top for r in sin), default=None),
    }
