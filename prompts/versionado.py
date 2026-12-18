"""Version of the CV and letter prompts: a human label plus a hash of what the model receives.

The source of truth is `server.PROMPT_PIEZAS`: the four prompt templates AND the inline
fragments that are spliced into them (candidate context, letter context, greeting). This
module loads nothing; it only names that set.

- `PROMPT_LABEL` is the label a person moves when a prompt changes on purpose.
- `prompts/versiones.json` maps each label to the full hash it had and one short hash per
  piece. A test requires the manifest to match the code, so editing a prompt fails until a
  NEW label is added there, and the failure names the pieces that changed. Old entries are
  kept as history.
- `prompts/CHANGELOG.md` says, for every label, what changed and why (a test requires it).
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


def huellas_por_pieza(piezas: dict) -> dict:
    """Short hash of each piece on its own, to tell which one changed."""
    return {nombre: huella({nombre: texto})[:12] for nombre, texto in piezas.items()}


def piezas_cambiadas(registradas: dict, actuales: dict) -> list[str]:
    """Readable diff between two per-piece hash maps: `NAME (changed|added|removed)`."""
    cambios = []
    for nombre in sorted(set(registradas) | set(actuales)):
        if nombre not in actuales:
            cambios.append(f"{nombre} (removed)")
        elif nombre not in registradas:
            cambios.append(f"{nombre} (added)")
        elif registradas[nombre] != actuales[nombre]:
            cambios.append(f"{nombre} (changed)")
    return cambios
