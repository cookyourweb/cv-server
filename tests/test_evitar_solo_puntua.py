"""D36: `evitar` only lowers the score. The search never drops an offer because of it."""
import pytest

import real_jobs
import rutas_ficha
from errores import CVError

# Prose with commas, like the real one: split by commas it used to match almost any AI offer.
EVITAR = ("Backend puro en Go, .NET o Ruby, con 5+ años de backend. Investigación en machine learning: "
          "entrenar modelos, PyTorch, TensorFlow, MLOps, visión 3D. Data engineering: Spark, Snowflake.")

OFERTA = {"empresa": "Acme", "puesto": "AI Engineer", "tags": ["react", "MLOps"], "modalidad": "Remoto",
          "ubicacion": "Spain", "salario": "",
          "descripcion": "React and LLM agents. PyTorch nice to have, Snowflake a plus."}
PERFIL = {"rol": "AI Engineer", "stack": ["react"], "modalidad": ["remoto"], "ubicacion": "Madrid",
          "evitar": EVITAR}


@pytest.fixture
def fuentes(monkeypatch):
    ofertas = []
    monkeypatch.setattr(real_jobs, "buscar_remotive", lambda **_kw: [dict(o) for o in ofertas])
    monkeypatch.setattr(real_jobs, "buscar_tecnoempleo", lambda **_kw: [])
    monkeypatch.setattr(real_jobs, "buscar_google_jobs", lambda **_kw: [])
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    return ofertas


def test_an_offer_that_mentions_an_avoided_word_stays_in_the_search(fuentes):
    # The second offer keeps the list non-empty, so the "nothing left" fallback cannot hide a drop.
    fuentes.extend([OFERTA, {**OFERTA, "empresa": "Beta", "puesto": "Frontend", "tags": ["react"],
                             "descripcion": "React."}])
    r = real_jobs.buscar_ofertas_reales(perfil=PERFIL)
    assert sorted(o["empresa"] for o in r["ofertas"]) == ["Acme", "Beta"]
    assert r["total_filtradas"] == 2


def test_the_ranking_prompt_gets_evitar_as_guidance_and_never_as_a_discard_rule(fuentes, monkeypatch):
    prompts = []

    def _post(_url, json=None, **_kw):
        prompts.append(json["messages"][0]["content"])
        raise RuntimeError("no network in tests")

    monkeypatch.setattr(real_jobs.requests, "post", _post)
    real_jobs.rankear_con_groq([OFERTA] * 3, perfil_usuario=PERFIL, top_n=2, api_key="k")
    assert f"EVITAR: {EVITAR}" in prompts[0]
    assert "Descarta cualquier oferta que encaje en EVITAR" not in prompts[0]
    assert "EVITAR solo baja el score: no descartes ninguna oferta por ello" in prompts[0]


# ─── `/cuenta/ficha`: free text, as Notion has it ───────────────────────────

class _Repo:
    def __init__(self, evitar):
        self.evitar = evitar

    def obtener_ficha(self):
        return {}

    def obtener_perfil(self):
        return {"evitar": self.evitar}


def test_evitar_with_commas_round_trips_through_the_api():
    guardado = rutas_ficha._validar({"evitar": f"  {EVITAR}\n"})["evitar"]
    assert guardado == EVITAR
    assert rutas_ficha._leer(_Repo(guardado))["evitar"] == EVITAR


@pytest.mark.parametrize("vacio", [None, "", "  "])
def test_a_blank_evitar_clears_it_and_reads_as_null(vacio):
    assert rutas_ficha._validar({"evitar": vacio})["evitar"] is None
    assert rutas_ficha._leer(_Repo(None))["evitar"] is None


def test_evitar_takes_4000_characters_and_not_one_more():
    assert rutas_ficha._validar({"evitar": "a" * 4000})["evitar"] == "a" * 4000
    for valor in ("a" * 4001, "a\x00b", ["banca"], 1):
        with pytest.raises(CVError):
            rutas_ficha._validar({"evitar": valor})
