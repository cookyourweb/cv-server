# Tasks: hexagonal skeleton, first real slice (`p1-esqueleto-hexagonal`)

Base: `spec.md` (R1-R10), `design.md` (D1-D8). Two chained PRs (`auto-chain`), which replaces the single PR and commit order in proposal/design.

## Common rules

- Strict TDD: write the test, see it red for the right reason, make it green. One commit per work unit, whole suite green first, English.
- Database: only the empty, disposable local one, exported explicitly.

```bash
scripts/bd-pruebas.sh up
export DATABASE_URL_PRUEBAS="$(scripts/bd-pruebas.sh url)" ALLOW_DESTRUCTIVE_DB_TESTS=1
t() { env -u DATABASE_URL PYTHON_DOTENV_DISABLED=1 .venv/bin/python -m pytest "$@"; }
```

The whole suite (`t -q`) takes a few minutes against the local database.

## Review Workload Forecast

| PR | Branch | Base | Est. lines | 400-line risk |
|---|---|---|---|---|
| A | `chore/test-suite-green-and-hook` | `main` | 130-180 | Low |
| B | `refactor/p1-esqueleto-hexagonal` | PR A | 330-380 | Medium |

Chained PRs recommended: Yes
Decision needed before apply: No
Planning documents are outside these estimates and both PRs.

Order is sequential: A1 → A2 → A3 → B1 → B2.

## PR A: honest green suite, real hook

- [x] A0 Create the branch. Record the baseline: `t --collect-only -q`.
- [x] A1.1 RED (R8): `t tests/test_formato_cv_contrato.py -rxs` fails on `test_el_snapshot_coincide_con_el_pdf_real`. If it skips, set `CV_MD_A_PDF`.
- [x] A1.2 Mark it `xfail(strict=True, reason=...)`, naming the heading drift and `formato-cv-titulos-pdf`. Same command: `xfailed`. Commit.
- [x] A2.1 Confirm the cause (R9) on a fresh database, `t tests/test_generar_por_oferta.py tests/test_ofertas_por_id.py -k "two_users_the_answer_is_422 or account_without_mailbox"`: 3 pass. **If any fails, stop and report.**
- [x] A2.2 RED: commit one throwaway account to the disposable database, rerun A2.1: 3 fail.

- [x] A2.3 GREEN: in those two test files, hide pre-existing accounts inside the rolled-back transaction. Assertions unchanged. Rerun: 3 pass.
- [x] A2.4 Recreate the database (`scripts/bd-pruebas.sh down && scripts/bd-pruebas.sh up`), run `t -q`, commit.
- [x] A3.1 RED (R7): create `tests/test_hook_precommit.py`: throwaway `git init` repo, fake interpreters, `GIT_*` removed from the environment. Cases: `.venv` preferred, with `-m pytest`, `PYTHON_DOTENV_DISABLED=1`, no `DATABASE_URL`; `venv` fallback; no interpreter → non-zero with message; no pytest → non-zero; failing suite → non-zero. Run `t tests/test_hook_precommit.py`.
- [x] A3.2 GREEN: fix `scripts/hooks/pre-commit` (D8); unset `git rev-parse --local-env-vars` before pytest so tests cannot touch the committing repository.
- [x] A3.3 Check `git rev-parse --show-toplevel` and `git config --get core.hooksPath`. Local config does not set it: run `git config core.hooksPath scripts/hooks`.
- [x] A3.4 Commit with the variables above exported; confirm the hook runs the suite. No `--no-verify`.

## PR B: layers (stacked on A)

- [x] B1.1 RED (R2, R5, R6): create `tests/test_arquitectura_capas.py`: `violaciones(codigo, modulo, capa)`, `dominio` allowlist, non-empty guard, no root `transiciones.py`; violating cases `import requests`, `import os`, `from ..puertos import x`, `importlib.import_module("x")`; passing `import re`, `from typing import NamedTuple`. Run `t tests/test_arquitectura_capas.py`.
- [x] B1.2 GREEN: empty `cvserver/__init__.py` and `cvserver/dominio/__init__.py`; `git mv transiciones.py cvserver/dominio/`.
- [x] B1.3 Use `from cvserver.dominio import transiciones` in `rutas_maquina.py`, `rutas_ofertas.py`, `repositorio_candidaturas.py`, `notion_acciones.py`, `tests/test_transiciones.py`, `tests/test_rutas_ofertas_estado_manual.py`. `t -q`, commit `refactor(dominio)`.
- [x] B2.1 RED (R1, R3-R6): extend that test with `puertos`, `composicion`, `__init__` and unknown-layer rules; `puertos` non-empty; violating `from cvserver import composicion`, function-local `import fuente_postgres`, module-level `import fuente_postgres` in `composicion` (7 violating, 2 passing); identity of seven facade names; clean subprocesses for `import api`, `import fuente_postgres` without `fuente_datos`, `import cvserver.composicion` without adapters.
- [x] B2.2 GREEN: create `cvserver/puertos/{__init__,fuente}.py` (contracts verbatim).
- [x] B2.3 Create `cvserver/composicion.py` (lazy adapter imports); make `fuente_datos.py` an explicit re-export facade with `__all__`.
- [x] B2.4 Point `fuente_postgres.py` at `cvserver.puertos`. `t -q`, commit `refactor(puertos)`.
- [x] B3 Verify: add `import requests` to `cvserver/dominio/transiciones.py`, see red, revert; collected count ≥ baseline; `git diff -M --stat` under 400.

Rollback: revert per commit; B before A.
