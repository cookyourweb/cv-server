"""Runs the RAG retrieval eval against the REAL embeddings (Gemini) and saves the result.

    .venv/bin/python evals/rag/run_rag_eval.py                 # both variants
    .venv/bin/python evals/rag/run_rag_eval.py --variante actual

Variants:
- actual:      what production does today (SEMANTIC_SIMILARITY for chunks and questions).
- recuperacion: RETRIEVAL_DOCUMENT for chunks, RETRIEVAL_QUERY for questions.

Uses a fictional CV (evals/rag/cv_ficticio.md), never a real one. A few embedding calls per
run. Results go to evals/rag/resultados/, so a change to chunking, model or threshold can be
compared with the baseline instead of argued about.
"""
import argparse
import json
import sys
from datetime import date
from functools import partial
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(RAIZ / ".env")

import embeddings  # noqa: E402
import eval_recuperacion as ev  # noqa: E402
import rag  # noqa: E402

AQUI = Path(__file__).resolve().parent
VARIANTES = {
    "actual": ("SEMANTIC_SIMILARITY", "SEMANTIC_SIMILARITY"),
    "recuperacion": ("RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"),
}


def correr(variante: str) -> dict:
    tarea_chunks, tarea_preguntas = VARIANTES[variante]
    cv = (AQUI / "cv_ficticio.md").read_text(encoding="utf-8")
    preguntas = json.loads((AQUI / "preguntas.json").read_text(encoding="utf-8"))["preguntas"]
    chunks = rag.chunkear(cv)
    resultados = ev.evaluar(
        preguntas, chunks, k=rag.TOP_K,
        embed_preguntas=partial(embeddings.embeddings, tipo_tarea=tarea_preguntas),
        embed_chunks=partial(embeddings.embeddings, tipo_tarea=tarea_chunks),
    )
    resumen = ev.resumir(resultados, k=rag.TOP_K)
    version = json.loads((AQUI / "preguntas.json").read_text(encoding="utf-8")).get("version", 1)
    resumen.update(version_preguntas=version, variante=variante, chunks=len(chunks), modelo=embeddings.MODELO,
                   tamano_chunk=rag.TAMANO_CHUNK, solape=rag.SOLAPE,
                   detalle=[r.__dict__ for r in resultados])
    return resumen


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--variante", choices=sorted(VARIANTES))
    args = parser.parse_args()
    salida = AQUI / "resultados"
    salida.mkdir(exist_ok=True)
    for variante in [args.variante] if args.variante else list(VARIANTES):
        r = correr(variante)
        # The golden-set version is in the name, so a run on a new set never overwrites a
        # baseline computed on the old one (it happened once: the v1 baseline had to be
        # recovered from git history).
        (salida / f"{date.today()}-v{r['version_preguntas']}-{variante}.json").write_text(
            json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{variante:13} hit@1={r['hit@1']:.2f}  recall@{rag.TOP_K}={r[f'recall@{rag.TOP_K}']:.2f}  "
              f"mrr={r['mrr']:.2f}  fallos={r['fallos']}  "
              f"sim_min_con_respuesta={r['con_respuesta_similitud_min']:.3f}  "
              f"sim_max_sin_respuesta={r['sin_respuesta_similitud_max']:.3f}  chunks={r['chunks']}")


if __name__ == "__main__":
    main()
