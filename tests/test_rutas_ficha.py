"""GET/PATCH /cuenta/ficha (D35): what the system copied, she can read and change by hand."""
import contextlib
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import api
import base_de_datos
import cuota
import server
import usuarias
from repositorio import RepositorioDeUsuaria
from test_migracion_0001 import _usuario, c, motor  # noqa: F401

RUTA = "/cuenta/ficha"
DUENA, INVITADA = "duena@ejemplo.es", "invitada@ejemplo.es"
VACIA = {"nombre_cv": None, "email_cv": None, "telefono": None, "linkedin": None, "perfil": None,
         "cv_master_url": None, "cv_master_url_es": None, "evitar": None, "activo": True,
         "puede_enlazar_drive": True}


@pytest.fixture(autouse=True)
def _una_duena(monkeypatch):
    monkeypatch.setattr(cuota, "exentas", lambda: {DUENA})


@contextlib.contextmanager
def _como(uid, email=DUENA):
    api.app.dependency_overrides[api.get_current_user] = lambda: (SimpleNamespace(email=email), uid)
    try:
        yield TestClient(api.app)
    finally:
        api.app.dependency_overrides.clear()


@pytest.fixture
def sin_bd(monkeypatch):
    """A database that must not be reached: validation answers first."""
    def _explota():
        raise AssertionError("the database must not be touched")
    monkeypatch.setattr(base_de_datos, "configurada", lambda: True)
    monkeypatch.setattr(base_de_datos, "transaccion", _explota)


@pytest.fixture
def bd(c, monkeypatch):  # noqa: F811
    monkeypatch.setattr(base_de_datos, "configurada", lambda: True)
    monkeypatch.setattr(base_de_datos, "transaccion", lambda: contextlib.nullcontext(c))
    return c


@pytest.mark.parametrize("campo, valor", [
    ("linkedin", "ftp://x.test/a"), ("linkedin", "javascript:alert(1)"), ("linkedin", "linkedin.com/in/a"),
    ("cv_master_url", "https://"), ("cv_master_url_es", "https://a b.test"),
    ("cv_master_url", "https://x.test/" + "a" * 2000), ("linkedin", 5), ("linkedin", "https://[mal"),
    ("email_cv", "no-es-un-correo"), ("email_cv", "a@b"), ("email_cv", "a" * 250 + "@x.es"),
    ("telefono", "6" * 101), ("nombre_cv", "a" * 201), ("perfil", "a" * 10001), ("perfil", ["a"]),
    ("evitar", ["banca"]), ("evitar", 1), ("evitar", "a" * 4001), ("activo", "si"), ("activo", None),
])
def test_an_invalid_value_is_a_400_that_names_the_field_and_not_the_value(sin_bd, campo, valor):
    with _como(uuid.uuid4()) as cliente:
        respuesta = cliente.patch(RUTA, json={campo: valor})
    assert respuesta.status_code == 400
    assert respuesta.json()["error"].startswith(f"{campo}:")
    assert str(valor) not in respuesta.text


@pytest.mark.parametrize("cuerpo", [{}, {"usuario_id": "x"}, {"telefono": "1", "cv_master_file_id": "y"}])
def test_an_empty_or_unknown_change_is_a_400(sin_bd, cuerpo):
    with _como(uuid.uuid4()) as cliente:
        assert cliente.patch(RUTA, json=cuerpo).status_code == 400


@pytest.mark.parametrize("campo", ["cv_master_url", "cv_master_url_es"])
def test_only_an_owner_account_can_point_at_a_drive_file(sin_bd, campo):
    """The server reads that file with the owner's Google credentials: an invited user could
    name a file that is not hers. She uploads her master instead (POST /cv)."""
    with _como(uuid.uuid4(), INVITADA) as cliente:
        respuesta = cliente.patch(RUTA, json={campo: "https://docs.google.com/d/AJENO/edit"})
    assert respuesta.status_code == 400 and respuesta.json()["error"].startswith(f"{campo}:")
    assert "AJENO" not in respuesta.text


@pytest.mark.bd
def test_an_invited_user_can_still_clear_the_link_and_edit_the_rest(bd):
    with _como(_usuario(bd), INVITADA) as cliente:
        assert cliente.patch(RUTA, json={"cv_master_url": "", "telefono": "1"}).status_code == 200


@pytest.mark.parametrize("metodo", ["get", "patch"])
def test_without_a_token_it_is_a_401(sin_bd, metodo):
    opciones = {"json": {"telefono": "1"}} if metodo == "patch" else {}
    assert getattr(TestClient(api.app), metodo)(RUTA, **opciones).status_code == 401


def test_the_panel_can_call_it_from_the_browser():
    assert server._RUTAS_CON_CORS.match(RUTA)


@pytest.mark.bd
def test_a_new_account_reads_an_empty_record(bd):
    with _como(_usuario(bd)) as cliente:
        respuesta = cliente.get(RUTA)
    assert (respuesta.status_code, respuesta.json()) == (200, VACIA)


@pytest.mark.bd
@pytest.mark.parametrize("metodo", ["get", "patch"])
def test_an_account_that_no_longer_exists_is_a_404(bd, metodo):
    with _como(uuid.uuid4()) as cliente:
        opciones = {"json": {"telefono": "1"}} if metodo == "patch" else {}
        assert getattr(cliente, metodo)(RUTA, **opciones).status_code == 404


@pytest.mark.bd
def test_a_patch_changes_only_what_it_names_and_only_hers(bd):
    uid, otra = _usuario(bd), _usuario(bd)
    cambios = {"nombre_cv": " Ana Ruiz ", "email_cv": "cv@ejemplo.es", "linkedin": "https://linkedin.com/in/a",
               "cv_master_url": "http://drive.test/d/X", "perfil": "Lead", "activo": False}
    with _como(uid) as cliente:
        assert cliente.patch(RUTA, json=cambios).status_code == 200
        respuesta = cliente.patch(RUTA, json={"telefono": "600", "linkedin": ""})
        assert respuesta.json() == {"ok": True, "campos": ["linkedin", "telefono"]}
        assert cliente.get(RUTA).json() == {**VACIA, **cambios, "nombre_cv": "Ana Ruiz", "telefono": "600",
                                            "linkedin": None}
    with _como(otra) as cliente:
        assert cliente.get(RUTA).json() == VACIA


@pytest.mark.bd
def test_a_new_master_url_forgets_the_file_id_of_the_old_one(bd):
    uid = _usuario(bd)
    bd.execute(text("INSERT INTO ficha_usuaria (usuario_id, cv_master_url, cv_master_file_id) "
                    "VALUES (:u, 'https://drive.test/d/OLD', 'OLD')"), {"u": uid})
    repo = RepositorioDeUsuaria(bd, uid)
    with _como(uid) as cliente:
        cliente.patch(RUTA, json={"telefono": "1"})
        assert repo.obtener_ficha()["cv_master_file_id"] == "OLD"
        cliente.patch(RUTA, json={"cv_master_url": "https://drive.test/d/NEW"})
    assert repo.obtener_ficha()["cv_master_file_id"] is None


@pytest.mark.bd
def test_evitar_is_free_text_kept_in_the_search_profile(bd):
    uid = _usuario(bd)
    bd.execute(text("INSERT INTO perfil (usuario_id, rol) VALUES (:u, 'dev')"), {"u": uid})
    with _como(uid) as cliente:
        texto = "Backend puro en Go, .NET o Ruby. Spark, Snowflake."
        assert cliente.patch(RUTA, json={"evitar": f" {texto} "}).status_code == 200
        assert cliente.get(RUTA).json()["evitar"] == texto
        assert RepositorioDeUsuaria(bd, uid).obtener_perfil()["evitar"] == texto
        cliente.patch(RUTA, json={"evitar": ""})
        assert RepositorioDeUsuaria(bd, uid).obtener_perfil()["evitar"] is None


@pytest.mark.bd
def test_evitar_without_a_search_profile_is_a_404_and_writes_nothing(bd):
    uid = _usuario(bd)
    with _como(uid) as cliente:
        assert cliente.patch(RUTA, json={"evitar": "x", "telefono": "1"}).status_code == 404
        assert cliente.get(RUTA).json() == VACIA
    assert RepositorioDeUsuaria(bd, uid).obtener_perfil() is None


@pytest.mark.bd
def test_saving_the_sign_up_profile_without_evitar_keeps_it(bd):
    """The panel's PUT /perfil does not send `evitar`: it must not wipe the copied one."""
    uid = _usuario(bd)
    bd.execute(text("INSERT INTO perfil (usuario_id, evitar) VALUES (:u, :e)"), {"u": uid, "e": "a" * 600})
    perfil = {"rol": "dev", "anios_experiencia": 1, "stack": ["go"], "idiomas": ["es"], "ubicacion": "Madrid",
              "modalidad": ["remoto"], "salario_min": 1, "salario_moneda": "EUR"}
    with _como(uid) as cliente:
        assert cliente.put("/perfil", json=perfil).json()["evitar"] == "a" * 600
        assert cliente.put("/perfil", json={**perfil, "evitar": "a" * 600}).status_code == 200
        assert cliente.put("/perfil", json={**perfil, "evitar": None}).json()["evitar"] is None


@pytest.mark.parametrize("perfil, master, legado, esperado", [
    (True, False, True, {"origen_master": "drive", "tiene_perfil": True}),
    (True, False, False, {"origen_master": None, "tiene_perfil": True}),
    (True, True, True, {"origen_master": "neon", "tiene_perfil": True}),
])
def test_yo_still_reports_the_drive_master_once_she_has_a_neon_profile(monkeypatch, perfil, master, legado,
                                                                        esperado):
    monkeypatch.setattr(usuarias, "tiene_perfil", lambda u: perfil)
    monkeypatch.setattr(usuarias, "tiene_master", lambda u: master)
    monkeypatch.setattr(server, "perfil_de", lambda e: {"cv_master_url": "https://drive.test/d/X"} if legado else {})
    assert server._estado_del_perfil(uuid.uuid4(), "a@ejemplo.es") == esperado
