"""The developer's .env never reaches the tests, not even child processes.

Two tests start subprocesses that import api.py, whose load_dotenv() would read a local .env:
one even started a real uvicorn against the developer's database. Found by the reviewer agent.
"""
import os
import subprocess
import sys


def test_a_child_process_does_not_load_a_dotenv_file(tmp_path):
    (tmp_path / ".env").write_text("SOLO_EN_EL_DOTENV=si\n")
    codigo = "from dotenv import load_dotenv; load_dotenv(); import os; print(os.getenv('SOLO_EN_EL_DOTENV'))"

    salida = subprocess.run([sys.executable, "-c", codigo], cwd=tmp_path, env=dict(os.environ),
                            capture_output=True, text=True, timeout=60)

    assert salida.stdout.strip() == "None", salida.stdout + salida.stderr
