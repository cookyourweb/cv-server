# Evals

## What runs in CI today (no LLM, no network)

`tests/test_evals_guardrails.py` is the deterministic suite. It uses an INVENTED master CV and
invented outputs (the repository is public, never real data):

- Hard gate: clean CV and clean headline give zero findings.
- Traps, one defect each: invented number, invented technology, invented skill, ownership
  inflation, headline inflation (Principal / Architect) and the offer title copied as headline.

It is plain pytest under `tests/`, so `.github/workflows/tests.yml` (`pytest -q`) already runs it
on every push and PR. `tests/test_evaluacion.py` (`evaluacion.py`) covers the three quality
failures of Aug 2026 the same way.

`run_eval.py` only validates the structure of `casos/*.json`; `--live` is not implemented.

## Where a real-LLM eval would plug in (NOT implemented)

Keep the two layers apart (see `evaluacion.py`): the pure checks above stay in CI; anything that
calls a model runs by hand or in a scheduled job, never in the pre-commit hook.

The port would be one small Protocol, next to `evaluacion.Caso`:

```python
class Juez(Protocol):
    def juzgar(self, texto: str, caso: Caso) -> list[Fallo]: ...
```

- `Fallo` is the existing result type, so the report format does not change.
- A `JuezLLM` adapter would call `llm.call_llm_calidad` with a rubric prompt; a `JuezFalso` returning
  recorded verdicts keeps tests hermetic.
- Generation under test goes through `generar_cv_core` and the judge scores the text; results
  would be stored keyed by `server.PROMPT_VERSION` to compare versions.
