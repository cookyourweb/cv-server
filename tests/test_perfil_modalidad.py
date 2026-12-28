"""Notion's «Modalidad» options carry the city («Híbrido Madrid»): the profile copy and the Notion
adapter must split them into `modalidad` + `ciudades_hibrido`. No database here."""
import pytest

import encaje_semantico
import notion
import real_jobs
from test_migrar_notion import migrar
from test_perfil_paridad import _pagina

DE_VERO = ["Remoto", "Híbrido Madrid", "Híbrido BCN"]


def _leida(modalidad):
    return notion._perfil_de_pagina(_pagina("ana@ejemplo.es", modalidad=modalidad))


@pytest.mark.parametrize("opciones, modalidad, ciudades", [
    (DE_VERO, ["Remoto", "Hibrido"], ["Madrid", "Barcelona"]),
    (["Remoto", "Hibrido", "Presencial"], ["Remoto", "Hibrido", "Presencial"], []),
    ([" híbrido  bcn ", "Híbrido Barcelona", "Híbrido"], ["Hibrido"], ["Barcelona"]),
    (["Presencial Madrid"], ["Presencial"], []),
    (["Freelance", "Remoto España", "Híbridos"], [], []),
])
def test_the_options_are_split_into_modality_and_hybrid_city(opciones, modalidad, ciudades):
    perfil = _leida(opciones)
    assert (perfil["modalidad"], perfil["ciudades_hibrido"]) == (modalidad, ciudades)


def test_the_copy_writes_the_lowercase_modality_and_the_cities():
    _, busqueda = migrar._de_la_pagina(_pagina("ana@ejemplo.es", modalidad=DE_VERO))
    assert (busqueda["modalidad"], busqueda["ciudades_hibrido"]) == (["remoto", "hibrido"], ["Madrid", "Barcelona"])


@pytest.mark.parametrize("ubicacion", ["Madrid", "Barcelona, Spain"])
def test_the_search_accepts_a_hybrid_offer_in_her_cities(ubicacion):
    _, busqueda = migrar._de_la_pagina(_pagina("ana@ejemplo.es", modalidad=DE_VERO))
    oferta = {"modalidad": "Híbrido", "ubicacion": ubicacion}
    filtradas = real_jobs.filtrar_por_modalidad(
        [oferta], modalidad_usuario=busqueda["modalidad"], ciudad_usuario="Valdemorillo",
        ciudades_hibrido=busqueda["ciudades_hibrido"])
    assert [o["ubicacion"] for o in filtradas] == [ubicacion]


@pytest.mark.parametrize("modalidad, ubicacion, avisos", [
    ("Hibrido", "Barcelona", []),
    ("Hibrido", "Sevilla", ["ubicacion"]),
    ("Presencial", "Barcelona", ["ubicacion"]),  # the city is accepted for hybrid only
])
def test_scoring_does_not_flag_a_hybrid_offer_in_her_cities(modalidad, ubicacion, avisos):
    preferencias = {"ciudad": "Valdemorillo", "ciudades_hibrido": ["Madrid", "Barcelona"]}
    oferta = {"modalidad": modalidad, "ubicacion": ubicacion}
    assert encaje_semantico.reglas_duras(oferta, preferencias) == avisos


class _Conexion:
    """Enough of a database for `copiar_perfiles`: one account with its `perfil` row."""

    def __init__(self, perfil):
        self.perfil, self.ficha = perfil, None

    def execute(self, _sentencia, datos):
        self.perfil.update({k: v for k, v in datos.items() if k != "u"})


@pytest.fixture()
def copia(monkeypatch):
    class Repositorio:
        def __init__(self, conexion, _usuario_id):
            self.c = conexion

        def obtener_ficha(self):
            return self.c.ficha

        def guardar_ficha(self, ficha):
            self.c.ficha = ficha

        def obtener_perfil(self):
            return dict(self.c.perfil)

    monkeypatch.setattr(migrar, "RepositorioDeUsuaria", Repositorio)
    monkeypatch.setattr(migrar.usuarias, "id_por_emails", lambda *_: "u1")
    # as production was left by the first copy
    conexion = _Conexion({"rol": "Frontend Lead", "stack": ["React", "TypeScript"], "modalidad": ["remoto"],
                          "ciudades_hibrido": [], "ubicacion": "Madrid", "salario_min": 55000,
                          "evitar": "consultoras, PHP", "salario_moneda": "EUR"})
    return lambda modalidad: (migrar.copiar_perfiles(conexion, [_pagina("ana@ejemplo.es", modalidad=modalidad)]),
                              conexion.perfil)


def test_a_new_run_repairs_the_profile_and_a_second_one_changes_nothing(copia):
    primero, perfil = copia(DE_VERO)
    assert (perfil["modalidad"], perfil["ciudades_hibrido"]) == (["remoto", "hibrido"], ["Madrid", "Barcelona"])
    assert {"ciudades_hibrido", "modalidad"} <= set(primero["cambios"]["u1"])
    segundo, _ = copia(DE_VERO)
    assert segundo["cambios"] == {} and segundo["sin_reconocer"] == {}


@pytest.mark.parametrize("opcion", ["Freelance", "Presencial Madrid"])
def test_what_the_copy_cannot_store_is_reported_by_field_name_only(copia, opcion):
    informe, _ = copia(DE_VERO + [opcion])
    assert informe["sin_reconocer"] == {"u1": ["modalidad"]}
