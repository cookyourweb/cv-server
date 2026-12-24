"""El Procfile y el Dockerfile arrancan uvicorn con las banderas acordadas (R33).

Ojo: Render NO lee el Procfile (manda el Start Command del dashboard, ver CHANGELOG).
Este test protege el repo; el dashboard lo cambia Veronica a mano.
"""
import re
import shlex
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def _procfile():
    linea = (RAIZ / "Procfile").read_text().strip()
    assert linea.startswith("web: ")
    return shlex.split(linea[len("web: "):])


def test_procfile_starts_uvicorn_with_the_agreed_flags():
    cmd = _procfile()
    assert cmd[:2] == ["uvicorn", "api:app"]
    assert cmd[cmd.index("--host") + 1] == "0.0.0.0"
    assert cmd[cmd.index("--port") + 1] == "$PORT"
    assert cmd[cmd.index("--workers") + 1] == "1"
    assert cmd[cmd.index("--timeout-graceful-shutdown") + 1] == "20"


def test_procfile_does_not_trust_forwarded_headers_from_anyone():
    """--forwarded-allow-ips='*' let any client set request.client.host through X-Forwarded-For.

    Render's proxy has no published address range to trust instead, and nothing in the app
    needs the forwarded scheme or IP: the client IP comes from CF-Connecting-IP
    (limite_peticiones) and the OAuth URLs from configuration. So the socket address stays the
    proxy's: useless to identify a client, but impossible to forge.
    """
    cmd = _procfile()
    assert "--proxy-headers" not in cmd
    assert not any(a.startswith("--forwarded-allow-ips") for a in cmd)


def test_procfile_has_no_per_request_timeout():
    texto = (RAIZ / "Procfile").read_text()
    assert not re.search(r"--timeout(?!-graceful-shutdown)", texto)
    assert "gunicorn" not in texto


def test_dockerfile_uses_one_worker_and_graceful_shutdown():
    texto = (RAIZ / "Dockerfile").read_text()
    cmd = next(l for l in texto.splitlines() if l.startswith("CMD"))
    assert '"uvicorn", "api:app"' in cmd
    assert '"--workers", "1"' in cmd
    assert '"--timeout-graceful-shutdown", "20"' in cmd
    assert not re.search(r'"--timeout"', cmd)


def test_changelog_documents_the_dashboard_start_command_and_the_rollback():
    texto = (RAIZ / "CHANGELOG.md").read_text()
    assert ("uvicorn api:app --host 0.0.0.0 --port $PORT --workers 1 "
            "--timeout-graceful-shutdown 20") in texto
    comandos = [l for l in texto.splitlines() if "uvicorn api:app" in l]
    assert comandos and not any("--forwarded-allow-ips" in l for l in comandos)
    assert "gunicorn server:app --bind 0.0.0.0:$PORT --timeout 120" in texto
