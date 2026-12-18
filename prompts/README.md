# Prompt version (CV and letter prompts)

**Source of truth: the constants in `server.py`.** `PROMPT_PIEZAS` lists everything the CV and
letter model receives: the four templates (`PROMPT_CV`, `PROMPT_CARTA`, `PROMPT_ESTRUCTURA_ES/EN`)
and the inline fragments spliced into them (`CONTEXTO_*`, `SALUDO_*`). Nothing is loaded from this
folder; the old `loader.py` and `v1/*.txt` snapshot were unused and have been removed.

## What the version is

`PROMPT_VERSION` = `<label>+<12 hex of the combined sha256>`, e.g. `v1+1a2b3c4d5e6f`. It is
the **version of the CV and letter prompts**. It does not cover the model (`modelo_usado` is
stored next to it) nor the user's own data.

It is returned as `prompt_version` by `/generar-cv` and `/generar-carta`, and stored with
`modelo_usado` in `trabajos_cv.resultado` (jsonb, no migration).

## How it is enforced

`versiones.json` maps each label to the full hash it had. `tests/test_prompt_version.py` requires
`versiones.json[PROMPT_LABEL]` to equal the hash of the current code. So editing any prompt or
fragment is **red** until you add a new label.

## Changing a prompt

1. Edit the constant in `server.py`. `git diff` it and confirm the change is intended.
2. Run `.venv/bin/python scripts/huella_prompts.py` (combined hash and one hash per piece).
3. Set a new `PROMPT_LABEL` in `versionado.py` (`v1` -> `v2`) and add `"v2": "<combined hash>"` to
   `versiones.json`. Keep the old entries as history.
4. Run the suite, including the evals (`evals/README.md`).

Follow-up (not done): eval results keyed by `prompt_version`.
