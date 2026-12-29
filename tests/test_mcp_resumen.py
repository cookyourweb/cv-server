"""Lo que se guarda de un CV generado: link, idioma y avisos en español, nada mas (R22, R29b)."""
from mcp_remoto.resumen import resumir

CORE = {
    "ok": True, "link": "https://drive.google.com/x", "idioma": "en", "email": "vero@example.com",
    "archivo": "CV_NIQ.docx", "cv_master_url": "https://drive/master", "consumo": {"tokens_entrada": 9},
    "modelo_usado": "m", "cv_master_usado": True, "master_traducido": False, "link_anotado_en_notion": True,
    "cifras_no_respaldadas": [], "tecnologias_no_respaldadas": [], "titular_fuera_de_contrato": [],
    "no_evaluables": [], "descripcion_oferta": {"suficiente": True, "chars": 900, "aviso": ""},
}


def test_solo_se_guardan_link_idioma_avisos_version_del_prompt_y_modelo():
    assert resumir({**CORE, "prompt_version": "v1+abc"}) == {
        "link": "https://drive.google.com/x", "idioma": "en", "avisos": [],
        "prompt_version": "v1+abc", "modelo_usado": "m"}


def test_no_se_cuela_nada_personal_ni_interno():
    guardado = str(resumir({**CORE, "cifras_no_respaldadas": ["37%"]}))
    for secreto in ("vero@example.com", "CV_NIQ", "master", "tokens", "37%"):
        assert secreto not in guardado


def test_cada_guardrail_con_hallazgos_da_un_aviso_en_espanol_con_el_numero():
    avisos = resumir({**CORE, "cifras_no_respaldadas": ["a", "b"], "tecnologias_no_respaldadas": ["Go"],
                      "titular_fuera_de_contrato": ["t"]})["avisos"]
    assert avisos == [
        "Hay 2 cifra(s) en el CV que no aparecen en tu CV maestro. Revísalas antes de enviarlo.",
        "Hay 1 tecnología(s) que la oferta pide y no figuran en tu CV maestro. Quítalas antes de enviarlo.",
        "El titular se aparta del que tienes definido. Revísalo antes de enviarlo.",
    ]


def test_descripcion_corta_no_evaluables_y_ficha_sin_anotar_tambien_avisan():
    avisos = resumir({**CORE, "descripcion_oferta": {"suficiente": False}, "no_evaluables": ["x"],
                      "link_anotado_en_notion": False})["avisos"]
    assert avisos == [
        "La descripción de la oferta es corta y el CV puede salir genérico.",
        "Algunas comprobaciones no se pudieron hacer porque tu CV maestro está en otro idioma.",
        "El CV está en Drive pero no se pudo anotar en tu ficha.",
    ]


def test_un_resultado_sin_los_campos_opcionales_no_rompe():
    assert resumir({"link": "l", "idioma": "es"}) == {
        "link": "l", "idioma": "es", "avisos": [], "prompt_version": "", "modelo_usado": ""}
