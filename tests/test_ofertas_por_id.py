"""F1-5b: an offer by its id in each store (owner, data and CV link; R42, D19)."""
import uuid

import pytest
from sqlalchemy import text

import fuente_datos
import notion
from errores import CVError
from repositorio_candidaturas import RepositorioCandidaturas
from test_busqueda_catalogo import _crear, _oferta, bd, llamadas  # noqa: F401
from test_fuente_datos import _cuenta, sin_notion  # noqa: F401
from test_migracion_0001 import c, motor  # noqa: F401

PAGINA, BASE = "a" * 32, "e" * 32


def _ofertas():
    return fuente_datos.fuente().ofertas


@pytest.fixture
def sin_cuentas_previas(bd):  # noqa: F811
    """`exige_id()` counts EVERY active account in the database, not only the test's own.

    Deactivate whatever was there before the test. The update lives in the `bd` transaction,
    which is rolled back, so no existing row changes.
    """
    bd.execute(text("INSERT INTO ficha_usuaria (usuario_id, activo) SELECT id, false FROM usuarios "
                    "ON CONFLICT (usuario_id) DO UPDATE SET activo = false"))


# --- Postgres -------------------------------------------------------------------------------------

@pytest.mark.bd
def test_the_row_or_the_old_page_id_gives_the_owner_and_her_corrected_data(bd):  # noqa: F811
    _cuenta(bd)
    uid, email, _ = _cuenta(bd)
    fila, _ = _crear(uid, _oferta(descripcion="guardada"))
    bd.execute(text("""UPDATE ofertas_usuaria SET correcciones = '{"puesto": "Corregido"}' WHERE id = :f"""),
               {"f": fila})
    viejo = uuid.uuid4().hex
    bd.execute(text("INSERT INTO ofertas_notion (notion_page_id, usuario_id, oferta_usuaria_id) "
                    "VALUES (:p, :u, :f)"), {"p": viejo, "u": uid, "f": fila})
    for pedido in (fila, viejo):
        assert _ofertas().leer_por_id(pedido) == (email, {
            "empresa": "Acme", "puesto": "Corregido", "descripcion": "guardada", "idioma": "es", "contacto": ""})
    assert _ofertas().exige_id() is True and _ofertas().buscar_sin_id("Acme", "Frontend") is None


@pytest.mark.bd
def test_the_cv_link_goes_to_that_row_and_a_new_one_replaces_it(bd):  # noqa: F811
    (a, _, _), (b, _, _) = _cuenta(bd), _cuenta(bd)
    oferta = _oferta()
    (fila_a, _), (fila_b, _) = _crear(a, oferta), _crear(b, oferta)
    for link in ("https://drive.test/1", "https://drive.test/2"):
        assert _ofertas().guardar_documentos(fila_b, link, "cv.docx") is True
    assert RepositorioCandidaturas(bd, b).detalle(fila_b)["cv"] == "https://drive.test/2"
    assert RepositorioCandidaturas(bd, a).detalle(fila_a)["cv"] is None
    assert RepositorioCandidaturas(bd, a).guardar_cv(fila_b, "https://drive.test/x", "x") is False
    assert _ofertas().guardar_documentos(str(uuid.uuid4()), "https://drive.test/3", "cv.docx") is False
    assert _ofertas().guardar_cv_sin_id("Acme", "Frontend", "https://drive.test/3", "cv.docx") is False


@pytest.mark.bd
@pytest.mark.usefixtures("sin_cuentas_previas")
def test_an_unknown_offer_is_404_and_an_account_without_mailbox_422(bd):  # noqa: F811
    with pytest.raises(CVError) as error:
        _ofertas().leer_por_id(str(uuid.uuid4()))
    assert error.value.status == 404
    uid = _cuenta(bd)[0]
    fila, _ = _crear(uid, _oferta())
    assert _ofertas().exige_id() is False
    bd.execute(text("DELETE FROM usuario_emails WHERE usuario_id = :u"), {"u": uid})
    with pytest.raises(CVError) as error:
        _ofertas().leer_por_id(fila)
    assert error.value.status == 422


# --- Notion ---------------------------------------------------------------------------------------

@pytest.fixture
def ficha(monkeypatch):
    monkeypatch.delenv("FUENTE_DATOS", raising=False)
    datos = {"nombre_contacto": "Lucia", "duenas": ["b" * 32]}
    monkeypatch.setattr(notion, "leer_oferta_por_id", lambda i: datos if i == PAGINA else None)
    monkeypatch.setattr(notion, "email_de_usuaria", lambda i: {"b" * 32: "b@ejemplo.es"}.get(i))
    return datos


def test_on_notion_the_page_decides_the_owner(ficha):
    email, oferta = _ofertas().leer_por_id(PAGINA)
    assert (email, oferta["contacto"]) == ("b@ejemplo.es", "Lucia")
    assert _ofertas().leer_por_id("c" * 32) is None and _ofertas().exige_id() is False


@pytest.mark.parametrize("duenas, estado", [([], 422), (["b" * 32, "c" * 32], 409), (["d" * 32], 422)])
def test_on_notion_an_offer_without_exactly_one_owner_is_refused(ficha, duenas, estado):
    ficha["duenas"] = duenas
    with pytest.raises(CVError) as error:
        _ofertas().leer_por_id(PAGINA)
    assert error.value.status == estado


def test_on_notion_an_outage_is_a_generic_502(ficha, monkeypatch):
    def _caido(_i):
        raise notion.ErrorDeNotion()
    monkeypatch.setattr(notion, "leer_oferta_por_id", _caido)
    with pytest.raises(CVError) as error:
        _ofertas().leer_por_id(PAGINA)
    assert (error.value.status, error.value.message) == (502, "servicio no disponible")


# --- notion.py ------------------------------------------------------------------------------------

class _Respuesta:
    def __init__(self, cuerpo, estado=200):
        self.status_code, self._cuerpo, self.headers, self.text = estado, cuerpo, {}, ""

    def json(self):
        return self._cuerpo


def _rico(valor):
    return {"rich_text": [{"plain_text": valor}]}


def test_the_page_reader_takes_only_pages_of_the_offers_base(monkeypatch):
    monkeypatch.setattr(notion, "NOTION_TOKEN", "t")
    monkeypatch.setattr(notion, "NOTION_DB_OFERTAS", BASE)
    propiedades = {"Empresa": {"title": [{"plain_text": "Acme"}]}, "Puesto": _rico("Dev"),
                   "Descripción": _rico("React"), "Nombre Contacto": _rico("Lucia"),
                   "Idioma": {"select": {"name": "en"}}, "Usuario": {"relation": [{"id": "b" * 32}]}}
    pagina = {"parent": {"database_id": BASE}, "properties": propiedades}
    monkeypatch.setattr(notion.requests, "get", lambda *_a, **_k: _Respuesta(pagina))
    assert notion.leer_oferta_por_id(PAGINA) == {
        "empresa": "Acme", "puesto": "Dev", "descripcion": "React", "idioma": "en",
        "nombre_contacto": "Lucia", "notas": "", "duenas": ["b" * 32]}
    pagina["parent"] = {"database_id": "f" * 32}
    assert notion.leer_oferta_por_id(PAGINA) is None
    assert notion.leer_oferta_por_id("../databases") is None


def test_the_owner_mailbox_and_the_link_go_by_page_id(monkeypatch):
    pedidas = []
    monkeypatch.setattr(notion.requests, "get", lambda url, **_k: pedidas.append(url) or _Respuesta(
        {"properties": {"Email": {"email": "B@ejemplo.es"}}}))
    monkeypatch.setattr(notion.requests, "patch", lambda url, **_k: pedidas.append(url) or _Respuesta({}))
    assert notion.email_de_usuaria("b" * 32) == "B@ejemplo.es"
    assert notion.anotar_cv_en_pagina(PAGINA, "https://drive.test/cv", "cv.docx") is True
    assert [u.rsplit("/", 1)[1] for u in pedidas] == ["b" * 32, PAGINA]
