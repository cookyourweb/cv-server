"""The RAG retrieval eval: its metrics and its golden set. No network.

The metrics are checked on hand-made rankings whose answer is known. The golden set is
checked against the fictional CV: an expected text that does not exist, or that the chunker
cuts in half, would make a question unanswerable by construction and the eval would lie.
"""
import json
from pathlib import Path

import pytest

import eval_recuperacion as ev
import rag

RAIZ = Path(__file__).resolve().parent.parent
CV = (RAIZ / "evals/rag/cv_ficticio.md").read_text(encoding="utf-8")
PREGUNTAS = json.loads((RAIZ / "evals/rag/preguntas.json").read_text(encoding="utf-8"))["preguntas"]


# ── Metrics ───────────────────────────────────────────────────────────────────

def test_the_position_is_the_first_chunk_that_contains_an_expected_text():
    recuperados = ["nada", "aquí está Stripe y Redsys", "otra vez Stripe y Redsys"]

    assert ev.posicion_del_acierto(recuperados, ["Stripe y Redsys"]) == 2


def test_no_expected_text_in_the_ranking_is_no_position():
    assert ev.posicion_del_acierto(["a", "b"], ["Stripe"]) is None


def test_any_of_several_expected_texts_counts():
    assert ev.posicion_del_acierto(["migración de monolitos"], ["Migramos el monolito", "migración de monolitos"]) == 1


def test_the_summary_computes_hit_at_1_recall_at_k_and_mrr():
    resultados = [
        ev.Resultado("a", True, posicion=1, similitud_top=0.9),
        ev.Resultado("b", True, posicion=2, similitud_top=0.8),
        ev.Resultado("c", True, posicion=None, similitud_top=0.7),
        ev.Resultado("d", True, posicion=4, similitud_top=0.6),
    ]

    r = ev.resumir(resultados, k=4)

    assert r["hit@1"] == pytest.approx(1 / 4)
    assert r["recall@4"] == pytest.approx(3 / 4)
    assert r["mrr"] == pytest.approx((1 + 1 / 2 + 0 + 1 / 4) / 4)
    assert r["fallos"] == ["c"]


def test_unanswerable_questions_do_not_count_in_recall_but_report_their_similarity():
    resultados = [
        ev.Resultado("a", True, posicion=1, similitud_top=0.80),
        ev.Resultado("n", False, posicion=None, similitud_top=0.55),
    ]

    r = ev.resumir(resultados, k=4)

    assert r["recall@4"] == 1.0
    assert r["sin_respuesta_similitud_max"] == pytest.approx(0.55)
    assert r["con_respuesta_similitud_min"] == pytest.approx(0.80)


def test_evaluar_ranks_with_the_injected_embedding():
    """A fake embedding: one dimension per keyword. The eval must rank by cosine like rag."""
    vocab = ["pago", "idioma", "equipo"]

    def falso(textos):
        vecs = []
        for t in textos:
            v = [float(p in t.lower()) for p in vocab]
            n = sum(x * x for x in v) ** 0.5 or 1.0
            vecs.append([x / n for x in v])
        return vecs

    chunks = ["habla idioma francés", "integró el pago con Stripe", "lidera un equipo"]
    preguntas = [{"id": "x", "pregunta": "¿pago?", "esperado": ["Stripe"]}]

    [r] = ev.evaluar(preguntas, chunks, falso, k=2)

    assert r.posicion == 1


# ── The golden set ────────────────────────────────────────────────────────────

def test_the_golden_set_has_answerable_and_unanswerable_questions():
    assert sum(1 for p in PREGUNTAS if p["esperado"]) >= 20
    assert sum(1 for p in PREGUNTAS if not p["esperado"]) >= 3
    assert len({p["id"] for p in PREGUNTAS}) == len(PREGUNTAS)


@pytest.mark.parametrize("p", [p for p in PREGUNTAS if p["esperado"]], ids=lambda p: p["id"])
def test_every_expected_text_survives_the_real_chunker_whole(p):
    """If the chunker splits the expected text across two chunks, no ranking can ever hit it."""
    chunks = rag.chunkear(CV)

    assert any(e in c for c in chunks for e in p["esperado"]), f"{p['id']}: {p['esperado']} not in any chunk"


# ── embeddings.tipo_tarea: the knob the experiment turns ─────────────────────

import embeddings


def _post_que_anota(anotadas):
    def post(url, headers=None, json=None, timeout=None):
        anotadas.extend(r["taskType"] for r in json["requests"])

        class R:
            def raise_for_status(self):
                pass

            def json(self):
                return {"embeddings": [{"values": [1.0, 0.0]} for _ in json["requests"]]}
        return R()
    return post


def test_by_default_embeddings_keep_the_production_task_type(monkeypatch):
    anotadas = []
    monkeypatch.setenv("GEMINI_API_KEY", "clave")
    monkeypatch.setattr(embeddings.requests, "post", _post_que_anota(anotadas))

    embeddings.embeddings(["hola"])

    assert anotadas == ["SEMANTIC_SIMILARITY"]


def test_the_task_type_can_be_chosen(monkeypatch):
    anotadas = []
    monkeypatch.setenv("GEMINI_API_KEY", "clave")
    monkeypatch.setattr(embeddings.requests, "post", _post_que_anota(anotadas))

    embeddings.embeddings(["hola"], tipo_tarea="RETRIEVAL_QUERY")

    assert anotadas == ["RETRIEVAL_QUERY"]


def test_the_fictional_cv_has_a_paragraph_longer_than_a_chunk():
    """Without one, the eval never exercises how long paragraphs are cut (PR #68 went unseen)."""
    import re

    parrafos = [p for p in re.split(r"\n\s*\n", CV) if p.strip()]

    assert any(len(p) > rag.TAMANO_CHUNK for p in parrafos)
