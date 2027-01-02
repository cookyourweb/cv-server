# Design: hexagonal skeleton, first real slice (`p1-esqueleto-hexagonal`)

## Technical approach

The proposal (`proposal.md`) adds a `cvserver/` package with two layers, `dominio` and `puertos`, plus a composition root. Only code that is already pure moves. Every public import path keeps working. In practice:

- `transiciones.py` moves to `cvserver/dominio/transiciones.py`, with no shim. Its 6 importers change one line each.
- The four contracts in `fuente_datos.py` move to `cvserver/puertos/fuente.py`. `FUENTES`, `actual()` and `fuente()` move to `cvserver/composicion.py`.
- `fuente_datos.py` becomes a facade that re-exports the same objects (identity, not wrappers).
- `tests/test_arquitectura_capas.py` enforces the layers with `ast`, as `tests/test_match.py` and `tests/test_encaje_semantico.py` already do.
- `scripts/hooks/pre-commit` finds `.venv/` and fails closed.

Behaviour does not change: no route, environment variable, `Procfile` or Dockerfile line is touched.

## Facts from the code that shape the design

| Fact | Where | Consequence |
|---|---|---|
| Every production caller does `import fuente_datos` and calls `fuente_datos.fuente()` or `fuente_datos.actual()`: the name is looked up on the module at call time | `api.py:23,46,681,781`, `encaje_core.py:33`, `puntuacion.py:76`, `rutas_encaje.py:65`, `rutas_maquina.py:65,76,134`, `server.py:552,560,591,599,623,1570,1575`, `mcp_remoto/servicios.py:28` | A patch on the facade attribute still reaches every caller (D3) |
| The only by-name binding is `from fuente_datos import AltaSinInvitacion` | `fuente_postgres.py:23` | This line changes to `cvserver.puertos`, which breaks the static cycle |
| The only function patch is `monkeypatch.setattr(fuente_datos, "fuente", ...)`. The switch is always driven with `setenv/delenv("FUENTE_DATOS")` | `tests/test_puntuar_puerto.py:41`, `tests/test_fuente_datos.py:31-50` | Both still work. Nobody patches `fuente_datos.actual` (D3 explains the hazard) |
| `api.py:46` calls `fuente_datos.actual()` at import, and a subprocess test checks that the service does not start with a bad value | `tests/test_fuente_datos.py:53-58` | The fail-fast keeps working because the same function object is called. The existing test is the regression guard |
| The adapters are imported lazily inside `fuente()` | `fuente_datos.py:113,115` | Today's cycle `fuente_postgres → fuente_datos ⇢ fuente_postgres` is static only, never an import-time error. It is still a layering smell, and it goes away |
| `transiciones.py` imports only `re` and `typing.NamedTuple`. Nobody monkeypatches it | `transiciones.py:6-7` | It is a clean first domain module |
| The root `conftest.py` makes pytest put the repo root on `sys.path`, and `python -c "import api"` runs with the root as cwd | `conftest.py`, `tests/test_fuente_datos.py:56` | `import cvserver` works in tests, in the subprocess test and under `uvicorn api:app` with no packaging change |

## Architecture decisions

| # | Decision | Chosen | Rejected (why) |
|---|---|---|---|
| D1 | Where `AltaSinInvitacion` lives | **`cvserver/puertos/fuente.py`**, next to `FuenteUsuarias`. It is part of that port's error contract: `crear()` raises it, the Postgres adapter raises it, and `server.py:624` catches it. It says "this store cannot create a user from a form", which is a capability of a store, not a rule of the business | `cvserver/dominio`. The exception carries no invariant of its own (the Notion adapter does create users), so putting it in the domain would leak a storage capability inward. If P3 turns "an account needs an invitation" into a real domain rule, it gets its own domain exception, and the port translates to it |
| D2 | Layer enforcement | Our own `ast` checker: deny by default, explicit allowlists, dotted-prefix matching (see "Layer rules") | `import-linter`: a new dependency, and it cannot tell stdlib modules that do I/O from those that do not. A `sys.stdlib_module_names` check would let `os`, `socket` and `subprocess` in |
| D3 | Facade style and patches | **Explicit re-exports with `__all__`**: `from cvserver.composicion import FUENTES, actual, fuente` and `from cvserver.puertos import AltaSinInvitacion, Fuente, FuenteOfertas, FuenteUsuarias`. A test asserts identity for all seven names. **Patching convention**: patch `fuente_datos.fuente`, or set `FUENTE_DATOS` in the environment. Never patch `fuente_datos.actual`: `composicion.fuente()` resolves `actual` in its own module globals, so that patch would change `/health` and `rutas_maquina` but not which adapter is built. No test does this today | `from cvserver.puertos import *`: hides the public surface, depends on `__all__` in another file, and linters flag it. Wrapper functions (`def fuente(**kw): return composicion.fuente(**kw)`): they make patches on `composicion` reach callers, but they break the identity criterion and leave two objects for one concept. Moving callers to `cvserver.composicion` now: 8 files and tests, beyond the 400-line budget (P2+) |
| D4 | The adapters stay lazy in `composicion.fuente()` | Imports inside the function, as today. The layer test checks this: `composicion` has no **module-level** import of a root module | Eager imports: they would load `notion`, `sqlalchemy` and the rest on `import fuente_datos`, and the import cost and order of `api`/`server` would change in a PR that promises no behaviour change |
| D5 | `cvserver/__init__.py` | Empty, no imports. This is checked | Re-exporting layers from the package root. `import cvserver.dominio` would then pull in `composicion`, and through it the adapters |
| D6 | Updating the `transiciones` importers | `from cvserver.dominio import transiciones`, so every `transiciones.X` call site stays unchanged (one line per file) | `from cvserver.dominio.transiciones import ACCIONES, ...`: it rewrites call sites and makes the diff larger |
| D7 | The synthetic violation | Inline source strings passed through the **same** `violaciones(codigo, modulo, capa)` function that checks the real files, parametrized | A `.py` fixture file under `tests/`: pytest could collect or import it, and it is one more file to keep out of the layer scan |
| D8 | Pre-commit hook | Try `.venv/bin/python`, then `venv/bin/python`. If neither exists, or pytest is missing, **exit 1** with a message. Run pytest with `PYTHON_DOTENV_DISABLED=1` and without `DATABASE_URL` (`env -u DATABASE_URL`), as CONTRIBUTING requires | Keeping the `python3` fallback with `exit 0`: that is the silent skip that hid the suite. Failing closed is a deliberate change. `--no-verify` is still the documented escape |

## Layer rules (`tests/test_arquitectura_capas.py`)

**Scope.** Every `*.py` under `cvserver/`, found with `Path.rglob`. A file's layer is the first directory under `cvserver/`. `cvserver/composicion.py` and `cvserver/__init__.py` are special cases.

| Layer | May import (deny by default) |
|---|---|
| `dominio` | `STDLIB_PURA` ∪ {`pydantic`, `cvserver.dominio`} |
| `puertos` | {`__future__`, `typing`, `abc`, `dataclasses`, `cvserver.dominio`, `cvserver.puertos`} |
| `aplicacion` (reserved, checked if the directory exists) | `STDLIB_PURA` ∪ {`cvserver.dominio`, `cvserver.puertos`, `cvserver.aplicacion`} |
| `composicion.py` | Anything, but module-level imports only from the stdlib or `cvserver.*`. Adapters only inside functions (D4) |
| `cvserver/__init__.py` | Nothing (D5) |
| Any other subdirectory of `cvserver/` | Fails: a new layer needs its rules first |

`STDLIB_PURA` = `__future__, abc, collections, dataclasses, datetime, decimal, enum, functools, itertools, math, operator, re, string, types, typing, unicodedata`. The rule: stdlib modules that do no I/O, reach no process or global state, and are deterministic apart from `datetime.now`. This deliberately leaves out `os`, `sys`, `io`, `pathlib`, `logging`, `time`, `random`, `uuid`, `socket`, `subprocess`, `json` and `importlib`. Adding a module takes one line in the test with a comment saying why.

**Resolution.** Each import becomes dotted names:

- `import a.b as x` → `a.b`.
- `from a.b import c, d` → `a.b.c` and `a.b.d`. `from typing import Protocol` → `typing.Protocol`, which is allowed by the `typing` prefix. `from cvserver import composicion` → `cvserver.composicion`, which is denied.
- `from a import *` → `a`.
- Relative imports (`level > 0`): the base is the file's package (for `__init__.py`, the package itself). Drop `level - 1` trailing parts, then append the module name. `from ..puertos import x` inside `cvserver/dominio/t.py` → `cvserver.puertos.x`. Going above `cvserver` is a violation.
- **Matching** works on dotted boundaries: `name == entry or name.startswith(entry + ".")`. So `re` does not allow `requests`, and `cvserver.dominio` does not allow `cvserver.dominios`.
- **Everywhere, not just at the top.** `ast.walk` visits imports inside functions and `if TYPE_CHECKING:` blocks too, so adapters cannot sneak in as type hints. In `dominio`, `puertos` and `aplicacion`, calls to `__import__` and `import_module`, and any use of `importlib`, are violations.

**Why it cannot pass while checking nothing.**

1. Minimum size: each existing layer has at least one module besides `__init__.py` (`dominio`: `transiciones`; `puertos`: `fuente`). Across all layers, at least one import has been checked.
2. Synthetic cases go through the same `violaciones()` function. These must be red: `import requests` and `import os` in `dominio`; `from ..puertos import x` in `dominio`; `from cvserver import composicion` in `puertos`; `import fuente_postgres` inside a function in `puertos`; `importlib.import_module("x")` in `dominio`; a module-level `import fuente_postgres` in `composicion`. These must be green: `import re` and `from typing import NamedTuple` in `dominio`. The green cases prove the checker is not simply red on everything.
3. The legacy module is gone: `not (RAIZ / "transiciones.py").exists()`.
4. The facade keeps identity: `fuente_datos.X is cvserver.<composicion|puertos>.X` for the seven names.
5. Manual mutation during verification: add `import requests` to `cvserver/dominio/transiciones.py`, see red, then revert.

## Import graph

```
BEFORE                                         AFTER
fuente_postgres ──top──▶ fuente_datos          fuente_postgres ──▶ cvserver.puertos (leaf: typing)
fuente_datos ⇢lazy⇢ fuente_postgres (cycle)    fuente_datos ──▶ cvserver.composicion, cvserver.puertos
fuente_datos ⇢lazy⇢ fuente_notion              cvserver.composicion ⇢lazy⇢ fuente_postgres, fuente_notion
rutas_*, repositorio_candidaturas,             rutas_*, repositorio_candidaturas, notion_acciones
  notion_acciones ──▶ transiciones               ──▶ cvserver.dominio.transiciones (leaf: re, typing)
```

After the change, `cvserver.puertos` and `cvserver.dominio` import no project module outside `cvserver`, so no cycle can close through them. The only edge from `cvserver` back to root modules is the lazy one in `composicion`.

## File changes

| File | Action | Description |
|---|---|---|
| `cvserver/__init__.py`, `cvserver/dominio/__init__.py` | Create | Empty |
| `transiciones.py` → `cvserver/dominio/transiciones.py` | `git mv` | Content unchanged |
| `cvserver/puertos/__init__.py` | Create | Explicit re-export of the four contracts, with `__all__` |
| `cvserver/puertos/fuente.py` | Create | `AltaSinInvitacion`, `FuenteUsuarias`, `FuenteOfertas`, `Fuente`, moved verbatim |
| `cvserver/composicion.py` | Create | `FUENTES`, `actual()`, `fuente(**notion_)`, moved verbatim, lazy imports kept |
| `fuente_datos.py` | Rewrite | Facade: docstring, explicit re-exports, `__all__` |
| `fuente_postgres.py` | Modify | Line 23 → `from cvserver.puertos import AltaSinInvitacion` |
| `rutas_maquina.py`, `rutas_ofertas.py`, `repositorio_candidaturas.py`, `notion_acciones.py`, `tests/test_transiciones.py`, `tests/test_rutas_ofertas_estado_manual.py` | Modify | `from cvserver.dominio import transiciones` |
| `tests/test_arquitectura_capas.py` | Create | Checker plus the guards above (~90 lines) |
| `scripts/hooks/pre-commit`, `tests/test_hook_precommit.py` | Modify / Create | D8, plus a hermetic test of the hook |

`Procfile`, `Dockerfile`, `.dockerignore`, `api.py` and `server.py` are not touched.

## Testing strategy

| Level | What | How |
|---|---|---|
| Unit | Layer checker, synthetic cases, facade identity, legacy module gone | `tests/test_arquitectura_capas.py`, pure `ast`, no I/O |
| Unit | Hook | `tests/test_hook_precommit.py`: a temporary `git init` repo with a stub `.venv/bin/python` that records its arguments and environment. Assert it ran `-m pytest` with `PYTHON_DOTENV_DISABLED=1` and without `DATABASE_URL`. Also: `venv/` only → uses it; neither → exit 1; stub exits 1 → hook exits 1 |
| Regression | Fail-fast, switch per call, `fuente` patch | Existing `test_fuente_datos.py:40-58` and `test_puntuar_puerto.py`, unchanged |
| Whole suite | Same or higher count, green | `PYTHON_DOTENV_DISABLED=1 .venv/bin/python -m pytest -q` with no `DATABASE_URL` |

## Commit plan (strict red → green inside each commit; the suite is green at each one)

| # | Commit | Red first | Green |
|---|---|---|---|
| C1 | `fix(hooks): run the suite from .venv and fail closed` | `test_hook_precommit.py` (the `.venv` stub is never called) | Hook change (D8). First, so C2 and C3 are really gated |
| C2 | `refactor(dominio): move transiciones into cvserver.dominio` | `test_arquitectura_capas.py` with the `dominio` rules and synthetic cases (red: no `cvserver/dominio` module, root `transiciones.py` still exists) | Package skeleton, `git mv`, 6 importers |
| C3 | `refactor(puertos): extract port contracts and composition root` | Extend the test: `puertos`/`composicion`/`__init__` rules, facade identity (red: `cvserver.puertos` missing) | `puertos/fuente.py`, `composicion.py`, facade, `fuente_postgres.py:23` |

Estimated diff: about 330-380 lines. The contract block is counted twice, once removed from `fuente_datos.py` and once added to `puertos/fuente.py`. Reviewers should use `git diff -M --color-moved=zebra` so moved lines show as moved.

## Migration / rollout

No migration. This is pure refactoring. A Render deploy with no variable changes and `/health` unchanged (`fuente_datos` key) is the smoke test. Rollback: revert C3, C2 or C1 on its own.

## Open questions

- [x] The hook resolves the repository with `git rev-parse --show-toplevel`: confirmed, with `core.hooksPath` set to `scripts/hooks`.
- [x] Failures hidden by the old `python3` fallback were fixed before the refactor (spec R8, R9), not skipped with `--no-verify`.
