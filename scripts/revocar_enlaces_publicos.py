"""Find (and optionally revoke) the public `anyone` links left on generated CVs.

CVs uploaded before PR #17 still carry an `anyone` permission. By default this only
COUNTS them (dry run). With `--aplicar` it deletes that permission and nothing else:
the files stay in the folder and the owner keeps access.

Prints counts only: never file names, which contain people's names.

USAGE (from the repo root, with the venv and the .env of the service):
    python scripts/revocar_enlaces_publicos.py            # dry run
    python scripts/revocar_enlaces_publicos.py --aplicar  # revoke
"""
import argparse
import os
import sys

from dotenv import find_dotenv, load_dotenv

# Search from the working directory: the default searches from this script's folder.
load_dotenv(find_dotenv(usecwd=True))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import drive  # noqa: E402  (after load_dotenv: drive reads its settings at import)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--aplicar", action="store_true", help="revoke (default: dry run)")
    args = parser.parse_args(argv)

    service = drive.get_drive_service()
    publicos = drive.listar_cv_publicos(service, drive.FOLDER_CV_GENERADOS)
    print(f"Ficheros con enlace público: {len(publicos)}")
    if not args.aplicar:
        print("Modo prueba: no se ha cambiado nada. Usa --aplicar para revocar.")
        return 0
    revocados = drive.revocar_cv_publicos(service, publicos)
    print(f"Permisos públicos revocados: {revocados} de {len(publicos)}")
    return 0 if revocados == len(publicos) else 1


if __name__ == "__main__":
    sys.exit(main())
