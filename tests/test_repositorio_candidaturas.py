"""RepositorioCandidaturas (F1-3): dueña obligatoria, aislamiento A/B, huellas, duplicadas, carrera."""
import threading
import time
import uuid

import pytest
from sqlalchemy import text

from catalogo_ofertas import CatalogoOfertas
from repositorio_candidaturas import RepositorioCandidaturas
from test_migracion_0001 import _usuario, c, motor  # noqa: F401

pytestmark = pytest.mark.bd

VECTOR_X = [1.0] + [0.0] * 767
VECTOR_PARECIDO = [1.0, 0.001] + [0.0] * 766
MODELO = "modelo-de-prueba"


def _oferta(c, url=None, puesto="Dev"):  # noqa: F811
    return CatalogoOfertas(c).obtener_o_crear(url or f"https://acme.test/{uuid.uuid4().hex}", "Acme", puesto)[0]


def _vector(c, oferta_id, vector):  # noqa: F811
    c.execute(text("INSERT INTO ofertas_embeddings (oferta_id, modelo, huella, vector) "
                   "VALUES (:o, :m, 'h', CAST(:v AS vector))"),
              {"o": oferta_id, "m": MODELO, "v": "[" + ",".join(map(str, vector)) + "]"})


def _volcado(c, uid):  # noqa: F811
    """Everything of one user, as text, to compare byte for byte."""
    return c.execute(text(
        "SELECT coalesce(jsonb_agg(to_jsonb(ou) ORDER BY ou.id)::text, '') || '|' || "
        "(SELECT coalesce(jsonb_agg(to_jsonb(h) ORDER BY h.url_normalizada)::text, '') "
        "   FROM huellas_eliminadas h WHERE h.usuario_id = :u) || '|' || "
        "(SELECT coalesce(jsonb_agg(to_jsonb(ca) ORDER BY ca.id)::text, '') "
        "   FROM candidaturas ca WHERE ca.usuario_id = :u) "
        "FROM ofertas_usuaria ou WHERE ou.usuario_id = :u"), {"u": uid}).scalar_one()


@pytest.fixture
def ab(c):  # noqa: F811
    """A owns one row, B owns one row of the SAME catalogue offer plus a deleted one."""
    a, b = _usuario(c), _usuario(c)
    repo_a, repo_b = RepositorioCandidaturas(c, a), RepositorioCandidaturas(c, b)
    compartida = _oferta(c)
    fila_a, _ = repo_a.crear_fila(compartida)
    fila_b, _ = repo_b.crear_fila(compartida)
    repo_b.registrar_candidatura(fila_b, via_envio="email")
    borrada = _oferta(c)
    id_borrada, _ = repo_b.crear_fila(borrada)
    url_borrada = CatalogoOfertas(c).leer(borrada)["url_normalizada"]
    assert repo_b.eliminar(id_borrada)
    return repo_a, repo_b, fila_a, fila_b, url_borrada, b


# --- R7: la dueña es obligatoria ----------------------------------------------------------------

def test_it_cannot_be_built_without_an_owner(c):  # noqa: F811
    with pytest.raises(TypeError):
        RepositorioCandidaturas(c)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        RepositorioCandidaturas(c, None)


# --- R8: aislamiento A/B ------------------------------------------------------------------------

def test_listing_shows_only_the_owners_rows(c, ab):  # noqa: F811
    repo_a, repo_b, fila_a, fila_b, *_ = ab
    assert [f["id"] for f in repo_a.listar()] == [fila_a]
    assert [f["id"] for f in repo_b.listar()] == [fila_b]


def test_reading_someone_elses_id_is_the_same_miss_as_a_missing_one(c, ab):  # noqa: F811
    repo_a, _, _, fila_b, *_ = ab
    assert repo_a.leer(fila_b) is None
    assert repo_a.leer(fila_b) == repo_a.leer(str(uuid.uuid4())) == repo_a.leer("no-es-uuid")


def test_every_write_of_A_on_a_row_of_B_touches_nothing_and_looks_like_a_miss(c, ab):  # noqa: F811
    repo_a, _, _, fila_b, url_borrada, b = ab
    antes = _volcado(c, b)
    assert repo_a.editar(fila_b, notas="pisada") is None
    assert repo_a.transicion(fila_b, ["Pendiente"], "Descartado") is None
    assert repo_a.registrar_candidatura(fila_b, via_envio="hackeada") is None
    assert repo_a.eliminar(fila_b) is False
    assert repo_a.restaurar(url_borrada) is None
    assert _volcado(c, b) == antes


def test_a_write_by_id_of_a_missing_row_gives_the_same_answers(c, ab):  # noqa: F811
    repo_a, *_ = ab
    falso = str(uuid.uuid4())
    assert (repo_a.editar(falso, notas="x"), repo_a.transicion(falso, ["Pendiente"], "Descartado"),
            repo_a.registrar_candidatura(falso), repo_a.eliminar(falso)) == (None, None, None, False)


def test_the_same_catalogue_offer_gives_each_user_her_own_row(c, ab):  # noqa: F811
    repo_a, repo_b, fila_a, fila_b, *_ = ab
    assert fila_a != fila_b
    repo_a.editar(fila_a, notas="solo de A")
    assert repo_b.leer(fila_b)["notas"] is None
    assert c.execute(text("SELECT count(DISTINCT oferta_id) FROM ofertas_usuaria "
                          "WHERE id IN (:a, :b)"), {"a": fila_a, "b": fila_b}).scalar_one() == 1


# --- comportamiento del dueño -------------------------------------------------------------------

def test_transition_outside_the_allowed_states_changes_nothing(c, ab):  # noqa: F811
    repo_a, _, fila_a, *_ = ab
    antes = repo_a.leer(fila_a)
    assert repo_a.transicion(fila_a, ["En proceso"], "Enviado a empresa") is None
    assert repo_a.leer(fila_a) == antes


def test_sending_lock_stores_an_attempt_and_leaving_the_state_clears_it(c, ab):  # noqa: F811
    repo_a, _, fila_a, *_ = ab
    assert repo_a.transicion(fila_a, ["Pendiente", "Aprobado"], "En proceso")["intento_envio"] is None
    bloqueada = repo_a.transicion(fila_a, ["En proceso"], "Enviado a empresa")
    assert bloqueada["estado"] == "Enviado a empresa" and bloqueada["intento_envio"]
    assert repo_a.transicion(fila_a, ["Enviado a empresa"], "En proceso")["intento_envio"] is None


def test_edit_only_accepts_the_editable_fields(c, ab):  # noqa: F811
    repo_a, _, fila_a, *_ = ab
    assert repo_a.editar(fila_a, notas="hola", fase="1ª")["notas"] == "hola"
    for prohibido in ({"usuario_id": str(uuid.uuid4())}, {"estado": "Aprobado"}, {"oferta_id": "x"}):
        with pytest.raises(ValueError):
            repo_a.editar(fila_a, **prohibido)


def test_registering_the_application_twice_keeps_one_row(c, ab):  # noqa: F811
    repo_a, _, fila_a, *_ = ab
    primera = repo_a.registrar_candidatura(fila_a, via_envio="email")
    assert repo_a.registrar_candidatura(fila_a, via_envio="portal") == primera
    assert c.execute(text("SELECT via_envio FROM candidaturas WHERE id = :i"), {"i": primera}).scalar_one() == "portal"


# --- huellas ------------------------------------------------------------------------------------

def test_delete_leaves_a_fingerprint_and_the_row_is_not_re_imported(c, ab):  # noqa: F811
    _, repo_b, _, _, url_borrada, b = ab
    assert c.execute(text("SELECT count(*) FROM huellas_eliminadas WHERE usuario_id = :u AND url_normalizada = :l"),
                     {"u": b, "l": url_borrada}).scalar_one() == 1
    oferta = c.execute(text("SELECT id FROM ofertas WHERE url_normalizada = :l"), {"l": url_borrada}).scalar_one()
    assert repo_b.crear_fila(oferta) is None
    assert all(f["url_normalizada"] != url_borrada for f in repo_b.listar())


def test_restore_recreates_the_row_and_lifts_the_fingerprint(c, ab):  # noqa: F811
    _, repo_b, _, _, url_borrada, b = ab
    restaurada = repo_b.restaurar(url_borrada)
    assert restaurada and repo_b.leer(restaurada)["url_normalizada"] == url_borrada
    assert repo_b.restaurar(url_borrada) is None
    assert c.execute(text("SELECT count(*) FROM huellas_eliminadas WHERE usuario_id = :u"), {"u": b}).scalar_one() == 0


# --- R10: posible_duplicada solo dentro de la misma usuaria -------------------------------------

def test_possible_duplicate_looks_only_at_the_users_own_offers(c):  # noqa: F811
    a, b = _usuario(c), _usuario(c)
    repo_a, repo_b = RepositorioCandidaturas(c, a), RepositorioCandidaturas(c, b)
    x, parecida = _oferta(c), _oferta(c, puesto="Dev II")
    _vector(c, x, VECTOR_X)
    _vector(c, parecida, VECTOR_PARECIDO)
    repo_a.crear_fila(x)
    # B no tiene X: ni se marca ni se revela que existe
    fila_b, _ = repo_b.crear_fila(parecida)
    assert repo_b.mas_parecida(parecida, MODELO) is None
    assert repo_b.marcar_si_duplicada(fila_b, parecida, MODELO) is False
    assert "posible_duplicada" not in repo_b.leer(fila_b)["avisos"]
    # A si tiene X: su fila nueva se marca
    fila_a, _ = repo_a.crear_fila(parecida)
    assert repo_a.marcar_si_duplicada(fila_a, parecida, MODELO) is True
    assert repo_a.marcar_si_duplicada(fila_a, parecida, MODELO) is True
    assert repo_a.leer(fila_a)["avisos"] == ["posible_duplicada"]


# --- D14/D15: exactamente una gana ---------------------------------------------------------------

def test_two_simultaneous_transitions_exactly_one_wins(motor):  # noqa: F811
    with motor.begin() as sembrar:
        uid = _usuario(sembrar)
        oferta = _oferta(sembrar)
        fila, _ = RepositorioCandidaturas(sembrar, uid).crear_fila(oferta)
        RepositorioCandidaturas(sembrar, uid).transicion(fila, ["Pendiente"], "En proceso")
    resultados = []
    try:
        primera, segunda = motor.connect(), motor.connect()
        t1 = primera.begin()
        resultados.append(RepositorioCandidaturas(primera, uid).transicion(fila, ["En proceso"], "Enviado a empresa"))

        def competidora():
            with segunda.begin():
                resultados.append(RepositorioCandidaturas(segunda, uid).transicion(
                    fila, ["En proceso"], "Enviado a empresa"))

        hilo = threading.Thread(target=competidora)
        hilo.start()
        time.sleep(0.5)          # la segunda queda esperando el cerrojo de fila de la primera
        t1.commit()
        hilo.join(10)
        assert not hilo.is_alive()
        assert sorted(r is None for r in resultados) == [False, True]
    finally:
        primera.close()
        segunda.close()
        with motor.begin() as limpiar:
            limpiar.execute(text("DELETE FROM usuarios WHERE id = :u"), {"u": uid})
            limpiar.execute(text("DELETE FROM ofertas WHERE id = :o"), {"o": oferta})
