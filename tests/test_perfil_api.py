"""The profile API behind «Mi perfil»: stack as written, omitted fields kept, 503 when the
database is down and the Drive-link flag. No database here (the `bd` tests run in CI)."""
import contextlib
import re
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

import api
import base_de_datos
import byok
import cuota
import real_jobs
from repositorio import PerfilEntrada, RepositorioDeUsuaria
from test_migracion_0001 import _usuario, c, motor  # noqa: F401

DUENA, INVITADA = "duena@ejemplo.es", "invitada@ejemplo.es"
BASE = {"rol": "Frontend", "anios_experiencia": 12, "stack": ["React"], "idiomas": ["es"],
        "ubicacion": "Madrid", "modalidad": ["remoto"], "salario_min": 45000, "salario_moneda": "EUR"}
OPCIONALES = {"regiones_remoto": ["UE"], "ciudades_hibrido": ["Madrid", "Barcelona"],
              "tarifa_dia_min": 450, "evitar": "banca, PHP"}
CUERPO_503 = {"ok": False, "error": "servicio no disponible"}


def _perfil(**cambios):
    return PerfilEntrada(**{**BASE, **cambios})


# --- stack ----------------------------------------------------------------------------------

def test_a_list_keeps_multi_word_items_and_the_users_casing():
    recibido = ["React Native", "  Vue.js ", "", "   ", "vue.JS", "AI/ML", "Node.js"]
    assert _perfil(stack=recibido).stack == ["React Native", "Vue.js", "AI/ML", "Node.js"]


def test_a_string_is_split_only_on_commas_and_newlines():
    assert _perfil(stack="React Native, Node.js\nAI/ML,,\r\n react native ").stack == [
        "React Native", "Node.js", "AI/ML"]


def test_a_list_item_is_not_split():
    assert _perfil(stack=["Testing, TDD y mutación"]).stack == ["Testing, TDD y mutación"]


@pytest.mark.parametrize("stack", [["React", 5], ["x" * 81], [f"t{i}" for i in range(51)], 5, None])
def test_what_is_not_a_stack_is_still_rejected(stack):
    with pytest.raises(ValidationError):
        _perfil(stack=stack)


class _Conexion:
    def __init__(self):
        self.llamadas = []

    def execute(self, sentencia, datos=None):
        self.llamadas.append((str(sentencia), datos))


def _guardado(perfil):
    """(columns an existing row would get overwritten, parameters) of one `guardar_perfil`."""
    conexion = _Conexion()
    RepositorioDeUsuaria(conexion, "u1").guardar_perfil(perfil)
    sql, datos = conexion.llamadas[0]
    asignaciones = sql.split("DO UPDATE SET")[1]
    return set(re.findall(r"(\w+) = EXCLUDED\.\w+", asignaciones)), datos


def test_the_stack_is_stored_as_the_user_wrote_it():
    _, datos = _guardado(_perfil(stack=["React Native", "Next.js", "AI/ML"]))
    assert datos["stack"] == ["React Native", "Next.js", "AI/ML"]


@pytest.mark.parametrize("texto, esperadas", [
    ("We build native apps and use react", 0),
    ("REACT\n  Native, ai/ml and vue.js", 3),
])
def test_the_search_matches_a_multi_word_technology_as_one(texto, esperadas):
    stack = ["React Native", "AI/ML", "Vue.js"]
    assert real_jobs.matchea_stack({"descripcion": texto}, stack) == esperadas


def test_the_search_still_splits_a_comma_separated_value():
    assert real_jobs.matchea_stack({"descripcion": "python and go"}, ["Python, Go"]) == 2


# --- omitted optional fields -------------------------------------------------------------------

def test_an_omitted_optional_field_is_not_overwritten():
    asignadas, _ = _guardado(_perfil())
    assert not asignadas & set(OPCIONALES)
    assert set(BASE) <= asignadas


@pytest.mark.parametrize("campo", sorted(OPCIONALES))
def test_only_the_optional_field_that_is_sent_is_overwritten(campo):
    asignadas, datos = _guardado(_perfil(**{campo: OPCIONALES[campo]}))
    assert asignadas & set(OPCIONALES) == {campo}
    assert datos[campo] == OPCIONALES[campo]


@pytest.mark.parametrize("campo, enviado, guardado", [
    ("regiones_remoto", [], []), ("regiones_remoto", None, []),
    ("ciudades_hibrido", [], []), ("ciudades_hibrido", None, []),
    ("tarifa_dia_min", None, None), ("evitar", None, None),
])
def test_an_explicit_null_or_empty_list_clears(campo, enviado, guardado):
    asignadas, datos = _guardado(_perfil(**{campo: enviado}))
    assert campo in asignadas and datos[campo] == guardado


@pytest.mark.bd
def test_a_put_without_the_optional_fields_keeps_them(c):  # noqa: F811
    repo = RepositorioDeUsuaria(c, _usuario(c))
    repo.guardar_perfil(_perfil(**OPCIONALES))
    repo.guardar_perfil(_perfil(rol="Tech lead"))
    leido = repo.obtener_perfil()
    assert leido["rol"] == "Tech lead"
    assert {k: leido[k] for k in OPCIONALES} == OPCIONALES
    repo.guardar_perfil(_perfil(regiones_remoto=[], ciudades_hibrido=None, tarifa_dia_min=None, evitar=None))
    leido = repo.obtener_perfil()
    assert [leido[k] for k in OPCIONALES] == [[], [], None, None]


# --- database down -------------------------------------------------------------------------------

RUTAS = [
    ("GET", "/perfil", {}), ("PUT", "/perfil", {"json": BASE}),
    ("POST", "/consentimientos", {"json": {"tipo": "enviar_cv_a_ia", "version": "v3"}}),
    ("DELETE", "/consentimientos/almacenar_cv", {}),
    ("POST", "/interes", {"json": {"tipo": "paquetes"}}),
    ("DELETE", "/cuenta", {}),
    ("GET", "/clave-api", {}), ("GET", "/clave-api?proveedor=groq", {}),
    ("PUT", "/clave-api", {"json": {"proveedor": "anthropic", "api_key": "sk-ant-prueba-0000000000"}}),
    ("DELETE", "/clave-api/anthropic", {}),
    ("GET", "/cv", {}), ("DELETE", "/cv/es", {}),
    ("POST", "/cv", {"files": {"archivo": ("cv.txt", b"texto", "text/plain")}}),
    ("POST", "/extraccion", {}),
    ("GET", "/cuenta/ficha", {}), ("PATCH", "/cuenta/ficha", {"json": {"telefono": "1"}}),
]


def _caida(*_):
    raise OperationalError("SELECT 1", {}, Exception("SECRETO-host"))


def _no_tocar():
    raise AssertionError("without an account or a database, it must not be touched")


class _ConexionCaida:
    execute = staticmethod(_caida)


@contextlib.contextmanager
def _como(uid, email=DUENA):
    api.app.dependency_overrides[api.get_current_user] = lambda: (SimpleNamespace(email=email), uid)
    try:
        yield TestClient(api.app, raise_server_exceptions=False)
    finally:
        api.app.dependency_overrides.clear()


@pytest.mark.parametrize("cuando", ["al_conectar", "al_consultar", "sin_usuaria", "sin_configurar"])
@pytest.mark.parametrize("metodo, ruta, opciones", RUTAS)
def test_with_the_database_down_every_profile_route_is_a_503(monkeypatch, cuando, metodo, ruta, opciones):
    monkeypatch.setattr(base_de_datos, "configurada", lambda: cuando != "sin_configurar")
    transaccion = {"al_conectar": _caida, "al_consultar": lambda: contextlib.nullcontext(_ConexionCaida())}
    monkeypatch.setattr(base_de_datos, "transaccion", transaccion.get(cuando, _no_tocar))
    monkeypatch.setattr(byok, "validar_api_key", lambda *_: True)
    monkeypatch.setattr(byok, "cifrar_api_key", lambda *_: (1, b"n", b"c"))
    with _como(None if cuando == "sin_usuaria" else uuid.uuid4()) as cliente:
        respuesta = cliente.request(metodo, ruta, **opciones)
    assert (respuesta.status_code, respuesta.json()) == (503, CUERPO_503)


# --- Drive links ---------------------------------------------------------------------------------

@pytest.fixture
def ficha(monkeypatch):
    """A stored record with both links, without a database."""
    guardada = {"cv_master_url": "https://docs.google.com/d/EN/edit",
                "cv_master_url_es": "https://docs.google.com/d/ES/edit", "cv_master_file_id": "EN"}
    monkeypatch.setattr(cuota, "exentas", lambda: {DUENA})
    monkeypatch.setattr(base_de_datos, "configurada", lambda: True)
    monkeypatch.setattr(base_de_datos, "transaccion", lambda: contextlib.nullcontext())
    monkeypatch.setattr(RepositorioDeUsuaria, "existe", lambda self: True)
    monkeypatch.setattr(RepositorioDeUsuaria, "obtener_ficha", lambda self: dict(guardada))
    monkeypatch.setattr(RepositorioDeUsuaria, "obtener_perfil", lambda self: None)
    monkeypatch.setattr(RepositorioDeUsuaria, "guardar_ficha", lambda self, cambios: guardada.update(cambios))
    return guardada


@pytest.mark.parametrize("email, puede", [(DUENA, True), (INVITADA, False)])
def test_the_record_says_whether_the_account_may_link_drive_files(ficha, email, puede):
    with _como(uuid.uuid4(), email) as cliente:
        assert cliente.get("/cuenta/ficha").json()["puede_enlazar_drive"] is puede


def test_the_flag_cannot_be_written(ficha):
    with _como(uuid.uuid4(), INVITADA) as cliente:
        assert cliente.patch("/cuenta/ficha", json={"puede_enlazar_drive": True}).status_code == 400


@pytest.mark.parametrize("campo", ["cv_master_url", "cv_master_url_es"])
@pytest.mark.parametrize("vacio", [None, "", "  "])
def test_an_account_without_the_permission_can_clear_an_existing_link(ficha, campo, vacio):
    with _como(uuid.uuid4(), INVITADA) as cliente:
        assert cliente.patch("/cuenta/ficha", json={campo: vacio}).status_code == 200
        assert cliente.get("/cuenta/ficha").json()[campo] is None
    assert ficha[campo] is None


@pytest.mark.parametrize("campo", ["cv_master_url", "cv_master_url_es"])
def test_an_account_without_the_permission_cannot_set_a_new_link(ficha, campo):
    antes = ficha[campo]
    with _como(uuid.uuid4(), INVITADA) as cliente:
        assert cliente.patch("/cuenta/ficha", json={campo: "https://docs.google.com/d/X/edit"}).status_code == 400
    assert ficha[campo] == antes
