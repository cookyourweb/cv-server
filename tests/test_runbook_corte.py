"""F1-9 (R26, R28): the cut runbook has its 8 steps in order, each with a check and what to do if it
fails, no step imports or edits an n8n workflow, and its commands are ones the scripts accept."""
import re
import shlex
from pathlib import Path

import pytest

from test_exportar_a_notion import exportar
from test_migrar_notion import migrar

DOC = Path(__file__).resolve().parent.parent / "docs" / "RUNBOOK-corte-notion.md"
PASOS = [("Pausar", "n8n"), ("pre-corte", "Notion"), ("Copia final",), ("Recuento",),
         ("Postgres", "token"), ("solo lectura",), ("humo",), ("Reanudar", "n8n")]
# Verbs that would change a workflow (pausing and resuming only toggle it).
TOCA_N8N = re.compile(r"(import|edit|modific|repunt|actualiz|sube|publica)\w*[^.\n]{0,60}(workflow|nodo)|"
                      r"(workflow|nodo)[^.\n]{0,60}(import|edit|modific|repunt|actualiz|publica)\w*", re.IGNORECASE)


def _seccion(titulo: str) -> str:
    """The text under a `## ` heading that starts with `titulo`."""
    bloques = re.split(r"^## ", DOC.read_text(encoding="utf-8"), flags=re.MULTILINE)
    return next(b for b in bloques if b.startswith(titulo))


def _pasos():
    return re.findall(r"^## Paso (\d+) — (.+?)\n(.*?)(?=^## |\Z)", DOC.read_text(encoding="utf-8"),
                      re.MULTILINE | re.DOTALL)


def test_the_eight_steps_are_there_in_order():
    pasos = _pasos()
    assert [n for n, _, _ in pasos] == list("12345678")
    for (numero, titulo, _), palabras in zip(pasos, PASOS):
        assert all(p in titulo for p in palabras), f"step {numero}: {titulo}"


@pytest.mark.parametrize("numero", range(1, 9))
def test_each_step_has_its_check_and_what_to_do_if_it_fails(numero):
    cuerpo = _pasos()[numero - 1][2]
    for etiqueta in ("Comprobación", "Si falla"):
        assert re.search(rf"\*\*{etiqueta}:\*\* \S", cuerpo), f"step {numero} lacks {etiqueta}"


def test_no_step_imports_or_edits_a_workflow():
    for texto in [c for _, _, c in _pasos()] + [_seccion("Vuelta atrás")]:
        assert not TOCA_N8N.search(texto), TOCA_N8N.search(texto).group()


def test_the_guard_would_catch_a_step_that_touches_n8n():
    for frase in ("Importar el workflow nuevo en n8n", "Edita el nodo HTTP", "El workflow se actualiza a mano"):
        assert TOCA_N8N.search(frase), frase


def test_the_preconditions_are_listed():
    antes = _seccion("Antes del corte")
    for dato in ("F1-7", "#25", "3 días", "#106", "#107", "#108", "panel-empleo #9", "cv_master_url",
                 "teléfono", "LinkedIn", "email_cv", "texto de perfil", "Evitar"):
        assert dato in antes, dato


def test_the_way_back_is_variable_token_and_exporter_without_n8n():
    vuelta = _seccion("Vuelta atrás")
    for dato in ("FUENTE_DATOS=notion", "NOTION_TOKEN", "exportar_a_notion.py", "n8n no se toca",
                 "--simulacro", "--aplicar", "7 días"):
        assert dato in vuelta, dato


def test_step_8_says_the_cron_stays_idle():
    assert "el cron de 15 min queda ocioso hasta F1-11b" in _pasos()[7][2]


def test_every_variable_and_credential_has_a_row():
    lista = _seccion("Credenciales y variables")
    for nombre in ("DATABASE_URL", "DATABASE_URL_PRODUCCION", "NOTION_TOKEN", "NOTION_TOKEN_LECTURA",
                   "NOTION_DB_OFERTAS", "NOTION_DB_USUARIOS", "FUENTE_DATOS", "CLAVE_MAQUINA"):
        assert f"| `{nombre}` |" in lista, nombre


def test_the_commands_of_the_runbook_are_accepted_by_the_scripts():
    bloques = "\n".join(re.findall(r"```bash\n(.*?)```", DOC.read_text(encoding="utf-8"), re.DOTALL))
    ordenes = re.findall(r"^python scripts/(\w+)\.py (.+)$", bloques.replace("\\\n", " "), re.MULTILINE)
    assert {n for n, _ in ordenes} == {"migrar_notion", "exportar_a_notion"}
    for nombre, argumentos in ordenes:
        argumentos = argumentos.replace("<HORA_DEL_PASO_5>", "2027-01-03T18:00:00+01:00")
        {"migrar_notion": migrar, "exportar_a_notion": exportar}[nombre]._argumentos(shlex.split(argumentos))


def test_the_way_back_says_which_hand_edits_change_or_stay_behind():
    vuelta = _seccion("Vuelta atrás")
    for dato in ("fuente_no_exportada", "coma", "Fecha Envio Empresa"):
        assert dato in vuelta, dato
