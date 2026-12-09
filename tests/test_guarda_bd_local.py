"""Destructive DB tests only run against a LOCAL (or CI) database (spec R34).

`ALLOW_DESTRUCTIVE_DB_TESTS=1` is not enough: if DATABASE_URL_PRUEBAS points at a
remote host, a `downgrade base` would wipe somebody else's schema. The session must
abort before any connection unless the host is localhost/127.0.0.1 or we are in CI.
"""
import os
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DESTRUCTIVO = "tests/test_migracion_0001.py::test_upgrade_downgrade_upgrade_is_clean"
REMOTA = "postgresql://owner:secret@db.example.test:5432/neondb?sslmode=require"
MENSAJE = "not a local database"


def _pytest(url, **extra):
    entorno = {k: v for k, v in os.environ.items()
               if k not in ("CI", "GITHUB_ACTIONS", "DATABASE_URL", "DATABASE_URL_PRUEBAS")}
    entorno.update({"ALLOW_DESTRUCTIVE_DB_TESTS": "1", "DATABASE_URL_PRUEBAS": url, **extra})
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", DESTRUCTIVO],
        cwd=RAIZ, env=entorno, capture_output=True, text=True, timeout=120,
    )


def test_aborts_when_the_destructive_test_targets_a_remote_host():
    r = _pytest(REMOTA)
    assert r.returncode != 0
    assert MENSAJE in r.stdout + r.stderr


def test_aborts_for_a_lookalike_host():
    r = _pytest("postgresql://u:p@localhost.evil.test:5432/x")
    assert MENSAJE in r.stdout + r.stderr


def test_does_not_abort_for_localhost_or_loopback():
    for host in ("localhost", "127.0.0.1"):
        # Port 1 refuses the connection: the test fails later, but NOT by our guard.
        r = _pytest(f"postgresql://u:p@{host}:1/x")
        assert MENSAJE not in r.stdout + r.stderr, host


def test_does_not_abort_in_ci_even_with_a_service_host():
    r = _pytest("postgresql://u:p@postgres-service:1/x", CI="true")
    assert MENSAJE not in r.stdout + r.stderr


def test_remote_host_is_fine_when_no_destructive_test_is_selected():
    """The guard must not punish the plain `bd` tests: it is about destruction only."""
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "tests/test_encaje_semantico.py"],
        cwd=RAIZ, capture_output=True, text=True, timeout=120,
        env={**{k: v for k, v in os.environ.items() if k not in ("CI", "GITHUB_ACTIONS")},
             "ALLOW_DESTRUCTIVE_DB_TESTS": "1", "DATABASE_URL_PRUEBAS": REMOTA},
    )
    assert MENSAJE not in r.stdout + r.stderr
