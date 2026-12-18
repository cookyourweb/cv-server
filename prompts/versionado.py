"""Version of the CV and letter prompts: a human label plus a hash of what the model receives.

The source of truth is `server.PROMPT_PIEZAS`: the four prompt templates AND the inline
fragments that are spliced into them (candidate context, letter context, greeting). This
module loads nothing; it only names that set.

- `PROMPT_LABEL` is the label a person moves when a prompt changes on purpose.
- `prompts/versiones.json` maps each label to the full hash it had. A test requires the
  manifest to match the code, so editing a prompt fails until a NEW label is added there.
  Old entries are kept as history.
"""
import hashlib

PROMPT_LABEL = "v1"


def huella(piezas: dict) -> str:
    """Full sha256 over (name, text) pairs, independent of dict order, unambiguous
    between neighbours (NUL-separated, so ("ab","c") and ("a","bc") differ)."""
    h = hashlib.sha256()
    for nombre in sorted(piezas):
        h.update(nombre.encode("utf-8") + b"\0" + piezas[nombre].encode("utf-8") + b"\0")
    return h.hexdigest()


def version_de(piezas: dict) -> str:
    """`<label>+<12 hex>`: what is stored next to every generation."""
    return f"{PROMPT_LABEL}+{huella(piezas)[:12]}"
