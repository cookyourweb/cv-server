"""Print the current prompt hash (what prompts/versiones.json must hold) and one per piece.

    .venv/bin/python scripts/huella_prompts.py          # readable
    .venv/bin/python scripts/huella_prompts.py --json   # the manifest entry to paste
"""
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from prompts import versionado  # noqa: E402
import server  # noqa: E402

if __name__ == "__main__":
    if "--json" in sys.argv:
        entrada = {"huella": versionado.huella(server.PROMPT_PIEZAS),
                   "piezas": versionado.huellas_por_pieza(server.PROMPT_PIEZAS)}
        print(json.dumps({versionado.PROMPT_LABEL: entrada}, indent=2, sort_keys=True))
        sys.exit(0)
    print(f"label    {versionado.PROMPT_LABEL}")
    print(f"combined {versionado.huella(server.PROMPT_PIEZAS)}")
    for nombre in sorted(server.PROMPT_PIEZAS):
        print(f"  {nombre:<26} {versionado.huella({nombre: server.PROMPT_PIEZAS[nombre]})[:12]}")
