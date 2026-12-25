# RAG retrieval eval

Does the search over the CV bring back the right fragment? The answer the LLM writes is only
as good as the fragments it gets, so this measures that step with standard retrieval metrics.

| Metric | Meaning |
|---|---|
| hit@1 | the first fragment is the right one |
| recall@4 | the right fragment is among the 4 sent to the LLM (`rag.TOP_K`) |
| MRR | mean of 1/position of the right fragment (0 if missing) |

- `cv_ficticio.md`: a **fictional** CV. A real one never goes in the repo.
- `preguntas.json`: 23 questions with the text that must appear in the retrieved fragment, plus
  5 with no answer in the CV. Those measure how similar an irrelevant fragment looks, which
  is what a similarity threshold would have to separate.
- `../../eval_recuperacion.py`: the metrics, with the embedding injected. Tested offline in
  `tests/test_eval_recuperacion.py`. The same test checks that the real chunker never splits
  an expected text, which would make a question unanswerable and the eval a liar.

```bash
.venv/bin/python evals/rag/run_rag_eval.py   # real Gemini embeddings, a few calls
```

Each run is saved in `resultados/<date>-v<golden set version>-<variant>.json`, so a new golden set never overwrites an old baseline.

## Baseline, 22 Dec 2026

`gemini-embedding-001`, 768 dimensions, chunks of 500 characters with 80 of overlap. The CV is cut into 5 chunks.

| Variant | taskType (chunks / questions) | hit@1 | recall@4 | MRR | min similarity, answerable | max similarity, unanswerable |
|---|---|---|---|---|---|---|
| **actual** (production) | SEMANTIC_SIMILARITY / SEMANTIC_SIMILARITY | **0.96** | 1.00 | **0.98** | 0.728 | 0.762 |
| recuperacion | RETRIEVAL_DOCUMENT / RETRIEVAL_QUERY | 0.87 | 1.00 | 0.93 | 0.580 | 0.672 |

**What it settled:**

1. **The retrieval task types are worse here** (hit@1 0.96 → 0.87). Production keeps
   SEMANTIC_SIMILARITY. The hypothesis was reasonable, because the Gemini docs suggest it, and
   it was wrong for this data. That is what the eval is for.
2. **recall@4 does not discriminate on a short CV.** Four of five chunks reach the LLM, so
   retrieval barely filters. hit@1 is the metric to watch. A long CV, or smaller chunks, would
   change that.
3. **A similarity threshold would not work.** The most similar unanswerable question (0.762)
   scores above the least similar answerable one (0.728). Any cut that drops the first also
   drops real answers. Saying "not in the CV" stays the LLM's job, as the prompt asks.

## Golden set v2, 22 Dec 2026: a long paragraph

The v1 CV had no paragraph longer than a chunk, so the eval never tested how long paragraphs
are cut, and the double-overlap bug fixed in #68 never showed. v2 adds one (773 characters) and
3 questions answered inside it (p24-p26). A test now requires such a paragraph.

| Chunker | Chunks | hit@1 | recall@4 | MRR |
|---|---|---|---|---|
| main (double overlap) | 7 | 0.69 | 1.00 | 0.84 |
| #68 (overlap once, cut at words) | 7 | 0.69 | 1.00 | 0.84 |

**What it settled:**

1. **#68 is hygiene, not a retrieval gain.** No repeated text and no words cut in half, at the
   same metrics.
2. **A more realistic CV dropped hit@1 from 0.96 to 0.69, with either chunker.** The cause
   is chunks that **mix topics**. The chunker cuts by size, not by section, so one chunk ends
   the ViajaFácil project and starts PagoSeguro, and it competes for questions about both.
   8 questions lost first place: p03, p05, p06, p09, p10, p11, p24, p26.
3. v1 numbers flattered the system. A harder dataset is worth more than a high score.

## Experiment, 22 Dec 2026: section-aware chunking (not adopted)

> **Reproducibility:** the numbers below come from one manual run whose JSON was not saved.
> `exp_secciones.py` now reproduces it and saves `resultados/<date>-v2-exp-secciones.json`;
> the rerun on 22 Dec hit Gemini's free-tier quota (429), so it is pending. The same applies
> to the main vs #68 rows of the v2 table. The v1 baseline files were recovered from git
> history (`2026-12-22-v1-*.json`) after a run on v2 had overwritten them.

The hypothesis from v2: cut the CV at its headings, then by size, so that no chunk mixes topics.
B also prefixes every chunk with its heading path ("Experiencia › Tech Lead, ViajaFácil"),
the technique known as contextual chunk headers. The chunker had #68 applied in all three runs.

| Chunker | Chunks | hit@1 | recall@4 | MRR | Misses |
|---|---|---|---|---|---|
| **current** (by size) | 7 | 0.69 | **1.00** | **0.84** | none |
| A. by section | 11 | 0.73 | 0.92 | 0.81 | p04, p05 |
| B. by section + heading | 11 | 0.69 | 0.92 | 0.80 | p04, p05 |

**Not adopted; production keeps chunking by size.** With 26 questions this is a weak signal, not proof: no variant showed a gain bigger than one question.
- A's +0.04 hit@1 is one question out of 26: noise.
- Both variants **lose recall**: 11 smaller chunks with the same TOP_K=4 cover less of the CV,
  and two answers stop reaching the LLM at all.
- A also drops the heading lines, and the answer to p04 *is* a heading. That flaw is worth
  remembering for any chunker that removes structure.

## Next experiments

- Section-aware chunking **with TOP_K scaled to the chunk count**, so both variants send the LLM
  a similar share of the CV.
- More questions per topic: with 26, one question is 4 points, so differences under ~0.1 are noise.

- A longer fictional CV, closer to a real master CV.
