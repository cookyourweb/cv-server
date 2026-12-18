"""Prompt version: a human label plus a hash of what the model really receives.

The source of truth for the prompts is the constants in `server.py` (`PROMPT_CV`,
`PROMPT_CARTA`, `PROMPT_ESTRUCTURA_ES/EN`). This module does not load anything: it
only names the set. Two parts, on purpose:

- `PROMPT_VERSION` is the label a person bumps when a prompt changes on purpose.
- The hash is the mechanism: if a prompt is edited and the label is not bumped,
  `tests/test_prompt_version.py` goes red, because it pins the hashes.
"""
import hashlib

PROMPT_VERSION = "v1"


def version_de(plantillas: dict) -> str:
    """`<label>+<12 hex>` over the templates, independent of dict order."""
    h = hashlib.sha256()
    for nombre in sorted(plantillas):
        h.update(nombre.encode("utf-8") + b"\0" + plantillas[nombre].encode("utf-8") + b"\0")
    return f"{PROMPT_VERSION}+{h.hexdigest()[:12]}"
