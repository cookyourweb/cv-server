"""Migration 0011_catalogo_y_capa_usuaria: catalogo compartido + capa personal por usuaria.

Schema tests run in a rolled-back transaction; the round trips are destructive (bd_destructiva).
"""
import uuid

import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError

from test_migracion_0001 import _alembic, _rechaza, _usuario, c, motor  # noqa: F401

pytestmark = pytest.mark.bd

NUEVAS = ["candidaturas", "documentos", "eventos", "huellas_eliminadas", "ofertas",
          "ofertas_embeddings", "ofertas_notion", "ofertas_usuaria"]
VECTOR = "[" + ",".join(["0.1"] * 768) + "]"


def _oferta(c, url=None):  # noqa: F811
    return c.execute(text(
        "INSERT INTO ofertas (url_normalizada, empresa, puesto) VALUES (:u, 'Acme', 'Dev') RETURNING id"),
        {"u": url or f"https://acme.test/{uuid.uuid4().hex}"}).scalar_one()


def _personal(c, uid, oid, estado="Pendiente"):  # noqa: F811
    return c.execute(text(
        "INSERT INTO ofertas_usuaria (usuario_id, oferta_id, estado) VALUES (:u, :o, :e) RETURNING id"),
        {"u": uid, "o": oid, "e": estado}).scalar_one()


def _candidatura(c, uid, op_id):  # noqa: F811
    return c.execute(text(
        "INSERT INTO candidaturas (usuario_id, oferta_usuaria_id) VALUES (:u, :p) RETURNING id"),
        {"u": uid, "p": op_id}).scalar_one()


def _tablas(motor):  # noqa: F811
    return set(inspect(motor).get_table_names())


# --- R6: ida y vuelta ---------------------------------------------------------------------------

@pytest.mark.bd_destructiva
def test_downgrade_to_0010_drops_only_the_new_tables_and_upgrade_restores_them(motor, url_de_pruebas):  # noqa: F811
    antes = _tablas(motor) - set(NUEVAS) - {"ficha_usuaria"}  # 0013, also undone on the way down
    try:
        _alembic(command.downgrade, "0010_embeddings_clave_usuaria", url_de_pruebas)
        assert not set(NUEVAS) & _tablas(motor)
        assert antes <= _tablas(motor)
        _alembic(command.upgrade, "head", url_de_pruebas)
        assert set(NUEVAS) <= _tablas(motor)
    finally:
        _alembic(command.upgrade, "head", url_de_pruebas)


@pytest.mark.bd_destructiva
def test_downgrade_refuses_when_two_users_have_personal_rows(motor, url_de_pruebas):  # noqa: F811
    with motor.begin() as conexion:
        a, b = _usuario(conexion), _usuario(conexion)
        oid = _oferta(conexion)
        _personal(conexion, a, oid)
        _personal(conexion, b, oid)
    try:
        with pytest.raises(RuntimeError, match="more than one user"):
            _alembic(command.downgrade, "0010_embeddings_clave_usuaria", url_de_pruebas)
        assert "ofertas_usuaria" in _tablas(motor)
    finally:
        # la capa personal cae con las usuarias (CASCADE); despues se puede borrar la oferta (RESTRICT)
        with motor.begin() as conexion:
            conexion.execute(text("DELETE FROM usuarios WHERE id IN (:a, :b)"), {"a": a, "b": b})
            conexion.execute(text("DELETE FROM ofertas WHERE id = :o"), {"o": oid})
        _alembic(command.upgrade, "head", url_de_pruebas)


# --- R1-R5: restricciones -----------------------------------------------------------------------

def test_same_normalized_url_is_rejected(c):  # noqa: F811
    _oferta(c, "https://acme.test/x")
    _rechaza(c, "INSERT INTO ofertas (url_normalizada, empresa, puesto) VALUES ('https://acme.test/x','B','C')")


def test_the_catalogue_has_no_owner_column(motor):  # noqa: F811
    assert "usuario_id" not in {col["name"] for col in inspect(motor).get_columns("ofertas")}


def test_personal_row_requires_an_owner(c):  # noqa: F811
    oid = _oferta(c)
    _rechaza(c, "INSERT INTO ofertas_usuaria (oferta_id) VALUES (:o)", o=oid)


def test_the_same_pair_user_offer_cannot_repeat(c):  # noqa: F811
    a, oid = _usuario(c), _oferta(c)
    _personal(c, a, oid)
    _rechaza(c, "INSERT INTO ofertas_usuaria (usuario_id, oferta_id) VALUES (:u, :o)", u=a, o=oid)


def test_one_offer_for_two_users_is_one_offer_and_two_rows(c):  # noqa: F811
    a, b, oid = _usuario(c), _usuario(c), _oferta(c)
    _personal(c, a, oid)
    _personal(c, b, oid)
    assert c.execute(text("SELECT count(*) FROM ofertas WHERE id = :o"), {"o": oid}).scalar_one() == 1
    assert c.execute(text("SELECT count(*) FROM ofertas_usuaria WHERE oferta_id = :o"), {"o": oid}).scalar_one() == 2


def test_a_candidature_of_a_cannot_point_at_the_row_of_b(c):  # noqa: F811
    a, b, oid = _usuario(c), _usuario(c), _oferta(c)
    fila_b = _personal(c, b, oid)
    _rechaza(c, "INSERT INTO candidaturas (usuario_id, oferta_usuaria_id) VALUES (:u, :p)", u=a, p=fila_b)


def test_documents_and_events_follow_the_owner_of_the_candidature(c):  # noqa: F811
    a, b, oid = _usuario(c), _usuario(c), _oferta(c)
    cand = _candidatura(c, a, _personal(c, a, oid))
    _rechaza(c, "INSERT INTO documentos (usuario_id, candidatura_id, tipo) VALUES (:u, :k, 'cv')", u=b, k=cand)
    _rechaza(c, "INSERT INTO eventos (usuario_id, candidatura_id, tipo, fecha) "
                "VALUES (:u, :k, 'x', now()::date)", u=b, k=cand)


def test_state_enviado_a_empresa_is_accepted_and_unknown_state_is_not(c):  # noqa: F811
    a, oid = _usuario(c), _oferta(c)
    _personal(c, a, oid, "Enviado a empresa")
    _rechaza(c, "INSERT INTO ofertas_usuaria (usuario_id, oferta_id, estado) "
                "VALUES (:u, :o, 'Inventado')", u=a, o=_oferta(c))


def test_intento_envio_only_with_state_enviado_a_empresa(c):  # noqa: F811
    a, oid = _usuario(c), _oferta(c)
    _rechaza(c, "INSERT INTO ofertas_usuaria (usuario_id, oferta_id, estado, intento_envio) "
                "VALUES (:u, :o, 'En proceso', gen_random_uuid())", u=a, o=oid)
    c.execute(text("INSERT INTO ofertas_usuaria (usuario_id, oferta_id, estado, intento_envio) "
                   "VALUES (:u, :o, 'Enviado a empresa', gen_random_uuid())"), {"u": a, "o": oid})


def test_notion_page_id_is_unique_and_normalised(c):  # noqa: F811
    pagina = uuid.uuid4().hex
    c.execute(text("INSERT INTO ofertas_notion (notion_page_id, ambigua) VALUES (:p, true)"), {"p": pagina})
    _rechaza(c, "INSERT INTO ofertas_notion (notion_page_id, ambigua) VALUES (:p, true)", p=pagina)
    _rechaza(c, "INSERT INTO ofertas_notion (notion_page_id, ambigua) VALUES ('NO-ES-HEX', true)")


def test_there_is_no_partial_index_on_aprobado(c):  # noqa: F811
    indices = c.execute(text("SELECT indexdef FROM pg_indexes WHERE tablename = 'ofertas_usuaria'")).scalars().all()
    assert indices and not [i for i in indices if "Aprobado" in i]


# --- R2: embeddings por oferta ------------------------------------------------------------------

def test_embeddings_are_unique_per_offer_and_model_and_carry_a_fingerprint(c):  # noqa: F811
    oid = _oferta(c)
    sql = ("INSERT INTO ofertas_embeddings (oferta_id, modelo, huella, vector) "
           "VALUES (:o, 'm', :h, CAST(:v AS vector))")
    c.execute(text(sql), {"o": oid, "h": "h1", "v": VECTOR})
    with pytest.raises(DBAPIError):
        with c.begin_nested():
            c.execute(text(sql), {"o": oid, "h": "h1", "v": VECTOR})
    # mismo modelo + misma huella = ya esta calculado: el upsert no cambia nada
    c.execute(text(sql + " ON CONFLICT (oferta_id, modelo) DO NOTHING"), {"o": oid, "h": "h1", "v": VECTOR})
    assert c.execute(text("SELECT count(*) FROM ofertas_embeddings WHERE oferta_id = :o"), {"o": oid}).scalar_one() == 1
    _rechaza(c, "INSERT INTO ofertas_embeddings (oferta_id, modelo, vector) VALUES (:o, 'otro', CAST(:v AS vector))",
             o=oid, v=VECTOR)


def test_deleting_an_offer_with_personal_rows_is_restricted(c):  # noqa: F811
    a, oid = _usuario(c), _oferta(c)
    _personal(c, a, oid)
    _rechaza(c, "DELETE FROM ofertas WHERE id = :o", o=oid)
