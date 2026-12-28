"""F1-5a: one port for the users, chosen by `FUENTE_DATOS` on every call (R17, D1, D12)."""
import contextlib
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

import api
import base_de_datos
import fuente_datos
import fuente_notion
import fuente_postgres
import notion
import server
from errores import CVError
from mcp_remoto import errores, servicios
from test_migracion_0001 import _usuario, c, motor  # noqa: F401

RAIZ = Path(__file__).resolve().parent.parent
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


@pytest.mark.parametrize("valor, arranca", [("postgress", False), ("postgres", True), ("", True)])
def test_the_service_does_not_start_with_an_unknown_value(valor, arranca):
    entorno = {**os.environ, "FUENTE_DATOS": valor}
    r = subprocess.run([sys.executable, "-c", "import api"], cwd=RAIZ, env=entorno, capture_output=True, text=True)
    assert (r.returncode == 0) is arranca, r.stderr[-500:]
    assert arranca or "FUENTE_DATOS must be" in r.stderr


@pytest.mark.parametrize("valor, esperado", [(None, "notion"), ("notion", "notion"), ("postgres", "postgres")])
def test_health_says_which_store_is_live(monkeypatch, valor, esperado):
    _poner(monkeypatch, valor)
    assert TestClient(api.app).get("/health").json()["fuente_datos"] == esperado
    assert server.app.test_client().get("/health").get_json()["fuente_datos"] == esperado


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
                      "activo": True, "rol": "frontend", "stack": ["react"], "modalidad": ["Remoto"],
                      "ciudades_hibrido": [], "ciudad": "Madrid", "salario_min": 40000, "email_cv": "", "perfil": "",
                      "telefono": "", "linkedin": "", "cv_master_url": "", "cv_master_url_es": "",
                      "cv_master_file_id": ""}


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


@pytest.mark.bd
def test_usuarios_route_lists_neon_accounts_in_both_apps(bd):
    uid, principal, _ = _cuenta(bd)
    for cuerpo in (TestClient(api.app).get("/usuarios", headers=CLAVE).json(),
                   server.app.test_client().get("/usuarios", headers=CLAVE).get_json()):
        assert cuerpo["ok"] is True and cuerpo["total"] == len(cuerpo["usuarios"])
        assert principal in [u["email"] for u in cuerpo["usuarios"]]


def test_the_raw_notion_format_does_not_exist_on_postgres(sin_notion):
    for respuesta in (TestClient(api.app).get("/usuarios?formato=notion", headers=CLAVE),
                      server.app.test_client().get("/usuarios?formato=notion", headers=CLAVE)):
        assert respuesta.status_code == 501


def _registro_en_ambas(email):
    cuerpo = {"email": email, "nombre": "Ana"}
    return (TestClient(api.app).post("/registro", json=cuerpo, headers=CLAVE),
            server.app.test_client().post("/registro", json=cuerpo, headers=CLAVE))


@pytest.mark.bd
def test_registering_an_existing_account_searches_without_notion(bd, monkeypatch):
    uid, principal, _ = _cuenta(bd)
    pedidas = []
    monkeypatch.setattr(server, "disparar_busqueda", lambda u: pedidas.append(u) or True)
    assert [r.status_code for r in _registro_en_ambas(principal)] == [200, 200]
    assert [server.payload_buscar_para_user(u)["user_id"] for u in pedidas] == [str(uid)] * 2


@pytest.mark.bd
def test_registering_an_unknown_mailbox_is_refused_and_writes_nothing(bd, monkeypatch):
    monkeypatch.setattr(server, "disparar_busqueda", _explota)
    contar = text("SELECT (SELECT count(*) FROM usuarios) + (SELECT count(*) FROM invitaciones)")
    antes = bd.execute(contar).scalar_one()
    assert [r.status_code for r in _registro_en_ambas(f"{uuid.uuid4().hex}@ejemplo.es")] == [409, 409]
    assert bd.execute(contar).scalar_one() == antes


def test_a_database_failure_is_a_generic_503_never_a_refusal(sin_notion, monkeypatch):
    def _rota():
        raise OperationalError("SELECT secret", {}, Exception("postgresql://user:password@host"))
    monkeypatch.setattr(base_de_datos, "transaccion", _rota)
    for respuesta in _registro_en_ambas("ana@ejemplo.es"):
        assert respuesta.status_code == 503
    with pytest.raises(CVError) as error:
        server.perfil_de("ana@ejemplo.es")
    assert (error.value.status, error.value.message) == (503, "servicio no disponible")


@pytest.mark.bd
@pytest.mark.parametrize("core", ["generar_cv_core", "generar_carta_core"])
def test_generating_for_an_unknown_mailbox_does_not_mention_notion(bd, monkeypatch, core):
    monkeypatch.setattr(server, "buscar_oferta_en_notion", lambda *a: None)
    with pytest.raises(CVError) as error:
        getattr(server, core)("nadie@ejemplo.es", "Acme", "Dev", "desc", "es")
    assert (error.value.status, error.value.message) == (404, "Usuario nadie@ejemplo.es no encontrado")


@pytest.mark.bd
def test_yo_uses_the_neon_account_only(bd):
    uid, principal, _ = _cuenta(bd, perfil=False)
    assert server._estado_del_perfil(uid, principal) == {"origen_master": None, "tiene_perfil": False}


@pytest.mark.bd
def test_mcp_finds_the_profile_in_neon(bd):
    _, principal, _ = _cuenta(bd)

    class _Motor:
        begin = staticmethod(lambda: contextlib.nullcontext(bd))

    buscar = servicios.construir_servicios(lambda: _Motor, {}).buscar_en_notion
    assert buscar(principal)["email"] == principal
    assert buscar("nadie@ejemplo.es") is None


def test_a_job_stored_with_the_old_profile_code_keeps_its_message():
    assert errores.mensaje_de_estado("fallido", codigo="sin_perfil_notion") == errores.mensaje("sin_perfil")
