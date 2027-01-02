# Proposal: hexagonal skeleton, first real slice (`p1-esqueleto-hexagonal`)

## Intent
cv-server is a flat layout: about 50 root modules plus `mcp_remoto/`, with no package and no enforced boundaries. The ports already exist, but they are hidden. `fuente_datos.py` (118 lines) mixes three roles: the port contracts (`FuenteUsuarias`, `FuenteOfertas`, `Fuente`, `AltaSinInvitacion`), the configuration read (`actual()` → `FUENTE_DATOS`) and the composition root (`fuente()` imports `fuente_postgres` / `fuente_notion` lazily). There is also a real cycle: `fuente_postgres.py:23` imports `AltaSinInvitacion` from `fuente_datos`, and `fuente_datos` imports `fuente_postgres`. Nothing stops domain code from importing an adapter.

`transiciones.py` is already pure: it imports only `re` and `typing`. It is the state machine that `rutas_maquina`, `rutas_ofertas`, `repositorio_candidaturas` and `notion_acciones` depend on, so it is the right first inhabitant of a domain layer.

Later phases need these layers in place: a task queue port (P2), per-user use cases and multi-user search. This proposal sets the layer boundaries and enforces them with a test. It changes no behaviour.

## Scope
### In scope
- `cvserver/` package with `dominio/`, `puertos/` and `composicion.py`.
- `git mv transiciones.py cvserver/dominio/transiciones.py`, with no shim. Update the 6 importers: `rutas_maquina.py`, `rutas_ofertas.py`, `repositorio_candidaturas.py`, `notion_acciones.py`, `tests/test_transiciones.py` and `tests/test_rutas_ofertas_estado_manual.py`.
- `cvserver/puertos/`: the four existing contracts, moved with their names unchanged.
- `cvserver/composicion.py`: `actual()` and `fuente()` move here, and adapter imports stay lazy. `fuente_datos.py` becomes a facade that re-exports the same objects. `fuente_postgres` imports `AltaSinInvitacion` from `cvserver.puertos`, which breaks the cycle.
- `tests/test_arquitectura_capas.py`, an `ast`-based guard (details under Approach).
- A separate commit for `scripts/hooks/pre-commit`. Today the hook looks only for `venv/bin/python`, but the venv is `.venv/` (see `.dockerignore`). It falls back to a system `python3` without pytest and exits 0, so the suite is silently skipped.

### Out of scope
- Moving the other pure modules and the `real_jobs` filters.
- `aplicacion/` use cases and an `adaptadores/` package.
- New ports: `ColaDeTareas` arrives with P2.
- Naming the job-board port versus the existing `FuenteOfertas` store.
- Any change to `Procfile`, the Dockerfile, the HTTP routes or the `FUENTE_DATOS` semantics.

## Approach
Move only what is already pure. Keep every public import path working.

**The facade.** `fuente_datos.py` re-exports the same objects (identity, not copies). Its 8 production callers and 4 test modules keep working unchanged. `api.py:46` keeps its fail-fast `fuente_datos.actual()` at startup.

**The layer test.** `tests/test_arquitectura_capas.py` uses `ast` to check what each layer may import:

| Layer | Allowed imports |
|---|---|
| `dominio` | stdlib modules without I/O, `pydantic`, `cvserver.dominio` |
| `puertos` | `typing`, `dominio`, `puertos` |
| `aplicacion` (rule in place for when the layer exists) | no adapters, no I/O libraries |

Two guards stop the test from passing when it checks nothing:
- Each layer must contain at least one file.
- A synthetic violating module must be seen red.

**Options considered:**

| Option | For | Against |
|---|---|---|
| **`ast` guard (chosen)** | No new dependency. Same technique as `tests/test_match.py` and `tests/test_encaje_semantico.py`. Precise allowlists. | We maintain about 60 lines ourselves. |
| `import-linter` | Declarative contracts. | New dependency and config. It cannot tell stdlib modules with I/O from those without. |
| Big-bang move (all layers now) | Final shape in one go. | Far above 400 lines, risky to review, and it mixes moving code with redesigning it. |

## Affected areas
| Path | Impact |
|---|---|
| `cvserver/{__init__,composicion}.py`, `cvserver/dominio/`, `cvserver/puertos/` | New |
| `transiciones.py` → `cvserver/dominio/transiciones.py` | Moved |
| `fuente_datos.py` | Becomes a facade |
| `fuente_postgres.py`, `rutas_maquina.py`, `rutas_ofertas.py`, `repositorio_candidaturas.py`, `notion_acciones.py` | Import changes only |
| `tests/test_transiciones.py`, `tests/test_rutas_ofertas_estado_manual.py` | Import changes only |
| `tests/test_arquitectura_capas.py` | New |
| `scripts/hooks/pre-commit` | Fixed |

## Risks
| Risk | Likelihood | Mitigation |
|---|---|---|
| A `monkeypatch` on `fuente_datos.fuente` no longer reaches callers | Low | Callers still resolve the function through `fuente_datos`. Run the whole suite before the commit (`tests/test_puntuar_puerto.py`). |
| A new import cycle | Low | Adapters are imported lazily inside `fuente()`. `puertos` has no project imports. |
| The image misses the package | Low | `COPY . .` and `.dockerignore` do not exclude `cvserver/`. Smoke test with `import api`. |
| The layer test passes without checking anything | Medium | The two guards above: every layer must have files, and the synthetic violation must be seen red. |
| The hook fix blocks commits that were "green" before | Medium | Intended. The first run shows the real state of the suite. |

## Rollback
The change is pure refactoring plus one test and one hook fix, in a single PR with one commit per unit of work. Revert the PR, or revert individual commits. There is no data, schema or configuration to undo.

## Success criteria
- [x] The whole suite is green with `PYTHON_DOTENV_DISABLED=1` and no `DATABASE_URL`, and the test count is the same or higher.
- [x] `fuente_datos.fuente is cvserver.composicion.fuente`, and the same holds for the four contracts.
- [x] No root `transiciones.py` exists, and `rg "^import transiciones"` finds nothing.
- [x] Adding `import requests` to a `dominio` module turns `test_arquitectura_capas.py` red.
- [x] The pre-commit hook runs pytest from `.venv/bin/python`.
- [x] The diff is under 400 lines. Behaviour is unchanged: no route, Procfile or environment variable is touched.

## Review workload forecast
About 250-350 lines, single PR. Chained PRs recommended: No. 400-line budget risk: Low.
