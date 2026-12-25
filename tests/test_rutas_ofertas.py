"""Panel read API (F1-8a, R25/R8): /candidaturas, /candidaturas/eliminadas, /opciones.

Real Google-style JWTs signed with a test key go through the real `get_current_user`; two users
share one catalogue offer, so any missing owner filter shows the other one's data.
"""
import contextlib
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

import api
import base_de_datos
import server
from autenticacion import ClavesPublicas, ConfiguracionOIDC
from catalogo_ofertas import CatalogoOfertas
from repositorio_candidaturas import RepositorioCandidaturas
from test_autenticacion import AUDIENCIA, EMISOR, Descargador, Reloj, _bearer, _jwks, par_a  # noqa: F401
from test_migracion_0001 import c, motor  # noqa: F401

RUTAS = ("/candidaturas", "/candidaturas/eliminadas", "/opciones")
PANEL = "https://panel.ejemplo"


@pytest.fixture
def cliente(monkeypatch, par_a):  # noqa: F811
    monkeypatch.setattr(server, "CONFIG_OIDC", ConfiguracionOIDC(AUDIENCIA, (EMISOR,), "https://jwks", frozenset()))
    monkeypatch.setattr(server, "CLAVES", ClavesPublicas("https://jwks", Descargador(_jwks(k1=par_a[0])), reloj=Reloj()))
    monkeypatch.setattr(server, "ORIGENES_PERMITIDOS", [PANEL])
    return TestClient(api.app)


@pytest.mark.parametrize("cabeceras", [{}, {"Authorization": "Bearer basura"}])
@pytest.mark.parametrize("ruta", RUTAS)
def test_without_a_valid_token_it_is_401(cliente, ruta, cabeceras):
    assert cliente.get(ruta, headers=cabeceras).status_code == 401


@pytest.mark.parametrize("ruta", RUTAS)
def test_the_panel_origin_gets_cors(cliente, ruta):
    r = cliente.options(ruta, headers={"Origin": PANEL, "Access-Control-Request-Method": "GET"})
    assert r.headers["Access-Control-Allow-Origin"] == PANEL
    assert r.headers["Access-Control-Allow-Headers"] == "Authorization, Content-Type"


# --- with a database ----------------------------------------------------------------------------

@pytest.fixture
def bd(c, monkeypatch):  # noqa: F811
    """The app talks to the rolled-back test connection."""
    monkeypatch.setattr(base_de_datos, "configurada", lambda: True)
    monkeypatch.setattr(base_de_datos, "transaccion", lambda: contextlib.nullcontext(c))
    return c


def _cuenta(c, par, sub):  # noqa: F811
    """A user with a mailbox: (id, repository, auth header)."""
    email = f"{sub}@ejemplo.es"
    uid = c.execute(text("INSERT INTO usuarios (emisor, sub, nombre) VALUES (:i, :s, :s) RETURNING id"),
                    {"i": EMISOR, "s": sub}).scalar_one()
    c.execute(text("INSERT INTO usuario_emails (email, usuario_id, principal) VALUES (:e, :u, true)"),
              {"e": email, "u": uid})
    return uid, RepositorioCandidaturas(c, uid), {"Authorization": _bearer(par, sub=sub, email=email)}


def _documento(c, uid, candidatura, tipo, **campos):  # noqa: F811
    valores = {"u": uid, "c": candidatura, "t": tipo, "l": None, "n": None, "x": None, "a": False, **campos}
    c.execute(text("INSERT INTO documentos (usuario_id, candidatura_id, tipo, link_drive, nombre, texto, aviso_autonoma) "
                   "VALUES (:u, :c, :t, :l, :n, :x, :a)"), valores)


def _postularse(c, uid, repo, fila, marca):  # noqa: F811
    """Application, documents and company-sending event, all tagged with the owner's mark."""
    candidatura = repo.registrar_candidatura(fila, via_envio=f"via-{marca}", modo_contratacion=f"modo-{marca}",
                                             fecha_envio="2026-10-01", email_enviado=f"{marca}@empresa.test")
    _documento(c, uid, candidatura, "cv", l=f"https://cv.test/{marca}", n=f"cv-{marca}")
    _documento(c, uid, candidatura, "carta", x=f"carta-{marca}", a=True)
    c.execute(text("INSERT INTO eventos (usuario_id, candidatura_id, tipo, fecha) "
                   "VALUES (:u, :c, 'enviado_empresa', '2026-10-03')"), {"u": uid, "c": candidatura})


@pytest.fixture
def dos(bd, par_a):  # noqa: F811
    """A and B hold the SAME catalogue offer, each with her own data and her own deleted offer."""
    catalogo = CatalogoOfertas(bd)
    compartida, _ = catalogo.obtener_o_crear(
        f"https://acme.test/{uuid.uuid4().hex}", "Acme", "Dev", descripcion="Desc", ubicacion="Madrid",
        modalidad="Remoto", salario_publicado="50k", tipo_contrato="Indefinido", idioma="en",
        fecha_publicacion="2026-09-01", contacto_nombre="Eva", contacto_email="eva@acme.test",
        contacto_telefono="600")
    cuentas = {}
    for marca in ("a", "b"):
        uid, repo, auth = _cuenta(bd, par_a, f"user-{marca}")
        fila, _ = repo.crear_fila(compartida)
        repo.transicion(fila, ["Pendiente"], "Enviado a empresa")
        repo.editar(fila, notas=f"nota-{marca}", fase=f"fase-{marca}", formato_tecnico=f"formato-{marca}",
                    seguimiento="2026-10-10", verificada=True)
        _postularse(bd, uid, repo, fila, marca)
        borrada, _ = catalogo.obtener_o_crear(f"https://acme.test/{marca}-borrada", f"Borrada-{marca}", "QA")
        fila_borrada, _ = repo.crear_fila(borrada)
        assert repo.eliminar(fila_borrada)
        cuentas[marca] = {"uid": uid, "fila": fila, "borrada": fila_borrada, "auth": auth}
    return cuentas


@pytest.mark.bd
def test_the_list_has_the_panel_record_of_her_own_rows_only(cliente, dos, bd):
    bd.execute(text("UPDATE ofertas_usuaria SET correcciones = CAST(:j AS jsonb) WHERE id = :i"),
               {"j": json.dumps({"puesto": "Senior Dev"}), "i": dos["a"]["fila"]})
    r = cliente.get("/candidaturas", headers=dos["a"]["auth"])
    assert r.status_code == 200
    [registro] = r.json()
    assert registro.pop("creada")
    assert registro.pop("enlace").startswith("https://acme.test/")
    assert registro == {
        "id": dos["a"]["fila"], "empresa": "Acme", "puesto": "Senior Dev", "estado": "Enviado a empresa",
        "idioma": "en", "descripcion": "Desc", "ubicacion": "Madrid", "modalidad": "Remoto", "salario": "50k",
        "tipoContrato": "Indefinido", "fechaPublicacion": "2026-09-01", "nombreContacto": "Eva",
        "emailEmpresa": "eva@acme.test", "telefonoContacto": "600", "notas": "nota-a", "fase": "fase-a",
        "formatoTecnico": "formato-a", "seguimiento": "2026-10-10", "verificada": True, "viaEnvio": "via-a",
        "modoContratacion": "modo-a", "fechaEnvio": "2026-10-03", "emailEnviado": "a@empresa.test",
        "cv": "https://cv.test/a", "cvUsado": "cv-a", "carta": "carta-a", "avisoAutonoma": True}


@pytest.mark.bd
def test_the_other_user_sees_her_own_data_on_the_shared_offer(cliente, dos):
    r = cliente.get("/candidaturas", headers=dos["b"]["auth"])
    [registro] = r.json()
    assert (registro["id"], registro["notas"], registro["carta"]) == (dos["b"]["fila"], "nota-b", "carta-b")
    assert not [v for v in registro.values() if str(v).endswith("-a")]


@pytest.mark.bd
def test_a_user_with_nothing_gets_empty_answers(cliente, dos, bd, par_a):  # noqa: F811
    auth = _cuenta(bd, par_a, "nueva")[2]
    assert cliente.get("/candidaturas", headers=auth).json() == []
    assert cliente.get("/candidaturas/eliminadas", headers=auth).json() == []
    assert cliente.get("/opciones", headers=auth).json() == {
        "modalidad": ["Remoto", "Hibrido", "Presencial"], "fase": [], "formatoTecnico": [],
        "viaEnvio": [], "modoContratacion": []}


@pytest.mark.bd
def test_deleted_offers_are_hers_only_in_both_stored_shapes(cliente, dos, bd):
    importada = {"id": "0" * 32, "empresa": "Vieja", "puesto": "Dev", "estado": "Descartado"}
    for marca, registro in (("a", importada), ("b", {**importada, "empresa": "Vieja-b"})):
        bd.execute(text("INSERT INTO huellas_eliminadas (usuario_id, url_normalizada, copia, eliminada_en) "
                        "VALUES (:u, :l, CAST(:c AS jsonb), '2026-01-02T03:04:05+00')"),
                   {"u": dos[marca]["uid"], "l": f"vieja.test/{marca}", "c": json.dumps(registro)})
    r = cliente.get("/candidaturas/eliminadas", headers=dos["a"]["auth"])
    assert r.status_code == 200
    reciente, vieja = r.json()  # newest first
    assert vieja["registro"] == importada and vieja["cuando"].startswith("2026-01-02T")
    assert reciente["cuando"]
    assert {k: reciente["registro"][k] for k in ("id", "empresa", "puesto", "estado")} == {
        "id": dos["a"]["borrada"], "empresa": "Borrada-a", "puesto": "QA", "estado": "Pendiente"}


@pytest.mark.bd
def test_the_options_are_the_values_she_already_uses(cliente, dos):
    assert cliente.get("/opciones", headers=dos["a"]["auth"]).json() == {
        "modalidad": ["Remoto", "Hibrido", "Presencial"], "fase": ["fase-a"], "formatoTecnico": ["formato-a"],
        "viaEnvio": ["via-a"], "modoContratacion": ["modo-a"]}


@pytest.mark.parametrize("ruta", RUTAS)
def test_a_database_failure_is_a_generic_503(cliente, monkeypatch, ruta):
    def _rota():
        raise OperationalError("SELECT secret", {}, Exception("postgresql://user:password@host"))

    api.app.dependency_overrides[api.get_current_user] = lambda: (None, "u1")
    monkeypatch.setattr(base_de_datos, "configurada", lambda: True)
    monkeypatch.setattr(base_de_datos, "transaccion", _rota)
    try:
        r = cliente.get(ruta)
    finally:
        api.app.dependency_overrides.clear()
    assert r.status_code == 503
    assert r.json() == {"ok": False, "error": "servicio no disponible"}


@pytest.mark.parametrize("ruta", RUTAS)
def test_without_an_owner_it_never_answers_an_empty_list(cliente, ruta):
    api.app.dependency_overrides[api.get_current_user] = lambda: (None, None)
    try:
        assert cliente.get(ruta).status_code == 503
    finally:
        api.app.dependency_overrides.clear()
