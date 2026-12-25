"""F1-5c: the offer match reads HER row of the live store (R8, R17, R22)."""
import uuid

import pytest
from flask import Flask, g
from sqlalchemy import text

import drive
import encaje_core
import rutas_encaje
from errores import CVError
from test_busqueda_catalogo import _crear, _oferta
from test_fuente_datos import _cuenta, sin_notion  # noqa: F401
from test_migracion_0001 import c, motor  # noqa: F401

DESCRIPCION = "Buscamos React y Python."


@pytest.fixture
def bd(c, monkeypatch, sin_notion):  # noqa: F811
    monkeypatch.setattr("base_de_datos.transaccion", lambda: __import__("contextlib").nullcontext(c))
    monkeypatch.setattr("base_de_datos.configurada", lambda: True)
    monkeypatch.setattr("embeddings.embeddings", lambda textos: [[1.0] + [0.0] * 767 for _ in textos])
    monkeypatch.setattr(drive, "leer_cv_master_desde_drive",  # her master: what her profile lists
                        lambda usuario, idioma: drive.MasterCV(f"Proyectos con {' '.join(usuario['stack'])}", ""))
    return c


def _dos(bd):  # noqa: F811
    """Two accounts with the same offer; A works with React and B with Python."""
    (a, email_a, _), (b, email_b, _) = _cuenta(bd), _cuenta(bd)
    bd.execute(text("UPDATE perfil SET stack = ARRAY['python'] WHERE usuario_id = :u"), {"u": b})
    oferta = _oferta(descripcion=DESCRIPCION)
    return (str(a), email_a, _crear(a, oferta)[0]), (str(b), email_b, _crear(b, oferta)[0])


def _cubiertos(match):
    return {c_["requisito"] for c_ in match["cubiertos"]}


@pytest.mark.bd
def test_each_user_gets_the_match_of_her_own_profile_on_the_same_offer(bd):
    (a, email_a, fila_a), (b, email_b, fila_b) = _dos(bd)
    de_a = encaje_core.encaje_de_oferta_core(a, email_a, fila_a)
    de_b = encaje_core.encaje_de_oferta_core(b, email_b, fila_b)
    assert "React" in _cubiertos(de_a) and "Python" not in _cubiertos(de_a)
    assert "Python" in _cubiertos(de_b) and "React" not in _cubiertos(de_b)


@pytest.mark.bd
@pytest.mark.parametrize("pedido", ["ajena", str(uuid.uuid4()), "no-es-un-id", "x" * 65])
def test_another_users_unknown_and_malformed_ids_are_the_same_404(bd, pedido):
    (a, email_a, _), (_, _, fila_b) = _dos(bd)
    with pytest.raises(CVError) as error:
        encaje_core.encaje_de_oferta_core(a, email_a, fila_b if pedido == "ajena" else pedido)
    assert (error.value.status, error.value.message) == (404, "no encontrado")


@pytest.mark.bd
def test_the_batch_answers_only_her_offers_under_the_id_as_sent(bd):
    (a, email_a, fila_a), (_, _, fila_b) = _dos(bd)
    plano = fila_a.replace("-", "").upper()
    assert list(encaje_core.encajes_batch_core(a, email_a, [fila_b, plano, "nada"])) == [plano]
    assert encaje_core.encajes_batch_core(a, email_a, [fila_b]) == {}


@pytest.mark.bd
def test_her_corrected_description_is_the_one_matched(bd):
    (a, email_a, fila_a), _ = _dos(bd)
    bd.execute(text("UPDATE ofertas_usuaria SET correcciones = CAST(:c AS jsonb) WHERE id = :i"),
               {"c": '{"descripcion": "Solo Kubernetes."}', "i": fila_a})
    assert "React" not in _cubiertos(encaje_core.encaje_de_oferta_core(a, email_a, fila_a))


@pytest.mark.bd
def test_without_her_neon_id_it_is_unavailable_not_not_found(bd):
    (_, email_a, fila_a), _ = _dos(bd)
    with pytest.raises(CVError) as error:
        encaje_core.encaje_de_oferta_core(None, email_a, fila_a)
    assert error.value.status == 503


@pytest.mark.bd
def test_the_flask_routes_read_the_same_store(bd):
    (a, email_a, fila_a), (_, _, fila_b) = _dos(bd)

    def con_usuaria(funcion):
        def envuelta(**kwargs):
            g.usuario_id, g.identidad = a, type("I", (), {"email": email_a})()
            return funcion(**kwargs)
        envuelta.__name__ = funcion.__name__
        return envuelta

    app = Flask(__name__)
    app.register_blueprint(rutas_encaje.crear_blueprint(con_usuaria))
    cliente = app.test_client()
    assert "React" in _cubiertos(cliente.get(f"/ofertas/{fila_a}/encaje").get_json())
    assert cliente.get(f"/ofertas/{fila_b}/encaje").status_code == 404
    assert list(cliente.post("/encajes", json={"ids": [fila_a, fila_b]}).get_json()) == [fila_a]
