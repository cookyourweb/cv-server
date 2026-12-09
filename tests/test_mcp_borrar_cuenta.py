"""`DELETE /cuenta` borra TAMBIEN lo del MCP remoto (J3.9, R28): trabajos, tokens y codigos.

La FK en cascada ya lo hacia; ahora se borra de forma explicita (como el resto de tablas) para que
no dependa solo de la FK, y se omite una tabla que aun no exista (0008/0009 sin aplicar en Neon).
"""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from repositorio import RepositorioDeUsuaria
from test_migracion_0001 import c, motor  # noqa: F401
from test_repositorio import _usuaria

pytestmark = pytest.mark.bd


def _con_datos_mcp(c, uid):  # noqa: F811
    ahora = datetime.now(timezone.utc)
    c.execute(text("INSERT INTO trabajos_cv (usuario_id, client_id, huella, estado) "
                   "VALUES (:u, 'cli', :h, 'listo')"), {"u": uid, "h": uuid.uuid4().hex})
    c.execute(text("INSERT INTO mcp_tokens (hash, tipo, familia_id, usuario_id, client_id, recurso, caduca_en) "
                   "VALUES (:h, 'acceso', :f, :u, 'cli', 'https://x/mcp', :c)"),
              {"h": uuid.uuid4().hex, "f": uuid.uuid4(), "u": uid, "c": ahora + timedelta(hours=1)})
    c.execute(text("INSERT INTO mcp_codigos (solicitud_hash, client_id, redirect_uri, code_challenge, recurso, "
                   "usuario_id, caduca_en) VALUES (:h, 'cli', 'https://a/cb', 'c', 'https://x/mcp', :u, :c)"),
              {"h": uuid.uuid4().hex, "u": uid, "c": ahora + timedelta(minutes=5)})


def _cuantos(c, tabla, uid):  # noqa: F811
    return c.execute(text(f"SELECT count(*) FROM {tabla} WHERE usuario_id=:u"), {"u": uid}).scalar_one()


class _Grabadora:
    """Envuelve la conexion y apunta las sentencias que se ejecutan, en orden."""

    def __init__(self, conexion):
        self._c, self.sql = conexion, []

    def execute(self, sentencia, *a, **k):
        self.sql.append(str(sentencia))
        return self._c.execute(sentencia, *a, **k)


def test_deleting_the_account_removes_her_jobs_tokens_and_codes_and_only_hers(c):
    a, b = _usuaria(c, "A"), _usuaria(c, "B")
    _con_datos_mcp(c, a)
    _con_datos_mcp(c, b)
    assert RepositorioDeUsuaria(c, a).borrar_cuenta() is True
    for tabla in ("trabajos_cv", "mcp_tokens", "mcp_codigos"):
        assert _cuantos(c, tabla, a) == 0, tabla
        assert _cuantos(c, tabla, b) == 1, tabla


def test_the_mcp_tables_are_deleted_explicitly_and_before_the_user_row(c):
    uid = _usuaria(c)
    grabadora = _Grabadora(c)
    RepositorioDeUsuaria(grabadora, uid).borrar_cuenta()
    borrados = [s for s in grabadora.sql if s.lstrip().upper().startswith("DELETE")]
    donde = {t: next(i for i, s in enumerate(borrados) if f"DELETE FROM {t} " in s)
             for t in ("trabajos_cv", "mcp_tokens", "mcp_codigos", "usuarios")}
    assert max(donde["trabajos_cv"], donde["mcp_tokens"], donde["mcp_codigos"]) < donde["usuarios"]


def test_a_missing_mcp_table_does_not_break_deleting_the_account(c, monkeypatch):
    """Antes de aplicar 0008/0009 en Neon esas tablas no existen: borrar la cuenta tiene que seguir andando."""
    import repositorio
    monkeypatch.setattr(repositorio, "TABLAS_MCP", ("tabla_que_no_existe", "trabajos_cv"))
    uid = _usuaria(c)
    _con_datos_mcp(c, uid)
    assert RepositorioDeUsuaria(c, uid).borrar_cuenta() is True
    assert _cuantos(c, "trabajos_cv", uid) == 0
