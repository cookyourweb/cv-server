"""Adzuna as the job source, and one search per role of each user.

Why: on 31 Dec 2026 every user got the same 10 offers. Remotive's public API now
returns the same 10 jobs whatever you search ("zzzzqqq" included) and the
Tecnoempleo RSS answers 403. Adzuna honours the search term, so two users with
different roles must get different searches.
"""
import logging

import pytest
import requests

import real_jobs

CLAVE = "adzuna-clave-secreta-123"


class Respuesta:
    def __init__(self, datos, codigo=200):
        self._datos = datos
        self.status_code = codigo

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} for url ...app_key={CLAVE}", response=self)

    def json(self):
        return self._datos


RAW = {
    "id": "4975123",
    "title": "Senior Product Engineer (remoto)",
    "description": "<b>Buscamos</b> una Product Engineer con React &amp; Python.",
    "company": {"display_name": "Acme Labs"},
    "location": {"display_name": "Madrid, Comunidad de Madrid"},
    "redirect_url": "https://www.adzuna.es/land/ad/4975123",
    "created": "2026-12-29T10:15:00Z",
    "salary_min": 55000,
    "salary_max": 70000,
    "contract_type": "permanent",
}


@pytest.fixture
def claves(monkeypatch):
    monkeypatch.setenv("ADZUNA_APP_ID", "id-de-prueba")
    monkeypatch.setenv("ADZUNA_APP_KEY", CLAVE)


@pytest.fixture
def peticiones(monkeypatch):
    hechas = []

    def get(url, params=None, **kw):
        hechas.append((url, dict(params or {})))
        return Respuesta({"results": [RAW]})

    monkeypatch.setattr(requests, "get", get)
    return hechas


# --- normalising one offer -----------------------------------------------------------------------

def test_an_adzuna_offer_maps_to_the_unified_schema():
    o = real_jobs.normalizar_oferta_adzuna(RAW)
    assert o["id"] == "adzuna-4975123"
    assert o["source"] == "adzuna"
    assert o["empresa"] == "Acme Labs"
    assert o["puesto"] == "Senior Product Engineer (remoto)"
    assert o["descripcion"] == "Buscamos una Product Engineer con React & Python."
    assert o["ubicacion"] == "Madrid, Comunidad de Madrid"
    assert o["link"] == "https://www.adzuna.es/land/ad/4975123"
    assert o["fecha_publicacion"] == "2026-12-29"
    assert o["salario"] == "55000-70000 EUR"
    assert o["modalidad"] == "Remoto"


def test_an_offer_that_says_nothing_about_remote_has_no_modality():
    raw = dict(RAW, title="Product Engineer", description="Oficina en Madrid.")
    assert real_jobs.normalizar_oferta_adzuna(raw)["modalidad"] == ""


def test_a_hybrid_offer_is_marked_as_hybrid():
    raw = dict(RAW, title="Product Engineer", description="Modelo híbrido, 2 días en oficina.")
    assert real_jobs.normalizar_oferta_adzuna(raw)["modalidad"] == "Híbrido"


# --- calling the API -------------------------------------------------------------------------------

def test_without_keys_adzuna_is_skipped_and_nothing_is_requested(monkeypatch, peticiones):
    monkeypatch.delenv("ADZUNA_APP_ID", raising=False)
    monkeypatch.delenv("ADZUNA_APP_KEY", raising=False)
    assert real_jobs.buscar_adzuna("product engineer") == []
    assert peticiones == []


def test_it_searches_spain_for_the_role_and_only_recent_offers(claves, peticiones):
    ofertas = real_jobs.buscar_adzuna("product engineer", max_results=15)
    url, params = peticiones[0]
    assert url == "https://api.adzuna.com/v1/api/jobs/es/search/1"
    assert params["what"] == "product engineer"
    assert params["results_per_page"] == 15
    assert params["max_days_old"] == real_jobs.ADZUNA_MAX_DIAS
    assert [o["empresa"] for o in ofertas] == ["Acme Labs"]


def test_an_api_error_returns_nothing_and_keeps_the_key_out_of_the_logs(claves, monkeypatch, caplog):
    monkeypatch.setattr(requests, "get", lambda *a, **k: Respuesta({}, codigo=401))
    with caplog.at_level(logging.DEBUG):
        assert real_jobs.buscar_adzuna("python") == []
    assert "HTTPError" in caplog.text
    assert CLAVE not in caplog.text


# --- what to search for each user ------------------------------------------------------------------

def test_a_role_list_becomes_one_search_per_role():
    rol = "AI Engineer · AI Software Engineer · Full-Stack Developer · Senior Frontend Engineer"
    assert real_jobs.terminos_de_busqueda(rol, []) == [
        "AI Engineer", "AI Software Engineer", "Full-Stack Developer"]


def test_roles_separated_by_commas_slashes_or_bars_are_split_too():
    assert real_jobs.terminos_de_busqueda("Frontend, Product Engineer / UX | QA", [], maximo=4) == [
        "Frontend", "Product Engineer", "UX", "QA"]


def test_repeated_roles_are_searched_once():
    assert real_jobs.terminos_de_busqueda("Developer · developer", []) == ["Developer"]


def test_without_a_role_the_first_skill_is_searched():
    assert real_jobs.terminos_de_busqueda("", ["Python", "Angular"]) == ["Python"]


def test_without_role_or_skills_there_is_a_generic_search():
    assert real_jobs.terminos_de_busqueda("", []) == ["software developer"]


# --- the pipeline, per user ------------------------------------------------------------------------

def _palabras_buscadas(peticiones):
    return [p["what"] for url, p in peticiones if "adzuna" in url]


def test_two_users_with_different_roles_get_different_searches(claves, peticiones, monkeypatch):
    monkeypatch.setattr(real_jobs, "buscar_google_jobs", lambda **kw: [])
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    real_jobs.buscar_ofertas_reales(perfil={"rol": "Frontend Tech Lead", "stack": ["angular"]})
    primera = _palabras_buscadas(peticiones)
    peticiones.clear()
    real_jobs.buscar_ofertas_reales(perfil={"rol": "Developer", "stack": ["Python"]})
    segunda = _palabras_buscadas(peticiones)

    assert primera == ["Frontend Tech Lead"]
    assert segunda == ["Python Developer"]


def test_the_pipeline_no_longer_calls_remotive_or_tecnoempleo(claves, peticiones, monkeypatch):
    monkeypatch.setattr(real_jobs, "buscar_google_jobs", lambda **kw: [])
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    resultado = real_jobs.buscar_ofertas_reales(perfil={"rol": "Product Engineer", "stack": []})

    assert all("adzuna" in url for url, _ in peticiones)
    assert resultado["fuente"] == "adzuna"


# --- when Adzuna throttles ------------------------------------------------------------------------
# 1 Jan 2027: from Render, the first search worked and the next four, in the same second,
# got HTTP 503. Adzuna cuts bursts, so space the calls and retry a throttled one.

@pytest.fixture
def esperas(monkeypatch):
    hechas = []
    monkeypatch.setattr(real_jobs, "_esperar", hechas.append)
    monkeypatch.setattr(real_jobs, "_ultima_llamada_adzuna", [0.0])
    return hechas


def _respuestas(monkeypatch, codigos):
    pendientes = list(codigos)
    llamadas = []

    def get(url, params=None, **kw):
        llamadas.append(params["what"])
        codigo = pendientes.pop(0)
        return Respuesta({"results": [RAW]} if codigo == 200 else {}, codigo=codigo)

    monkeypatch.setattr(requests, "get", get)
    return llamadas


@pytest.mark.parametrize("codigo", [503, 429])
def test_a_throttled_search_is_retried_and_its_offers_arrive(claves, esperas, monkeypatch, codigo):
    llamadas = _respuestas(monkeypatch, [codigo, 200])
    ofertas = real_jobs.buscar_adzuna("developer")
    assert len(llamadas) == 2
    assert [o["empresa"] for o in ofertas] == ["Acme Labs"]


def test_each_retry_waits_longer_than_the_previous_one(claves, esperas, monkeypatch):
    _respuestas(monkeypatch, [503, 503, 200])
    real_jobs.buscar_adzuna("developer")
    reintentos = [s for s in esperas if s >= real_jobs.ADZUNA_ESPERA_REINTENTO]
    assert len(reintentos) == 2 and reintentos[1] > reintentos[0]


def test_it_gives_up_after_the_last_retry(claves, esperas, monkeypatch, caplog):
    llamadas = _respuestas(monkeypatch, [503] * 10)
    with caplog.at_level(logging.DEBUG):
        assert real_jobs.buscar_adzuna("developer") == []
    assert len(llamadas) == 1 + real_jobs.ADZUNA_REINTENTOS
    assert CLAVE not in caplog.text


def test_a_rejected_key_is_not_retried(claves, esperas, monkeypatch):
    llamadas = _respuestas(monkeypatch, [401, 200])
    assert real_jobs.buscar_adzuna("developer") == []
    assert len(llamadas) == 1


def test_back_to_back_searches_are_spaced_out(claves, esperas, monkeypatch):
    reloj = [1000.0]
    monkeypatch.setattr(real_jobs, "_ahora", lambda: reloj[0])
    _respuestas(monkeypatch, [200, 200])
    real_jobs.buscar_adzuna("developer")
    real_jobs.buscar_adzuna("frontend")  # same instant: must wait the gap
    assert esperas == [pytest.approx(real_jobs.ADZUNA_INTERVALO)]


# --- generic roles ---------------------------------------------------------------------------------
# 1 Jan 2027: the role "Developer" brought a Support Analyst and a CX Sales Manager, because
# Adzuna finds the word anywhere in the ad. With the main skill the search is about the user.

def test_a_generic_role_is_searched_with_the_main_skill():
    assert real_jobs.terminos_de_busqueda("Developer", ["Python", "Angular"]) == ["Python Developer"]


@pytest.mark.parametrize("rol", ["developer", "Desarrolladora", "Programador", "Software Engineer"])
def test_generic_roles_in_either_language_get_the_skill(rol):
    assert real_jobs.terminos_de_busqueda(rol, ["React"]) == [f"React {rol}"]


def test_a_specific_role_is_left_as_it_is():
    assert real_jobs.terminos_de_busqueda("Frontend Tech Lead", ["Angular"]) == ["Frontend Tech Lead"]


def test_a_generic_role_without_skills_is_searched_alone():
    assert real_jobs.terminos_de_busqueda("Developer", []) == ["Developer"]
