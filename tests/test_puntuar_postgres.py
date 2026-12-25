"""F1-5c: scoring over the shared catalogue, one score per user (R19, R10, R17)."""
import uuid

import pytest
import requests
from fastapi.testclient import TestClient
from sqlalchemy import text

import api
import embeddings
import puntuacion
import server
import vectores
from repositorio_candidaturas import RepositorioCandidaturas
from test_busqueda_catalogo import _crear, _oferta
from test_fuente_datos import CLAVE, _cuenta, sin_notion  # noqa: F401
from test_migracion_0001 import c, motor  # noqa: F401
from usuarias import BaseDeDatosNoDisponible


def _v(x, y):
    return [x, y] + [0.0] * (embeddings.DIMENSIONES - 2)


@pytest.fixture
def lotes(monkeypatch):
    """Fake embeddings: React texts point along x, Python texts along y. Calls are recorded."""
    hechos = []

    def fingidos(textos):
        hechos.append(list(textos))
        return [_v(1.0, 0.0) if "react" in t.lower() else _v(0.0, 1.0) for t in textos]
    monkeypatch.setattr(embeddings, "embeddings", fingidos)
    return hechos


@pytest.fixture
def bd(c, monkeypatch, sin_notion, lotes):  # noqa: F811
    monkeypatch.setattr("base_de_datos.transaccion", lambda: __import__("contextlib").nullcontext(c))
    monkeypatch.setenv("CUOTA_EXENTAS", "")
    return c


def _exentas(monkeypatch, *correos):
    monkeypatch.setenv("CUOTA_EXENTAS", ",".join(correos))


def _fila(c, uid, fila):  # noqa: F811
    return RepositorioCandidaturas(c, uid).leer(fila)


def _pila(c, uid, stack):  # noqa: F811
    c.execute(text("UPDATE perfil SET rol = 'dev', stack = ARRAY[:s] WHERE usuario_id = :u"),
              {"s": stack, "u": uid})


@pytest.mark.bd
def test_the_profile_is_embedded_on_its_own_and_stored_offer_vectors_are_reused(bd, lotes, monkeypatch):
    uid, email, _ = _cuenta(bd)
    fila, _ = _crear(uid, _oferta(descripcion="React"))
    _exentas(monkeypatch, email)
    lotes.clear()
    assert puntuacion.puntuar_ofertas_core()["puntuadas"] == 1
    assert lotes == [["frontend\nreact"]]
    assert _fila(bd, uid, fila)["encaje"] == 1000


@pytest.mark.bd
def test_two_users_get_their_own_score_on_the_same_offer_embedded_once(bd, lotes, monkeypatch):
    (a, email_a, _), (b, email_b, _) = _cuenta(bd), _cuenta(bd)
    _pila(bd, b, "python")
    oferta = _oferta(descripcion="React")
    fila_a, fila_b = _crear(a, oferta)[0], _crear(b, oferta)[0]
    bd.execute(text("DELETE FROM ofertas_embeddings"))
    _exentas(monkeypatch, email_a, email_b)
    lotes.clear()
    assert puntuacion.puntuar_ofertas_core()["puntuadas"] == 2
    assert sum(1 for lote in lotes for t in lote if " en Acme" in t) == 1
    assert (_fila(bd, a, fila_a)["encaje"], _fila(bd, b, fila_b)["encaje"]) == (1000, 0)


@pytest.mark.bd
def test_only_the_exempt_user_is_scored_by_any_of_her_mailboxes(bd, lotes, monkeypatch):
    (a, _, alias_a), (b, _, _) = _cuenta(bd), _cuenta(bd)
    oferta = _oferta()
    fila_a, fila_b = _crear(a, oferta)[0], _crear(b, oferta)[0]
    _pila(bd, b, "secreto-de-b")
    _exentas(monkeypatch, alias_a)
    lotes.clear()
    assert puntuacion.puntuar_ofertas_core()["puntuadas"] == 1
    assert _fila(bd, a, fila_a)["encaje"] is not None and _fila(bd, b, fila_b)["encaje"] is None
    assert "secreto-de-b" not in str(lotes)


@pytest.mark.bd
def test_only_pending_offers_without_a_score_are_scored(bd, monkeypatch):
    uid, email, _ = _cuenta(bd)
    nueva, puntuada, descartada = (_crear(uid, _oferta(puesto=p))[0] for p in ("A", "B", "C"))
    bd.execute(text("UPDATE ofertas_usuaria SET encaje = 7 WHERE id = :i"), {"i": puntuada})
    bd.execute(text("UPDATE ofertas_usuaria SET estado = 'Descartado' WHERE id = :i"), {"i": descartada})
    _exentas(monkeypatch, email)
    assert puntuacion.puntuar_ofertas_core()["puntuadas"] == 1
    assert [_fila(bd, uid, f)["encaje"] for f in (nueva, puntuada, descartada)] == [1000, 7, None]


@pytest.mark.bd
def test_a_changed_description_recomputes_only_that_vector(bd, lotes, monkeypatch):
    uid, email, _ = _cuenta(bd)
    cambiada = _oferta(descripcion="React")
    fila = _crear(uid, cambiada)[0]
    _crear(uid, _oferta(puesto="Otra"))
    bd.execute(text("UPDATE ofertas SET descripcion = 'Python' WHERE url = :u"), {"u": cambiada["link"]})
    _exentas(monkeypatch, email)
    lotes.clear()
    puntuacion.puntuar_ofertas_core()
    assert [len(lote) for lote in lotes] == [1, 1] and "Python" in lotes[1][0]
    assert _fila(bd, uid, fila)["encaje"] == 0
    huella = bd.execute(text("SELECT e.huella FROM ofertas_embeddings e JOIN ofertas o ON o.id = e.oferta_id "
                             "WHERE o.url = :u"), {"u": cambiada["link"]}).scalar_one()
    assert huella == vectores.huella("Frontend en Acme. Python")


@pytest.mark.bd
def test_her_corrections_drive_her_rules_and_never_reach_the_shared_vector(bd, lotes, monkeypatch):
    uid, email, _ = _cuenta(bd)
    fila = _crear(uid, _oferta(salario="90.000 €"))[0]
    bd.execute(text("UPDATE ofertas_usuaria SET correcciones = CAST(:c AS jsonb) WHERE id = :i"),
               {"c": '{"salario_publicado": "20.000 €", "descripcion": "CANARIO"}', "i": fila})
    bd.execute(text("DELETE FROM ofertas_embeddings"))
    _exentas(monkeypatch, email)
    lotes.clear()
    puntuacion.puntuar_ofertas_core()
    assert _fila(bd, uid, fila)["avisos"] == ["salario_bajo"]
    assert "CANARIO" not in str(lotes)


@pytest.mark.bd
def test_a_duplicate_is_the_later_one_among_her_own_offers(bd, monkeypatch):
    (a, email_a, _), (b, email_b, _) = _cuenta(bd), _cuenta(bd)
    solo_b = _crear(b, _oferta())[0]
    filas = [_crear(a, _oferta())[0] for _ in range(2)]
    bd.execute(text("UPDATE ofertas_usuaria SET avisos = '{}' WHERE usuario_id = :u"), {"u": a})
    _exentas(monkeypatch, email_a, email_b)
    assert puntuacion.puntuar_ofertas_core()["sin_vectores"] == 0
    assert sorted(_fila(bd, a, f)["avisos"] for f in filas) == [[], ["posible_duplicada"]]
    assert _fila(bd, b, solo_b)["avisos"] == []


@pytest.mark.bd
def test_the_flag_the_search_already_set_survives_the_score(bd, monkeypatch):
    uid, email, _ = _cuenta(bd)
    fila = _crear(uid, _oferta(salario="20.000 €"))[0]
    bd.execute(text("UPDATE ofertas_usuaria SET avisos = ARRAY['posible_duplicada'] WHERE id = :i"), {"i": fila})
    _exentas(monkeypatch, email)
    puntuacion.puntuar_ofertas_core()
    assert sorted(_fila(bd, uid, fila)["avisos"]) == ["posible_duplicada", "salario_bajo"]


@pytest.mark.bd
def test_the_score_of_a_row_that_is_not_hers_is_never_written(bd):
    (a, _, _), (b, _, _) = _cuenta(bd), _cuenta(bd)
    fila_a = _crear(a, _oferta())[0]
    with pytest.raises(LookupError):
        puntuacion.fuente_datos.fuente().ofertas.escribir_encaje({"user_id": str(b)}, fila_a, 5, ["x"])
    assert (_fila(bd, a, fila_a)["encaje"], _fila(bd, a, fila_a)["avisos"]) == (None, [])
    assert RepositorioCandidaturas(bd, b).por_puntuar() == []


def _sin_base(*_a, **_kw):
    raise BaseDeDatosNoDisponible()


def test_when_the_accounts_cannot_be_read_both_routes_say_unavailable(monkeypatch, sin_notion):  # noqa: F811
    monkeypatch.setattr("base_de_datos.transaccion", _sin_base)
    monkeypatch.setattr(puntuacion, "puntuar_ofertas_core", _sin_base)
    monkeypatch.setattr(server, "puntuar_ofertas_core", _sin_base)
    r = TestClient(api.app, raise_server_exceptions=False).post("/puntuar-ofertas", headers=CLAVE)
    assert r.status_code == 503 and "Notion" not in r.text
    f = server.app.test_client().post("/puntuar-ofertas", headers=CLAVE)
    assert f.status_code == 503 and "Notion" not in f.get_data(as_text=True)


@pytest.mark.bd
def test_another_users_scored_offer_never_makes_hers_a_duplicate(bd, monkeypatch):
    (a, email_a, _), (b, _, _) = _cuenta(bd), _cuenta(bd)
    _crear(b, _oferta())
    bd.execute(text("UPDATE ofertas_usuaria SET encaje = 1 WHERE usuario_id = :u"), {"u": b})
    fila = _crear(a, _oferta())[0]
    _exentas(monkeypatch, email_a)
    puntuacion.puntuar_ofertas_core()
    assert (_fila(bd, a, fila)["encaje"], _fila(bd, a, fila)["avisos"]) == (1000, [])
