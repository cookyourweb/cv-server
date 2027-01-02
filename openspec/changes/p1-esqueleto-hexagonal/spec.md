# Spec: hexagonal skeleton, first real slice (`p1-esqueleto-hexagonal`)

Describes WHAT must be true once the change is applied, not how it is built (that is the design).
RFC 2119 keywords: MUST = mandatory, SHOULD = recommended.
Base: `proposal.md`. No earlier spec exists for this domain.

## A. Layers

### R1. The package exposes domain, ports and composition
`cvserver` MUST contain `dominio`, `puertos` and a composition root, and MUST be importable by the deployed application.
- Given a clean process with no environment variables, when `api` is imported, then it succeeds.

### R2. The state machine lives in the domain
`transiciones` MUST exist only as `cvserver.dominio.transiciones`, with no shim at the root and unchanged behaviour.
- Given the repository, when it is searched, then there is no root `transiciones.py` and no import of the top-level name.
- Given the existing transition tests, when they run against the new path, then they pass with assertions unchanged.

### R3. Port contracts live in `puertos`
`FuenteUsuarias`, `FuenteOfertas`, `Fuente` and `AltaSinInvitacion` MUST be defined in `cvserver.puertos`, names and members unchanged. No adapter MAY import a contract from `fuente_datos`.
- Given a clean process, when `fuente_postgres` is imported first, then it succeeds without importing `fuente_datos` to obtain a contract.

### R4. The facade preserves identity and behaviour
`fuente_datos` MUST keep exporting `actual`, `fuente` and the four contracts as the SAME objects (`is`). Adapter imports MUST stay lazy.
- Given both modules, then `fuente_datos.fuente is cvserver.composicion.fuente`, and likewise for `actual` and the four contracts.
- Given `FUENTE_DATOS` unset, `postgres` or an unknown value, when `actual()` is called, then it returns `notion`, returns `postgres`, or raises `ValueError`.
- Given a test that replaces `fuente_datos.fuente`, when an existing caller resolves it, then the replacement is used.
- Given `cvserver.composicion` is imported, then no adapter module is loaded.

## B. Enforcement

### R5. Layer dependency rules are tested
A test MUST inspect every import statement (including function-local ones) of each module in a layer and fail on a disallowed one.

| Layer | May import |
|---|---|
| `dominio` | I/O-free standard library, `pydantic`, `cvserver.dominio` |
| `puertos` | `typing`, `cvserver.dominio`, `cvserver.puertos` |
| `aplicacion` (once it exists) | no adapters, no I/O libraries |

- Given `import requests` in a `dominio` module, when the suite runs, then the layer test is red.
- Given a `puertos` module importing `fuente_postgres`, then it is red.

### R6. The layer test cannot pass vacuously
- Given `dominio` or `puertos` with no module to check, then the test fails (`aplicacion` is exempt while absent).
- Given a synthetic violating source, when the checker analyses it, then a violation is reported.

## C. Commit gate

### R7. The pre-commit hook really runs the suite
The hook MUST prefer `.venv/bin/python`, and MUST NOT exit 0 without having run the suite. It MUST run it with `PYTHON_DOTENV_DISABLED=1` and without `DATABASE_URL`.
- Given a `.venv` interpreter whose test run fails, when the hook runs, then it exits non-zero.
- Given no interpreter with pytest, then it exits non-zero and says why.

### R8. The known snapshot drift is visible, not hidden
`test_el_snapshot_coincide_con_el_pdf_real` MUST be marked `pytest.mark.xfail(strict=True)` with a `reason` naming the drift and the follow-up `formato-cv-titulos-pdf`. It MUST NOT be skipped, deleted or weakened.
- Given the drifted PDF tool is present, then the test reports `xfailed`.
- Given the follow-up fixes the drift, then strict mode turns the run red until the marker is removed.
- Given the PDF tool is absent (CI), then the existing skip applies.

### R9. Account-count tests are independent of pre-existing rows
Both parameters of `test_without_oferta_id_and_two_users_the_answer_is_422`, and `test_an_unknown_offer_is_404_and_an_account_without_mailbox_422`, MUST be fixed inside P1, in test code only, with assertions unchanged. They MUST NOT be marked `xfail` or skipped, and MUST NOT persist changes to existing rows.
- Given a test database that already holds active accounts, when they run, then they pass.
- Given an empty test database (CI), then they pass.
- Given they still fail on an empty database, then the cause below is wrong: apply MUST stop and report.

## D. Invariants

### R10. No behaviour change
Routes, `Procfile`, Dockerfile, environment variables and production logic MUST NOT change, apart from imports and moved code.
- Given the whole suite (`PYTHON_DOTENV_DISABLED=1`, no `DATABASE_URL`), then there are zero failures, the only new `xfail` is R8, and no fewer tests are collected than before.
- The diff SHOULD stay under 400 lines, one commit per unit of work; R8 and R9 MUST land no later than R7.

## Notes: the four failures on `main`

Reported as verified on `main` on 31-Dec-2026. The causes come from reading the code; the tests were NOT re-run while writing this spec.

| Test | Root cause | Decision |
|---|---|---|
| snapshot vs real PDF tool | Confirmed by reading: the sibling tool's `SECCIONES` has two headings that the snapshot and `formato_cv.TITULOS_DE_SECCION` lack. Aligning them changes which headings DOCX rendering recognises. | R8 (`xfail`): behaviour change, out of scope |
| 422 with two users (`/generar-cv`) | Hypothesis: `exige_id()` counts ALL active accounts. In a non-empty test database the first request, expected 200, already sees two or more. | R9 (fix) |
| 422 with two users (`/generar-carta`) | Same. | R9 (fix) |
| unknown offer 404 / no mailbox 422 | Same: `assert exige_id() is False` assumes the only account is the one just created. | R9 (fix) |

`xfail(strict=True)` is wrong for the last three: on CI's empty database they would pass, and strict mode would turn CI red.

The hook runs the database tests whenever `DATABASE_URL_PRUEBAS` is configured. The expected target is the disposable local database (`scripts/bd-pruebas.sh`).
