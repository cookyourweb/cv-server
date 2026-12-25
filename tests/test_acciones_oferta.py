"""State actions on Postgres (F1-6a, D14/D15, R36/R37): atomic, owner-scoped, with a send lock."""
import uuid

import pytest
from sqlalchemy import text

from catalogo_ofertas import CatalogoOfertas
from repositorio_candidaturas import RepositorioCandidaturas
from test_migracion_0001 import _usuario, c, motor  # noqa: F401

pytestmark = pytest.mark.bd


def _oferta_lista(c, uid=None, email="rrhh@acme.test", carta="Hola", cv="https://cv.test/1"):  # noqa: F811
    """A row `En proceso` with everything Mandar needs: (repository, row id)."""
    repo = RepositorioCandidaturas(c, uid or _usuario(c))
    oferta = CatalogoOfertas(c).obtener_o_crear(
        f"https://acme.test/{uuid.uuid4().hex}", "Acme", "Dev", contacto_email=email)[0]
    fila = repo.crear_fila(oferta)[0]
    repo.transicion(fila, ["Pendiente"], "En proceso")
    candidatura = repo.registrar_candidatura(fila)
    for tipo, link, texto in (("cv", cv, None), ("carta", None, carta)):
        c.execute(text("INSERT INTO documentos (usuario_id, candidatura_id, tipo, link_drive, texto) "
                       "VALUES (:u, :c, :t, :l, :x)"),
                  {"u": repo._u, "c": candidatura, "t": tipo, "l": link, "x": texto})
    return repo, fila


def _envios(c, repo):  # noqa: F811
    return c.execute(text("SELECT fecha, detalle FROM eventos WHERE usuario_id = :u AND tipo = 'enviado_empresa'"),
                     {"u": repo._u}).all()


def _estado(repo, fila):
    f = repo.leer(fila)
    return f["estado"], f["intento_envio"]


def test_approving_twice_is_one_success_and_one_rejection(c):  # noqa: F811
    repo = RepositorioCandidaturas(c, _usuario(c))
    fila = repo.crear_fila(CatalogoOfertas(c).obtener_o_crear("https://acme.test/x1", "Acme", "Dev")[0])[0]
    assert repo.aplicar_accion(fila, "aprobar") == {"cambiado": True, "estado_actual": "En proceso", "intento": None}
    assert repo.aplicar_accion(fila, "aprobar") == {"cambiado": False, "estado_actual": "En proceso",
                                                    "motivo": "estado"}


def test_locking_stores_the_attempt_and_the_day_it_was_sent(c):  # noqa: F811
    repo, fila = _oferta_lista(c)
    hecho = repo.aplicar_accion(fila, "bloquear-envio")
    assert hecho["cambiado"] and hecho["intento"]
    assert _estado(repo, fila) == ("Enviado a empresa", hecho["intento"])
    [(fecha, detalle)] = _envios(c, repo)
    assert fecha and detalle == hecho["intento"]


def test_the_second_lock_is_rejected_and_sends_nothing_new(c):  # noqa: F811
    repo, fila = _oferta_lista(c)
    primero = repo.aplicar_accion(fila, "bloquear-envio")
    segundo = repo.aplicar_accion(fila, "bloquear-envio")
    assert segundo == {"cambiado": False, "estado_actual": "Enviado a empresa", "motivo": "estado"}
    assert _estado(repo, fila)[1] == primero["intento"]
    assert len(_envios(c, repo)) == 1


@pytest.mark.parametrize("falta, motivo", [({"email": None}, "email"), ({"carta": " "}, "carta"),
                                           ({"cv": "http://cv.test/1"}, "CV")])
def test_without_the_preconditions_nothing_is_marked(c, falta, motivo):  # noqa: F811
    repo, fila = _oferta_lista(c, **falta)
    hecho = repo.aplicar_accion(fila, "bloquear-envio")
    assert (hecho["cambiado"], hecho["estado_actual"]) == (False, "En proceso")
    assert motivo in hecho["motivo"]
    assert _estado(repo, fila) == ("En proceso", None) and not _envios(c, repo)


def test_her_correction_of_the_company_email_counts(c):  # noqa: F811
    repo, fila = _oferta_lista(c, email=None)
    c.execute(text("""UPDATE ofertas_usuaria SET correcciones = '{"contacto_email": "ok@acme.test"}' """
                   "WHERE usuario_id = :u AND id = :i"), {"u": repo._u, "i": fila})
    assert repo.aplicar_accion(fila, "bloquear-envio")["cambiado"]


@pytest.mark.parametrize("otro", [str(uuid.uuid4()), "no-es-uuid"])
def test_reverting_with_another_attempt_changes_nothing(c, otro):  # noqa: F811
    repo, fila = _oferta_lista(c)
    intento = repo.aplicar_accion(fila, "bloquear-envio")["intento"]
    hecho = repo.aplicar_accion(fila, "revertir-envio", intento=otro)
    assert hecho == {"cambiado": False, "estado_actual": "Enviado a empresa", "motivo": "intento"}
    assert _estado(repo, fila) == ("Enviado a empresa", intento) and len(_envios(c, repo)) == 1


def test_reverting_with_its_attempt_frees_the_offer_and_removes_the_event(c):  # noqa: F811
    repo, fila = _oferta_lista(c)
    intento = repo.aplicar_accion(fila, "bloquear-envio")["intento"]
    assert repo.aplicar_accion(fila, "revertir-envio", intento=intento)["cambiado"]
    assert _estado(repo, fila) == ("En proceso", None) and not _envios(c, repo)


def test_reverting_keeps_an_earlier_real_send(c):  # noqa: F811
    repo, fila = _oferta_lista(c)
    candidatura = repo.registrar_candidatura(fila)
    c.execute(text("INSERT INTO eventos (usuario_id, candidatura_id, tipo, fecha) "
                   "VALUES (:u, :c, 'enviado_empresa', '2026-01-01')"), {"u": repo._u, "c": candidatura})
    intento = repo.aplicar_accion(fila, "bloquear-envio")["intento"]
    repo.aplicar_accion(fila, "revertir-envio", intento=intento)
    [(fecha, _)] = _envios(c, repo)
    assert str(fecha) == "2026-01-01"


def test_reverting_requires_an_attempt(c):  # noqa: F811
    repo, fila = _oferta_lista(c)
    repo.aplicar_accion(fila, "bloquear-envio")
    with pytest.raises(ValueError):
        repo.aplicar_accion(fila, "revertir-envio")


@pytest.mark.parametrize("accion", ["aprobar", "descartar", "bloquear-envio", "revertir-envio"])
def test_someone_elses_row_is_the_same_miss_as_a_missing_one(c, accion):  # noqa: F811
    repo, fila = _oferta_lista(c)
    ajena = RepositorioCandidaturas(c, _usuario(c))
    for i in (fila, str(uuid.uuid4())):
        assert ajena.aplicar_accion(i, accion, intento=str(uuid.uuid4())) is None
    assert _estado(repo, fila) == ("En proceso", None)
