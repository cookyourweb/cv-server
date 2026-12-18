# Prompts and their version

**Source of truth: the constants in `server.py`** (`PROMPT_CV`, `PROMPT_CARTA`,
`PROMPT_ESTRUCTURA_ES`, `PROMPT_ESTRUCTURA_EN`). They are what the model receives.

The `v1/*.txt` files in this folder are an **old, unused snapshot**: no code loads them
(`loader.py` is not imported anywhere) and they have drifted from the constants (for
example, the format blocks are now f-strings built from `formato_cv`, see #58). Do not
edit them expecting an effect. Removing them is a separate cleanup.

## How the version works

`versionado.py` derives `PROMPT_VERSION` = `<label>+<12 hex of sha256>` from the four
constants. `server.PROMPT_VERSION` is returned as `prompt_version` by `/generar-cv` and
`/generar-carta`, and stored in `trabajos_cv.resultado` (jsonb: no migration).

- The **label** (`versionado.PROMPT_VERSION`, now `v1`) is bumped by a person when a prompt
  changes on purpose.
- The **hash** is the mechanism: `tests/test_prompt_version.py` pins the full sha256 of each
  prompt, so editing a prompt without touching that test is red.

## Changing a prompt

1. Edit the constant in `server.py`.
2. Run the tests; the pinned-hash test fails. Update the hashes in `tests/test_prompt_version.py`.
3. Bump the label in `versionado.py` if the change is intentional behaviour (`v1` -> `v2`).
4. Run the eval suite (`tests/test_evals_guardrails.py`, see `evals/README.md`).

TODO: store eval results keyed by `prompt_version` (needs a place to keep them; not trivial).
