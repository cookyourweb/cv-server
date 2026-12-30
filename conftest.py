"""Config de tests.

Ya no hace falta inyectar credenciales: desde el 28-ago-2026 los modulos se
importan sin ninguna variable de entorno. La validacion vive en `server.py` y
reporta las que faltan al arrancar, no al importar.

Ver `tests/test_modulos_sin_entorno.py`, que lo comprueba en un proceso limpio.
"""

import os
from pathlib import Path

import dotenv
import pytest

# Tests never read the developer's `.env`. `api.py` calls load_dotenv() on import, so whichever
# test imported it first copied every `.env` variable into os.environ for the rest of the run:
# INVITADAS_COMO_RESPALDO made two test_yo_modos tests fail locally, only after an API test, and
# never in CI, which has no `.env`. conftest loads before any test module, so this runs first.
# `dotenv_values` (read without touching the environment) keeps working for _url_del_entorno.
dotenv.load_dotenv = lambda *args, **kwargs: False
# Child processes (tests that start uvicorn or import api in a subprocess) run the real
# load_dotenv. python-dotenv >= 1.2 honours this switch, and they inherit it from os.environ.
os.environ["PYTHON_DOTENV_DISABLED"] = "1"


def _url_del_entorno(nombre: str) -> str:
    """A database URL: the environment first, then a local `.env` (never printed)."""
    url = os.getenv(nombre, "")
    if not url and (Path(__file__).parent / ".env").exists():
        from dotenv import dotenv_values

        url = dotenv_values(Path(__file__).parent / ".env").get(nombre) or ""
    return url


def _url_de_pruebas() -> str:
    return _url_del_entorno("DATABASE_URL_PRUEBAS")


def _destino(url: str) -> tuple:
    """Server and database a URL points at; credentials and query string do not count."""
    from urllib.parse import urlparse

    partes = urlparse(url)
    return ((partes.hostname or "").lower(), partes.port or 5432, partes.path.lstrip("/"))


def pytest_collection_finish(session):
    """Abort before any connection if a selected `bd` test would hit the service database.

    On 18-oct-2026 a local .env had DATABASE_URL_PRUEBAS equal to DATABASE_URL and every
    `bd` test ran against production. Runs after deselection, so `-m "not bd"` still works.
    """
    _guarda_destructiva(session)
    pruebas, servicio = _url_de_pruebas(), _url_del_entorno("DATABASE_URL")
    if not pruebas or not servicio or _destino(pruebas) != _destino(servicio):
        return
    if any("bd" in item.keywords for item in session.items):
        pytest.exit(
            "DATABASE_URL_PRUEBAS points at the same database as DATABASE_URL (the service "
            "database). Point it at a disposable database, such as a Neon branch, or run "
            'with -m "not bd".',
            returncode=3,
        )


def _es_local_o_ci(url: str) -> bool:
    """True when `url` is a loopback host or we run in CI (the service container)."""
    if os.getenv("CI") or os.getenv("GITHUB_ACTIONS"):
        return True
    return _destino(url)[0] in ("localhost", "127.0.0.1")


def _guarda_destructiva(session):
    """Abort if a destructive test would run against a non-local database (spec R34).

    The opt-in variable alone is not enough: with a remote DATABASE_URL_PRUEBAS a
    `downgrade base` would wipe a shared schema.
    """
    if os.getenv("ALLOW_DESTRUCTIVE_DB_TESTS") != "1":
        return
    pruebas = _url_de_pruebas()
    if not pruebas or _es_local_o_ci(pruebas):
        return
    if any("bd_destructiva" in item.keywords for item in session.items):
        pytest.exit(
            "Destructive DB tests refuse to run: DATABASE_URL_PRUEBAS is not a local database "
            "(host must be localhost or 127.0.0.1, or run in CI). Start one with "
            "scripts/bd-pruebas.sh up.",
            returncode=3,
        )


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "bd: needs a real PostgreSQL (DATABASE_URL_PRUEBAS); skipped when it is unset"
    )
    config.addinivalue_line(
        "markers",
        "bd_destructiva: drops schema objects (alembic downgrade base); "
        "skipped unless ALLOW_DESTRUCTIVE_DB_TESTS=1 is set in the environment",
    )


def pytest_collection_modifyitems(config, items):
    if not _url_de_pruebas():
        omitir = pytest.mark.skip(reason="DATABASE_URL_PRUEBAS is not set")
        for item in items:
            if "bd" in item.keywords:
                item.add_marker(omitir)
    if os.getenv("ALLOW_DESTRUCTIVE_DB_TESTS") != "1":
        omitir = pytest.mark.skip(
            reason="destructive DB test: set ALLOW_DESTRUCTIVE_DB_TESTS=1 (and point "
            "DATABASE_URL_PRUEBAS at a disposable database) to run it"
        )
        for item in items:
            if "bd_destructiva" in item.keywords:
                item.add_marker(omitir)


@pytest.fixture(scope="session")
def url_de_pruebas() -> str:
    return _url_de_pruebas()


@pytest.fixture(autouse=True)
def _sin_base_de_datos_de_servicio(monkeypatch):
    """No test may reach the service database by accident: the legacy (no database)
    mode is the default, and a test that wants a database sets DATABASE_URL itself."""
    monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.fixture(autouse=True)
def _limite_de_peticiones_limpio():
    """The per-IP request limit is process-wide state, and every test client comes from the same
    address. Without this, the suite would start getting 429s after 60 requests."""
    import limite_peticiones
    limite_peticiones.reiniciar()
    yield
    limite_peticiones.reiniciar()
