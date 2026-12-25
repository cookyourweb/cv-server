"""F1-5b: the search writes through the offers port (R10, R18, R19, R41; D1, D18)."""
import contextlib
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import api
import base_de_datos
import cuota
import embeddings
import fuente_datos
import real_jobs
import server
from repositorio import RepositorioDeUsuaria
from repositorio_candidaturas import RepositorioCandidaturas
from test_fuente_datos import _cuenta, sin_notion  # noqa: F401
from test_migracion_0001 import c, motor  # noqa: F401

CLAVE = {"X-Clave-Maquina": "clave-de-prueba"}
VECTOR = [1.0] + [0.0] * (embeddings.DIMENSIONES - 1)


def _oferta(**over):
    return {"empresa": "Acme", "puesto": "Frontend", "descripcion": "React", "salario": "50k",
            "modalidad": "Remoto", "link": f"https://acme.test/{uuid.uuid4().hex}", **over}


@pytest.fixture
def llamadas(monkeypatch):
    """Fake embeddings: every text gets the same vector; the calls are recorded."""
    hechas = []
    monkeypatch.setattr(embeddings, "embeddings", lambda textos: hechas.append(textos) or [VECTOR for _ in textos])
    return hechas


@pytest.fixture
def bd(c, monkeypatch, sin_notion, llamadas):  # noqa: F811
    monkeypatch.setattr(base_de_datos, "transaccion", lambda: contextlib.nullcontext(c))
    return c


def _crear(uid, oferta):
    return fuente_datos.fuente().ofertas.crear_para_usuaria({"user_id": str(uid)}, oferta, "es")


def _cuantas(c, tabla, url):  # noqa: F811
    origen = {"ofertas": "ofertas o",
              "ofertas_usuaria": "ofertas_usuaria ou JOIN ofertas o ON o.id = ou.oferta_id"}[tabla]
    return c.execute(text(f"SELECT count(*) FROM {origen} WHERE o.url = :u"), {"u": url}).scalar_one()


# --- one catalogue row, one personal row per user ------------------------------------------------

@pytest.mark.bd
@pytest.mark.parametrize("variante", ["{}", "{}/", "{}?utm_source=mail", "{}#top"])
def test_the_same_url_is_new_once_per_user(bd, variante):
    a, b = _cuenta(bd)[0], _cuenta(bd)[0]
    oferta = _oferta()
    otra_vez = {**oferta, "link": variante.format(oferta["link"])}
    fila_a, nueva = _crear(a, oferta)
    assert nueva is True
    assert _crear(a, otra_vez) == (fila_a, False)
    fila_b, nueva_para_b = _crear(b, otra_vez)
    assert nueva_para_b is True and fila_b != fila_a
    assert _crear(b, oferta) == (fila_b, False)  # hers, not the first one stored
    assert (_cuantas(bd, "ofertas", oferta["link"]), _cuantas(bd, "ofertas_usuaria", oferta["link"])) == (1, 2)
    assert RepositorioCandidaturas(bd, a).leer(fila_b) is None


@pytest.mark.bd
def test_an_offer_she_deleted_is_not_imported_again(bd):
    uid, oferta = _cuenta(bd)[0], _oferta()
    fila, _ = _crear(uid, oferta)
    RepositorioCandidaturas(bd, uid).eliminar(fila)
    assert _crear(uid, oferta) == (None, False)


@pytest.mark.bd
def test_values_the_catalogue_does_not_accept_are_dropped_not_fatal(bd):
    uid = _cuenta(bd)[0]
    fila, _ = _crear(uid, _oferta(modalidad="onsite", fecha_publicacion="3 days ago", descripcion=None))
    guardada = RepositorioCandidaturas(bd, uid).detalle(fila)
    assert (guardada["modalidad"], guardada["fecha_publicacion"], guardada["descripcion"]) == (None, None, "")
    fila, _ = _crear(uid, _oferta(fecha_publicacion="2026-12-20T10:00:00", salario="50k"))
    guardada = RepositorioCandidaturas(bd, uid).detalle(fila)
    assert (str(guardada["fecha_publicacion"]), guardada["salario_publicado"], guardada["idioma"]) == (
        "2026-12-20", "50k", "es")


# --- one vector per offer (R19) and duplicates per user (R10) ------------------------------------

@pytest.mark.bd
def test_an_offer_is_embedded_once_and_again_only_if_its_text_changes(bd, llamadas):
    a, b = _cuenta(bd)[0], _cuenta(bd)[0]
    oferta, otra = _oferta(), _oferta(puesto="Backend")
    for uid in (a, b, a):
        _crear(uid, oferta)
    _crear(a, otra)
    assert len(llamadas) == 2
    bd.execute(text("UPDATE ofertas SET descripcion = 'Vue' WHERE url = :u"), {"u": oferta["link"]})
    _crear(a, oferta)
    _crear(a, otra)
    assert len(llamadas) == 3 and "Vue" in llamadas[-1][0]


@pytest.mark.bd
def test_a_near_duplicate_is_flagged_only_against_her_own_offers(bd):
    a, b = _cuenta(bd)[0], _cuenta(bd)[0]
    _crear(a, _oferta())
    fila_b, _ = _crear(b, _oferta())
    assert RepositorioCandidaturas(bd, b).leer(fila_b)["avisos"] == []
    fila_a, _ = _crear(a, _oferta())
    assert RepositorioCandidaturas(bd, a).leer(fila_a)["avisos"] == ["posible_duplicada"]


@pytest.mark.bd
def test_an_embeddings_outage_does_not_lose_the_offer(bd, monkeypatch):
    def _caido(_textos):
        raise RuntimeError("no key")
    monkeypatch.setattr(embeddings, "embeddings", _caido)
    assert _crear(_cuenta(bd)[0], _oferta())[1] is True


# --- the route (R41, D18) ------------------------------------------------------------------------

def _buscar(monkeypatch, ofertas, usuario_id, email):
    monkeypatch.setattr(real_jobs, "buscar_ofertas_reales", lambda **_kw: {
        "ok": True, "ofertas": [dict(o) for o in ofertas], "total_encontradas": len(ofertas),
        "total_filtradas": len(ofertas)})
    monkeypatch.setattr(server, "CLAVE_MAQUINA", CLAVE["X-Clave-Maquina"])
    monkeypatch.setattr(cuota, "es_exenta", lambda _email: True)
    cuerpo = {"usuario_id": str(usuario_id), "email": email}
    r = TestClient(api.app).post("/buscar-para-usuaria", json=cuerpo, headers=CLAVE)
    assert r.status_code == 200
    return r.json()


@pytest.mark.bd
def test_the_next_day_the_same_offers_are_neither_created_nor_announced(bd, monkeypatch):
    monkeypatch.setattr(base_de_datos, "configurada", lambda: True)
    monkeypatch.setattr(base_de_datos, "motor", lambda: type("M", (), {
        "begin": lambda _self: contextlib.nullcontext(bd)})())
    (a, email_a, _), (b, email_b, _) = _cuenta(bd), _cuenta(bd)
    ofertas = [_oferta(), _oferta(puesto="Backend")]
    primero = _buscar(monkeypatch, ofertas, a, email_a)
    assert (primero["ok"], primero["ofertas_creadas"], primero["notion_page_ids"]) == (True, 2, [])
    anunciada = primero["ofertas_nuevas"][0]
    assert RepositorioCandidaturas(bd, a).leer(anunciada["id"])["empresa"] == anunciada["empresa"] == "Acme"
    assert (anunciada["link"], anunciada["salario"], anunciada["modalidad"]) == (ofertas[0]["link"], "50k", "Remoto")
    segundo = _buscar(monkeypatch, ofertas, a, email_a)
    assert (segundo["ofertas_creadas"], segundo["ofertas_nuevas"]) == (0, [])
    assert len(_buscar(monkeypatch, ofertas, b, email_b)["ofertas_nuevas"]) == 2


def test_on_notion_every_run_creates_pages_as_before(monkeypatch):
    """D18: Phase A keeps today's behaviour; Notion is not asked whether the offer exists."""
    monkeypatch.delenv("FUENTE_DATOS", raising=False)
    monkeypatch.setattr(base_de_datos, "configurada", lambda: True)
    monkeypatch.setattr(base_de_datos, "motor", lambda: type("M", (), {
        "begin": lambda _self: contextlib.nullcontext(None)})())
    monkeypatch.setattr(RepositorioDeUsuaria, "obtener_perfil", lambda _self: {"rol": "Dev"})
    monkeypatch.setattr(server, "buscar_usuario_por_email", lambda _e: {"notion_id": "n1"})
    duenas, ids = [], iter(["p1", "p2"])
    monkeypatch.setattr(server, "crear_oferta_en_notion",
                        lambda oferta, idioma, uid: duenas.append(uid) or {"id": next(ids)})
    ofertas = [_oferta()]
    for pid in ("p1", "p2"):
        cuerpo = _buscar(monkeypatch, ofertas, "u1", "a@b.com")
        assert (cuerpo["notion_page_ids"], cuerpo["ofertas_creadas"]) == ([pid], 1)
        assert cuerpo["ofertas"][0]["notion_page_id"] == pid
        assert [o["id"] for o in cuerpo["ofertas_nuevas"]] == [pid]
    assert duenas == ["n1", "n1"]
