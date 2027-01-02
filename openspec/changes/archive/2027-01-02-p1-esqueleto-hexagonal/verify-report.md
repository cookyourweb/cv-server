# Verification report: `p1-esqueleto-hexagonal`

Verified on `main` at `1668bca` (base `2ec1deb`). Mode: strict TDD. **Verdict: PASS WITH WARNINGS** (0 CRITICAL, 2 WARNING, 3 SUGGESTION).

## Completeness
19/19 tasks ticked; they match the code.

## Execution
| Run | Result |
|---|---|
| Full suite, fresh local database | 3997 passed, 1 xfailed, 0 failed, 0 skipped |
| `tests/test_arquitectura_capas.py` | 23 passed |
| Hook, transitions, store switch, patch and PDF contract tests | 102 passed, 1 xfailed |
| Collected tests | 3969 at base, 3998 now (+29: 23 layer, 6 hook) |
| Mutation: `import requests` in `dominio/transiciones.py` | 1 failed, 22 passed; restored |
| Extra mutation (copy): `import fuente_postgres` in `puertos` | red (circular import at collection) |
| Extra mutation (copy): `dominio` emptied | red, non-empty guard included |
| New tests against base code (retroactive red) | hook: 5 failed, 1 passed; layers: 12 failed, 11 passed |

Coverage, lint and type check: no tool in `.venv`. Build: not run (project rule).

## Requirements
| Req | Code | Proof (test) | Status |
|---|---|---|---|
| R1 | `cvserver/{dominio,puertos}`, `cvserver/composicion.py` | `test_arquitectura_capas.py:111-119` (`import api`, clean env) | OK |
| R2 | `cvserver/dominio/transiciones.py` (100% rename), no root file or old import | `:97-98`; `test_transiciones.py` passes, only the import changed | OK |
| R3 | `cvserver/puertos/fuente.py:5,9,29,90` (verbatim), `fuente_postgres.py:22` | `:113` | OK |
| R4 | `fuente_datos.py:6-9`, `cvserver/composicion.py:12-28` (lazy imports) | `:101-108`, `:114`; `test_fuente_datos.py:40-60`; `test_puntuar_puerto.py:41` | OK |
| R5 | `test_arquitectura_capas.py:19-55` | `:62-68`, `:79-89`; mutations above | OK |
| R6 | same file | `:71-76`, `:79-94`; emptied-domain mutation | OK |
| R7 | `scripts/hooks/pre-commit:18-47`; `core.hooksPath=scripts/hooks` | `test_hook_precommit.py:68-113` | OK |
| R8 | `test_formato_cv_contrato.py:111-121` | xfailed with the tool present; skipped with it absent | OK (strict-red after a fix rests on `strict=True`, not executed) |
| R9 | `test_ofertas_por_id.py:22-30,66`; `test_generar_por_oferta.py:19,82` | 3 passed on an empty database and with a committed throwaway account; no rows persisted | OK |
| R10 | only imports, docstrings and moved code; `Procfile`, `Dockerfile`, routes untouched | full suite; one `xfail` (R8) | OK |

Scenarios: 19 proven by execution, 1 static (R8, second), 1 not applicable (R9, third: stop condition that never triggered).

## Design coherence
D1-D8 followed. Only unlisted change: the docstring of `fuente_notion.py:1`.

## TDD compliance
- apply-progress (engram #3801) could not be read in full (ambiguous project); only its preview. Its evidence table is not verified.
- Each commit holds test and code together, so history alone does not prove red-first. The retroactive red run above shows the new hook and layer tests do detect the old code.
- Green: confirmed. Layers: static/unit checks plus 3 subprocess tests; 6 hook integration tests.
- Assertion audit: no tautologies, ghost loops or mock-heavy tests.

## Issues
**CRITICAL**: none.

**WARNING**
1. The `deploy` GitHub workflow is red: step `Configurar kubectl`, before build. The last 30 runs all failed, so it predates this change. The `tests` workflow is green.
2. Red-first TDD evidence not independently verified (see above).

**SUGGESTION**
1. `test_the_checker_rejects` (`:89`) only asserts a non-empty list; asserting the offending name would be stricter.
2. No test stops `fuente_notion` from importing a contract from `fuente_datos` again (R3 covers it only by inspection).
3. The diff without openspec is 421 insertions and 141 deletions in total; each PR stays under 400 changed lines (182 and 380), as planned in `tasks.md`.

Production smoke (reported by the orchestrator, not re-run): `/health`, `/docs`, `/openapi.json` 200; unauthenticated `POST /buscar-para-usuaria` 401.
