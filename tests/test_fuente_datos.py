"""F1-5a: one port for the users, chosen by `FUENTE_DATOS` on every call (R17, D1, D12)."""
import contextlib
import uuid

import pytest
from sqlalchemy import text

import base_de_datos
import fuente_datos
import fuente_notion
import fuente_postgres
import notion
import server
from test_migracion_0001 import _usuario, c, motor  # noqa: F401

CLAVE = {"X-Clave-Maquina": "clave-de-prueba"}
ADAPTADORES = {None: fuente_notion.UsuariasNotion, "": fuente_notion.UsuariasNotion,
               "notion": fuente_notion.UsuariasNotion, "postgres": fuente_postgres.UsuariasPostgres}


def _poner(monkeypatch, valor):
    if valor is None:
        monkeypatch.delenv("FUENTE_DATOS", raising=False)
    else:
        monkeypatch.setenv("FUENTE_DATOS", valor)


# --- the switch ----------------------------------------------------------------------------------

def test_the_switch_is_read_on_every_call(monkeypatch):
    for valor in ("postgres", "notion", "postgres", None, "postgres", ""):
        _poner(monkeypatch, valor)
        assert type(fuente_datos.fuente().usuarias) is ADAPTADORES[valor], valor


@pytest.mark.parametrize("valor", ["postgress", "Postgres", "sheets"])
def test_an_unknown_value_is_an_error_with_a_clear_message(monkeypatch, valor):
    _poner(monkeypatch, valor)
    with pytest.raises(ValueError, match="FUENTE_DATOS must be 'notion' or 'postgres'"):
        fuente_datos.fuente()


# --- postgres never touches Notion ----------------------------------------------------------------

def _explota(*_a, **_kw):
    raise AssertionError("Notion was called with FUENTE_DATOS=postgres")


class _SinRed:
    def __getattr__(self, _nombre):
        return _explota


@pytest.fixture
def sin_notion(monkeypatch):
    monkeypatch.setenv("FUENTE_DATOS", "postgres")
    monkeypatch.setattr(notion, "requests", _SinRed())
    for modulo in (notion, server):
        for nombre in ("buscar_usuario_por_email", "paginas_usuarios_activos", "crear_usuario_en_notion"):
            monkeypatch.setattr(modulo, nombre, _explota)
    monkeypatch.setattr(server, "CLAVE_MAQUINA", CLAVE["X-Clave-Maquina"])


@pytest.fixture
def bd(c, monkeypatch, sin_notion):  # noqa: F811
    monkeypatch.setattr(base_de_datos, "transaccion", lambda: contextlib.nullcontext(c))
    return c


def _cuenta(c, *, perfil=True, nombre="Ana"):  # noqa: F811
    """An account with a primary and a second mailbox; returns (id, primary, second)."""
    uid = _usuario(c)
    sufijo = uuid.uuid4().hex[:8]
    principal, segundo = f"p{sufijo}@ejemplo.es", f"s{sufijo}@ejemplo.es"
    c.execute(text("UPDATE usuarios SET nombre = :n WHERE id = :u"), {"n": nombre, "u": uid})
    for email, es_principal in ((principal, True), (segundo, False)):
        c.execute(text("INSERT INTO usuario_emails (email, usuario_id, principal) VALUES (:e, :u, :p)"),
                  {"e": email, "u": uid, "p": es_principal})
    if perfil:
        c.execute(text("INSERT INTO perfil (usuario_id, rol, stack, modalidad, ubicacion, salario_min) "
                       "VALUES (:u, 'frontend', ARRAY['react'], ARRAY['remoto'], 'Madrid', 40000)"), {"u": uid})
    return uid, principal, segundo


@pytest.mark.bd
def test_perfil_por_email_reads_neon_by_any_mailbox(bd):
    uid, principal, segundo = _cuenta(bd)
    perfil = fuente_datos.fuente().usuarias.perfil_por_email(f"  {segundo.upper()} ")
    assert perfil == {"user_id": str(uid), "notion_id": "", "nombre": "Ana", "email": principal,
                      "activo": True, "rol": "frontend", "stack": ["react"], "modalidad": ["remoto"],
                      "ciudad": "Madrid", "salario_min": 40000}


@pytest.mark.bd
def test_an_account_without_profile_is_a_user_and_an_unknown_mailbox_is_not(bd):
    uid, principal, _ = _cuenta(bd, perfil=False, nombre=None)
    usuarias = fuente_datos.fuente().usuarias
    perfil = usuarias.perfil_por_email(principal)
    assert (perfil["user_id"], perfil["nombre"], perfil["stack"]) == (str(uid), "", [])
    assert usuarias.perfil_por_email(f"{uuid.uuid4().hex}@ejemplo.es") is None
    assert usuarias.perfil_por_email("") is None


@pytest.mark.bd
def test_activas_lists_each_account_once_by_its_primary_mailbox(bd):
    uid, principal, _ = _cuenta(bd)
    mias = [u for u in fuente_datos.fuente().usuarias.activas() if u["id"] == str(uid)]
    assert mias == [{"id": str(uid), "nombre": "Ana", "email": principal, "activo": True}]


@pytest.mark.bd
def test_the_port_cannot_create_an_account_from_a_form(bd):
    with pytest.raises(fuente_datos.AltaSinInvitacion):
        fuente_datos.fuente().usuarias.crear({"email": "ana@ejemplo.es"})
