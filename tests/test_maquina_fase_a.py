"""F1-6b (6b.1): the last `/maquina` routes, on both stores. Active users, documents and the
Phase A list of approved offers. R21."""
import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import api
import notion
import server
from catalogo_ofertas import CatalogoOfertas
from notion_falso import NotionFalso
from repositorio_candidaturas import RepositorioCandidaturas
from test_acciones_oferta import _oferta_lista
from test_migracion_0001 import _usuario, c, motor  # noqa: F401
from test_repositorio_candidaturas import _volcado
from test_rutas_maquina import CLAVE, _enlazar, _rota, bd  # noqa: F401

LINK = "https://drive.test/cv"


@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setattr(server, "CLAVE_MAQUINA", CLAVE["X-Clave-Maquina"])
    monkeypatch.setenv("FUENTE_DATOS", "postgres")
    for metodo in ("get", "post", "patch"):  # postgres: Notion explodes if anything calls it
        monkeypatch.setattr(notion.requests, metodo, _rota(AssertionError("called Notion")))
    return TestClient(api.app)


@pytest.fixture
def falso(monkeypatch, cliente):
    monkeypatch.setenv("FUENTE_DATOS", "notion")
    monkeypatch.setattr("base_de_datos.transaccion", _rota(AssertionError("touched the database")))
    return NotionFalso(monkeypatch)


def _poner(cliente, id_opaco, **cuerpo):
    return cliente.put(f"/maquina/ofertas/{id_opaco}/documentos", headers=CLAVE, json=cuerpo)


def _documentos(c, repo):  # noqa: F811
    return c.execute(text(
        "SELECT ca.oferta_usuaria_id::text, d.tipo, d.link_drive, d.nombre, d.texto, ca.fecha_envio "
        "FROM documentos d JOIN candidaturas ca ON ca.id = d.candidatura_id AND ca.usuario_id = :u "
        "WHERE d.usuario_id = :u ORDER BY 1, 2"), {"u": repo._u}).all()


def _fila(c, repo):  # noqa: F811
    return repo.crear_fila(CatalogoOfertas(c).obtener_o_crear(
        f"https://acme.test/{uuid.uuid4().hex}", "Acme", "Dev")[0])[0]


@pytest.mark.parametrize("metodo, ruta", [("GET", "/maquina/usuarias/activas"),
                                          ("GET", "/maquina/ofertas?estado=Aprobado"),
                                          ("PUT", "/maquina/ofertas/" + "0" * 32 + "/documentos")])
def test_only_the_machine_key_opens_them(cliente, metodo, ruta):
    assert cliente.request(metodo, ruta, json={"carta": "x"}).status_code == 401


# --- active users -----------------------------------------------------------------------------

@pytest.mark.bd
def test_active_users_from_postgres(cliente, bd):
    uid = _usuario(bd)
    bd.execute(text("INSERT INTO usuario_emails (email, usuario_id, principal) VALUES ('ada@x.test', :u, true)"),
               {"u": uid})
    r = cliente.get("/maquina/usuarias/activas", headers=CLAVE)
    assert r.status_code == 200
    assert {"usuario_id": str(uid), "email": "ada@x.test"} in r.json()


def test_active_users_from_notion(cliente, falso, monkeypatch):
    monkeypatch.setattr(notion, "paginas_usuarios_activos", lambda: [
        {"id": "p1", "properties": {"Email": {"email": "ada@x.test"}, "Name": {"title": [{"plain_text": "Ada"}]}}}])
    r = cliente.get("/maquina/usuarias/activas", headers=CLAVE)
    assert (r.status_code, r.json()) == (200, [{"usuario_id": "p1", "email": "ada@x.test"}])


# --- the Phase A list (D20) -------------------------------------------------------------------

@pytest.mark.bd
def test_the_approved_list_crosses_users_and_returns_only_ids(cliente, bd):
    esperadas = set()
    for _ in range(2):
        repo = RepositorioCandidaturas(bd, _usuario(bd))
        fila, pendiente = _fila(bd, repo), _fila(bd, repo)
        repo.transicion(fila, ["Pendiente"], "Aprobado")
        esperadas.add((fila, repo._u))
    r = cliente.get("/maquina/ofertas?estado=Aprobado&limite=100", headers=CLAVE)
    assert r.status_code == 200 and all(set(o) == {"id", "usuario_id"} for o in r.json())
    assert esperadas <= {(o["id"], o["usuario_id"]) for o in r.json()}
    assert pendiente not in {o["id"] for o in r.json()}
    assert len(cliente.get("/maquina/ofertas?estado=Aprobado&limite=1", headers=CLAVE).json()) == 1


def test_the_approved_list_from_notion(cliente, falso):
    pagina, _ = falso.nueva(estado="Aprobado"), falso.nueva(estado="Pendiente")
    r = cliente.get("/maquina/ofertas?estado=Aprobado", headers=CLAVE)
    assert (r.status_code, r.json()) == (200, [{"id": pagina, "usuario_id": "d" * 32}])
    assert falso.consultas[0][1] == {"filter": {"property": "Estado", "select": {"equals": "Aprobado"}},
                                     "page_size": 25}


@pytest.mark.parametrize("consulta", ["", "?estado=Pendiente", "?estado=Aprobado&limite=0",
                                      "?estado=Aprobado&limite=101"])
def test_only_the_approved_ones_can_be_listed(cliente, consulta):
    assert cliente.get("/maquina/ofertas" + consulta, headers=CLAVE).status_code == 422


# --- documents --------------------------------------------------------------------------------

@pytest.mark.bd
def test_documents_go_to_that_offer_only_and_twice_is_the_same(cliente, bd):
    repo = RepositorioCandidaturas(bd, _usuario(bd))
    otra_usuaria, ajena = _oferta_lista(bd)
    antes = _volcado(bd, otra_usuaria._u)
    fila, hermana = _fila(bd, repo), _fila(bd, repo)
    repo.registrar_candidatura(hermana)
    pagina = _enlazar(bd, repo, fila)
    for id_opaco in (pagina, fila):
        r = _poner(cliente, id_opaco, carta="Dear Grace", link_cv=LINK, cv_usado="cv.docx")
        assert (r.status_code, r.content) == (204, b"")
    hoy = _documentos(bd, repo)[0].fecha_envio
    assert hoy is not None
    assert [tuple(d) for d in _documentos(bd, repo)] == [
        (fila, "carta", None, None, "Dear Grace", hoy), (fila, "cv", LINK, "cv.docx", None, hoy)]
    assert _volcado(bd, otra_usuaria._u) == antes


@pytest.mark.bd
def test_a_part_that_is_not_sent_is_kept_and_so_is_the_first_date(cliente, bd):
    repo, fila = _oferta_lista(bd)
    repo.registrar_candidatura(fila, fecha_envio=date(2026, 1, 2))
    assert _poner(cliente, fila, carta="Nueva").status_code == 204
    assert [(d.tipo, d.link_drive, d.texto, d.fecha_envio) for d in _documentos(bd, repo)] == [
        ("carta", None, "Nueva", date(2026, 1, 2)), ("cv", "https://cv.test/1", None, date(2026, 1, 2))]


@pytest.mark.bd
def test_documents_of_an_unknown_offer_are_404(cliente, bd):
    assert _poner(cliente, uuid.uuid4().hex, carta="x").status_code == 404


@pytest.mark.parametrize("cuerpo", [{}, {"carta": "  "}, {"link_cv": "http://sin.tls"}, {"cv_usado": "a"},
                                    {"carta": "x", "estado": "Enviado"}, {"carta": "x" * 50_001}])
def test_a_bad_document_body_is_422(cliente, cuerpo):
    assert _poner(cliente, "0" * 32, **cuerpo).status_code == 422


def test_documents_on_notion_keep_the_properties_n8n_writes_today(cliente, falso):
    pagina, otra = falso.nueva(), falso.nueva()
    carta = "a" * 4000
    assert _poner(cliente, pagina, carta=carta, link_cv=LINK, cv_usado="cv.docx").status_code == 204
    [(escrita, cambios)] = falso.parches
    assert escrita == pagina and escrita != otra
    trozos = [t["text"]["content"] for t in cambios["Carta Enviada"]["rich_text"]]
    assert "".join(trozos) == carta and max(map(len, trozos)) <= 2000
    assert cambios["Link CV Drive"] == {"url": LINK} and cambios["CV usado"]["rich_text"][0]["text"]["content"] == "cv.docx"
    primera = cambios["Fecha envio"]["date"]["start"]
    assert date.fromisoformat(primera)
    assert _poner(cliente, pagina, carta="otra").status_code == 204
    assert set(falso.parches[1][1]) == {"Carta Enviada"}  # the first date stays, the CV is not touched
