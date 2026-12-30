"""Experiment: section-aware chunking against the current chunking by size.

    .venv/bin/python evals/rag/exp_secciones.py

Variants, all scored with the same golden set and real Gemini embeddings:
- actual:              rag.chunkear over the whole CV (by size).
- secciones:           cut at markdown headings, then rag.chunkear inside each section.
- secciones_y_titulo:  the same, with the heading path before every chunk
                       ("Experiencia › Tech Lead, ViajaFácil"), known as contextual chunk headers.

The 22 Dec run used rag.chunkear from #68 (overlap applied once). Results go to
evals/rag/resultados/<date>-v2-exp-secciones.json. Free-tier Gemini returns 429 on quick
successive batches, hence the pauses.
"""
import json
import re
import sys
import time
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
PAUSA_S = 25


def secciones(texto: str) -> list[tuple[list[str], str]]:
    """(heading path, body) for every block under a markdown heading."""
    ruta, cuerpo, salida = [], [], []

    def cerrar():
        if "\n".join(cuerpo).strip():
            salida.append((list(ruta), "\n".join(cuerpo).strip()))

    for linea in texto.splitlines():
        m = re.match(r"^(#{1,6})\s+(.*)", linea)
        if m:
            cerrar()
            ruta = ruta[:len(m.group(1)) - 1] + [m.group(2).strip()]
            cuerpo = []
        else:
            cuerpo.append(linea)
    cerrar()
    return salida


def por_secciones(texto: str, con_titulo: bool) -> list[str]:
    chunks = []
    for ruta, cuerpo in secciones(texto):
        titulo = " › ".join(ruta[1:] or ruta)  # skip the H1, the person's name
        chunks += [f"{titulo}\n{c}" if con_titulo else c for c in rag.chunkear(cuerpo)]
    return chunks


def main():
    cv = (AQUI / "cv_ficticio.md").read_text(encoding="utf-8")
    preguntas = json.loads((AQUI / "preguntas.json").read_text(encoding="utf-8"))["preguntas"]
    embed = partial(embeddings.embeddings, tipo_tarea="SEMANTIC_SIMILARITY")
    variantes = {
        "actual": rag.chunkear(cv),
        "secciones": por_secciones(cv, con_titulo=False),
        "secciones_y_titulo": por_secciones(cv, con_titulo=True),
    }
    salida = {}
    for nombre, chunks in variantes.items():
        resultados = ev.evaluar(preguntas, chunks, embed, k=rag.TOP_K)
        r = ev.resumir(resultados, k=rag.TOP_K)
        r.update(chunks=len(chunks), detalle=[x.__dict__ for x in resultados])
        salida[nombre] = r
        print(f"{nombre:20} chunks={len(chunks):2} hit@1={r['hit@1']:.2f} "
              f"recall@{rag.TOP_K}={r[f'recall@{rag.TOP_K}']:.2f} mrr={r['mrr']:.2f} fallos={r['fallos']}")
        time.sleep(PAUSA_S)
    (AQUI / "resultados" / f"{date.today()}-v2-exp-secciones.json").write_text(
        json.dumps(salida, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
