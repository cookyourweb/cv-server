"""The pre-commit hook must run the suite, or refuse the commit (spec R7).

Hermetic: every case runs the real hook inside a throwaway `git init` repository, with
fake interpreters that record how they were called instead of running anything.
"""
import os
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parent.parent / "scripts" / "hooks" / "pre-commit"

# Git exports GIT_DIR, GIT_INDEX_FILE and friends to hooks. This suite runs inside one, so
# they are dropped: otherwise `git init` below would act on the committing repository.
SIN_GIT = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _interpreter(ruta: Path, registro: Path, *, pytest_instalado=True, suite=0) -> None:
    """A fake python: answers `-c "import pytest"` and logs every `-m ...` run."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(
        "#!/usr/bin/env bash\n"
        f'if [ "$1" = "-c" ]; then exit {0 if pytest_instalado else 1}; fi\n'
        "{\n"
        f'  echo "interpreter={ruta.parent.parent.name}"\n'
        '  echo "args=$*"\n'
        '  echo "dotenv=${PYTHON_DOTENV_DISABLED-unset}"\n'
        '  echo "database=${DATABASE_URL-unset}"\n'
        '  echo "git_dir=${GIT_DIR-unset}"\n'
        '  echo "git_index=${GIT_INDEX_FILE-unset}"\n'
        f'}} >> "{registro}"\n'
        f"exit {suite}\n"
    )
    ruta.chmod(0o755)


@pytest.fixture
def repo(tmp_path):
    raiz = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(raiz)], check=True, env=SIN_GIT)
    return raiz


@pytest.fixture
def registro(tmp_path):
    return tmp_path / "calls.log"


@pytest.fixture
def correr(repo, tmp_path, registro):
    # A `python3` first on PATH proves the hook never falls back to the system interpreter.
    _interpreter(tmp_path / "system" / "bin" / "python3", registro)

    def _correr(**extra):
        env = {**SIN_GIT, "PATH": f"{tmp_path / 'system' / 'bin'}{os.pathsep}{os.environ['PATH']}",
               "DATABASE_URL": "postgresql://service.invalid/db", **extra}
        env.pop("PYTHON_DOTENV_DISABLED", None)
        return subprocess.run([str(HOOK)], cwd=repo, env=env, capture_output=True, text=True, timeout=60)

    return _correr


def _llamadas(registro: Path) -> dict:
    return dict(linea.split("=", 1) for linea in registro.read_text().splitlines())


def test_dot_venv_wins_and_runs_pytest_with_an_isolated_environment(repo, registro, correr):
    _interpreter(repo / ".venv" / "bin" / "python", registro)
    _interpreter(repo / "venv" / "bin" / "python", registro)
    r = correr()
    assert r.returncode == 0, r.stderr
    llamada = _llamadas(registro)
    assert llamada["interpreter"] == ".venv"
    assert llamada["args"].startswith("-m pytest")
    assert (llamada["dotenv"], llamada["database"]) == ("1", "unset")


def test_venv_is_used_when_there_is_no_dot_venv(repo, registro, correr):
    _interpreter(repo / "venv" / "bin" / "python", registro)
    r = correr()
    assert r.returncode == 0, r.stderr
    assert _llamadas(registro)["interpreter"] == "venv"


def test_the_suite_does_not_inherit_the_committing_repository(repo, registro, correr):
    _interpreter(repo / ".venv" / "bin" / "python", registro)
    r = correr(GIT_DIR=str(repo / ".git"), GIT_INDEX_FILE=str(repo / ".git" / "index"))
    assert r.returncode == 0, r.stderr
    llamada = _llamadas(registro)
    assert (llamada["git_dir"], llamada["git_index"]) == ("unset", "unset")


def test_without_a_project_interpreter_the_commit_is_refused(registro, correr):
    r = correr()
    assert r.returncode != 0
    assert ".venv/bin/python" in r.stderr
    assert not registro.exists()


def test_without_pytest_the_commit_is_refused(repo, registro, correr):
    _interpreter(repo / ".venv" / "bin" / "python", registro, pytest_instalado=False)
    r = correr()
    assert r.returncode != 0
    assert "pytest" in r.stderr
    assert not registro.exists()


def test_a_failing_suite_aborts_the_commit(repo, registro, correr):
    _interpreter(repo / ".venv" / "bin" / "python", registro, suite=1)
    r = correr()
    assert r.returncode != 0
    assert _llamadas(registro)["interpreter"] == ".venv"
