"""Lo que se guarda de un CV generado: link, idioma, avisos y la trazabilidad
(prompt_version, modelo_usado) (R22, R29b).

El nucleo devuelve mucho mas (email, nombre de archivo, URL del master, consumo...). Nada de
eso va a `trabajos_cv.resultado`: solo lo que la usuaria necesita, con los avisos de los
guardrails escritos en espanol y SIN el contenido de los hallazgos (solo cuantos hay).
"""


def resumir(core: dict) -> dict:
    # `prompt_version` and `modelo_usado` ride in the jsonb: which prompts and model produced this CV, no migration.
    return {"link": core.get("link"), "idioma": core.get("idioma"), "avisos": _avisos(core),
            "prompt_version": core.get("prompt_version", ""), "modelo_usado": core.get("modelo_usado", "")}


def _avisos(core: dict) -> list[str]:
    avisos = []
    if cifras := len(core.get("cifras_no_respaldadas") or []):
        avisos.append(f"Hay {cifras} cifra(s) en el CV que no aparecen en tu CV maestro. "
                      "Revísalas antes de enviarlo.")
    if tecnologias := len(core.get("tecnologias_no_respaldadas") or []):
        avisos.append(f"Hay {tecnologias} tecnología(s) que la oferta pide y no figuran en tu CV maestro. "
                      "Quítalas antes de enviarlo.")
    if core.get("titular_fuera_de_contrato"):
        avisos.append("El titular se aparta del que tienes definido. Revísalo antes de enviarlo.")
    if (core.get("descripcion_oferta") or {}).get("suficiente") is False:
        avisos.append("La descripción de la oferta es corta y el CV puede salir genérico.")
    if core.get("no_evaluables"):
        avisos.append("Algunas comprobaciones no se pudieron hacer porque tu CV maestro está en otro idioma.")
    if core.get("link_anotado_en_notion") is False:
        avisos.append("El CV está en Drive pero no se pudo anotar en tu ficha.")
    return avisos
