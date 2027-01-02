"""F1-5b: /generar-cv and /generar-carta by `oferta_id` (R42, D19, D24)."""
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import api
import base_de_datos
import byok
import cuota
import notion
import server
from fuente_master import MasterResuelto
from repositorio_candidaturas import RepositorioCandidaturas
from test_busqueda_catalogo import _crear, _oferta, bd, llamadas  # noqa: F401
from test_fuente_datos import _cuenta, sin_notion  # noqa: F401
from test_migracion_0001 import c, motor  # noqa: F401
from test_ofertas_por_id import sin_cuentas_previas  # noqa: F401

CLAVE = {"X-Clave-Maquina": "clave-de-prueba"}
RUTAS = ("/generar-cv", "/generar-carta")
AJENO = {"email": "otra@ejemplo.es", "empresa": "Cuerpo SA", "puesto": "Del cuerpo",
         "descripcion": "texto del cuerpo", "contacto": "Nadie"}


@pytest.fixture
def modelo(monkeypatch):
    """Fake LLM, master, DOCX and Drive. Records the prompts."""
    prompts = []
    monkeypatch.setattr(server, "CLAVE_MAQUINA", CLAVE["X-Clave-Maquina"])
    monkeypatch.setattr(cuota, "_usuaria_sujeta", lambda _email: None)
    monkeypatch.setattr(server, "call_llm_calidad",
                        lambda p, **_kw: prompts.append(p) or server.RespuestaLLM("Texto.", "modelo-falso"))
    monkeypatch.setattr(server, "_resolver_master", lambda _u, idioma, email: MasterResuelto(
        f"MASTER DE {email}", "", idioma, False))
    monkeypatch.setattr(server, "generar_docx_con_cabecera", lambda *a, **k: b"docx")
    monkeypatch.setattr(server, "subir_cv_a_drive", lambda _b, _n, **_k: "https://drive.test/cv")
    return prompts


def _pedir(ruta, **cuerpo):
    return TestClient(api.app).post(ruta, json=cuerpo, headers=CLAVE)


def _explota(*_a, **_k):
    raise AssertionError("looked up by company and position")


# --- Postgres: the store decides owner and data --------------------------------------------------

@pytest.mark.bd
@pytest.mark.parametrize("ruta", RUTAS)
@pytest.mark.parametrize("por_enlace_viejo", [False, True])
def test_the_offer_of_B_is_generated_with_Bs_profile_whatever_the_body_says(bd, modelo, monkeypatch,  # noqa: F811
                                                                           ruta, por_enlace_viejo):
    monkeypatch.setattr(server, "buscar_oferta_en_notion", _explota)
    monkeypatch.setattr(server, "guardar_link_cv_en_notion", _explota)
    (_, email_a, _), (b, email_b, _) = _cuenta(bd), _cuenta(bd)
    fila, _ = _crear(b, _oferta(empresa="Almacen SL", descripcion="texto guardado"))
    bd.execute(text("UPDATE ofertas SET contacto_nombre = 'Lucia' WHERE empresa = 'Almacen SL'"))
    pedido = fila
    if por_enlace_viejo:
        pedido = uuid.uuid4().hex
        bd.execute(text("INSERT INTO ofertas_notion (notion_page_id, usuario_id, oferta_usuaria_id) "
                        "VALUES (:p, :u, :f)"), {"p": pedido, "u": b, "f": fila})
    r = _pedir(ruta, oferta_id=pedido, **{**AJENO, "email": email_a})
    assert r.status_code == 200, r.text
    assert r.json()["email"] == email_b
    [prompt] = modelo
    assert f"MASTER DE {email_b}" in prompt and "Almacen SL" in prompt and "texto guardado" in prompt
    assert not any(dato in prompt for dato in (email_a, "Cuerpo SA", "Del cuerpo", "texto del cuerpo", "Nadie"))
    assert ("Lucia" in prompt) is (ruta == "/generar-carta")
    guardada = RepositorioCandidaturas(bd, b).detalle(fila)
    if ruta == "/generar-cv":
        assert (guardada["cv"], guardada["cv_usado"][-5:], guardada["fecha_envio"]) == (
            "https://drive.test/cv", ".docx", None)


@pytest.mark.bd
@pytest.mark.parametrize("ruta", RUTAS)
@pytest.mark.usefixtures("sin_cuentas_previas")
def test_without_oferta_id_and_two_users_the_answer_is_422(bd, modelo, ruta):  # noqa: F811
    _, email, _ = _cuenta(bd)
    datos = {"email": email, "empresa": "Acme", "puesto": "Dev"}
    assert _pedir(ruta, **datos).status_code == 200
    _cuenta(bd)
    r = _pedir(ruta, **datos)
    assert r.status_code == 422 and "oferta_id" in r.json()["error"]
    assert len(modelo) == 1


@pytest.mark.bd
@pytest.mark.parametrize("ruta", RUTAS)
def test_an_unknown_offer_is_404_and_generates_nothing(bd, modelo, ruta):  # noqa: F811
    assert _pedir(ruta, oferta_id=str(uuid.uuid4())).status_code == 404
    assert modelo == []


@pytest.mark.bd
@pytest.mark.parametrize("ruta", RUTAS)
def test_without_a_master_in_neon_nothing_is_generated_and_no_trial_is_spent(bd, modelo, monkeypatch,  # noqa: F811
                                                                            ruta):
    monkeypatch.setattr(server, "_resolver_master", lambda _u, idioma, _e: MasterResuelto("", "", idioma, False))
    monkeypatch.setattr(base_de_datos, "configurada", lambda: True)
    monkeypatch.setattr(byok, "resolver_generacion_por_email", _explota)
    uid = _cuenta(bd)[0]
    r = _pedir(ruta, oferta_id=_crear(uid, _oferta())[0])
    assert r.status_code == 409 and "CV maestro" in r.json()["error"]
    assert modelo == []


# --- Notion (Phase A) ----------------------------------------------------------------------------

PAGINA = "a" * 32


@pytest.fixture
def en_notion(monkeypatch, modelo):
    monkeypatch.delenv("FUENTE_DATOS", raising=False)
    oferta = {"empresa": "Ficha SL", "puesto": "De la ficha", "descripcion": "texto de la ficha",
              "idioma": "es", "nombre_contacto": "Lucia", "duenas": ["b" * 32]}
    enlaces = []
    monkeypatch.setattr(notion, "leer_oferta_por_id", lambda i: oferta if i == PAGINA else None)
    monkeypatch.setattr(notion, "email_de_usuaria", lambda i: {"b" * 32: "b@ejemplo.es"}.get(i))
    monkeypatch.setattr(notion, "anotar_cv_en_pagina", lambda *a: enlaces.append(a) or True)
    monkeypatch.setattr(server, "buscar_usuario_por_email", lambda e: {"nombre": "Bea", "cv_master_url": "https://d"})
    monkeypatch.setattr(server, "buscar_oferta_en_notion", _explota)
    monkeypatch.setattr(server, "guardar_link_cv_en_notion", _explota)
    return oferta, enlaces, modelo


@pytest.mark.parametrize("ruta", RUTAS)
def test_on_notion_the_page_decides_owner_and_data_and_gets_the_link(en_notion, ruta):
    _, enlaces, prompts = en_notion
    r = _pedir(ruta, oferta_id=PAGINA, **AJENO)
    assert r.status_code == 200 and r.json()["email"] == "b@ejemplo.es", r.text
    assert "Ficha SL" in prompts[0] and "Cuerpo SA" not in prompts[0]
    if ruta == "/generar-cv":
        [(pagina, link, nombre)] = enlaces
        assert (pagina, link) == (PAGINA, "https://drive.test/cv") and nombre.endswith(".docx")


@pytest.mark.parametrize("ruta", RUTAS)
def test_on_notion_an_incomplete_page_is_not_completed_by_company_and_position(en_notion, ruta):
    oferta, _, _ = en_notion
    oferta.update(descripcion="", idioma="", nombre_contacto="")  # `_explota` fails if searched by name
    assert _pedir(ruta, oferta_id=PAGINA).status_code == 200


def test_on_notion_without_oferta_id_two_users_still_generate_by_name(monkeypatch, modelo):
    """Today's n8n: no `oferta_id` until F1-7, so nothing may change for it."""
    monkeypatch.delenv("FUENTE_DATOS", raising=False)
    anotadas = []
    monkeypatch.setattr(server, "paginas_usuarios_activos", lambda: [{"id": "1"}, {"id": "2"}])
    monkeypatch.setattr(server, "buscar_usuario_por_email", lambda _e: {"nombre": "Bea", "cv_master_url": "https://d"})
    monkeypatch.setattr(server, "buscar_oferta_en_notion", lambda *_a: None)
    monkeypatch.setattr(server, "guardar_link_cv_en_notion", lambda e, p, *_a: anotadas.append((e, p)) or True)
    assert _pedir("/generar-cv", email="b@ejemplo.es", empresa="Acme", puesto="Dev").status_code == 200
    assert anotadas == [("Acme", "Dev")]


@pytest.mark.parametrize("ruta", RUTAS)
@pytest.mark.parametrize("falta", ["email", "empresa", "puesto"])
def test_without_oferta_id_the_three_fields_are_still_required(modelo, ruta, falta):
    datos = {"email": "a@b.com", "empresa": "Acme", "puesto": "Dev"}
    assert _pedir(ruta, **{**datos, falta: ""}).status_code == 422
    assert _pedir(ruta, **{k: v for k, v in datos.items() if k != falta}).status_code == 422
    assert modelo == []
