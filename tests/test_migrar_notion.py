"""scripts/migrar_notion.py: copy the Notion offers into the Postgres catalogue and personal layer.

The translation is pure and tested on hand-made Notion pages (tests/fixtures/notion). No test
talks to Notion, Neon or a model.
"""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("migrar_notion", RAIZ / "scripts" / "migrar_notion.py")
migrar = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = migrar  # dataclasses needs the module registered
_spec.loader.exec_module(migrar)

VERO_NOTION, ANA_NOTION, NADIE_NOTION = "a" * 32, "b" * 32, "f" * 32
VERO, ANA = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
MAPA = {VERO_NOTION: VERO, ANA_NOTION: ANA}
CON_CUENTA = ("ficha_normal", "sin_relacion", "dos_usuarias", "url_repetida", "enviado_empresa")


def paginas(*nombres):
    return [p for n in nombres
            for p in json.loads((RAIZ / "tests" / "fixtures" / "notion" / f"{n}.json").read_text())]


def plan(*nombres, mapa=MAPA):
    return migrar.planificar([migrar.traducir_ficha(p, mapa, VERO) for p in paginas(*nombres)])


# --- R13: one Notion page becomes rows ----------------------------------------------------------

def test_a_normal_page_is_split_into_shared_offer_and_personal_fields():
    ficha = migrar.traducir_ficha(paginas("ficha_normal")[0], MAPA, VERO)
    assert ficha.page_id == "00000001000040008000000000000001"
    assert ficha.clave == "https://acme.test/jobs/1"
    assert ficha.oferta == {
        "url": "https://acme.test/jobs/1", "empresa": "Acme", "puesto": "Backend Dev",
        "descripcion": "Build APIs in Python.", "idioma": "en", "modalidad": "Remoto",
        "salario_publicado": "50-60k", "ubicacion": "Madrid", "tipo_contrato": "Indefinido",
        "fecha_publicacion": "2026-10-30", "contacto_nombre": "Sam Recruiter",
        "contacto_email": "jobs@acme.test"}
    assert ficha.usuarias == [VERO]
    assert ficha.personal == {
        "estado": "Pendiente", "notas": "Call on Monday", "encaje": 82, "avisos": ["salario_bajo"],
        "verificada": True, "fase": "Screening", "fecha_entrevista": "2026-11-20"}
    assert ficha.candidatura is None and ficha.documentos == []


@pytest.mark.parametrize("fichero, usuarias, sin_relacion", [
    ("ficha_normal", [VERO], False),
    ("sin_relacion", [VERO], True),
    ("dos_usuarias", [VERO, ANA], False),
])
def test_who_owns_the_page(fichero, usuarias, sin_relacion):
    ficha = migrar.traducir_ficha(paginas(fichero)[0], MAPA, VERO)
    assert (ficha.usuarias, ficha.sin_relacion) == (usuarias, sin_relacion)


def test_two_users_get_one_row_each_with_the_state_and_notes_of_the_page():
    p = plan("dos_usuarias")
    assert {u: (f["personal"]["estado"], f["personal"]["notas"]) for (_, u), f in p.filas.items()} == {
        VERO: ("Aprobado", "shared note"), ANA: ("Aprobado", "shared note")}
    assert p.puente == [("00000003000040008000000000000003", "https://acme.test/jobs/3", None)]


def test_pages_with_the_same_url_become_one_offer_and_one_row_per_user():
    p = plan("url_repetida")
    clave = "https://acme.test/jobs/77"
    assert list(p.ofertas) == [clave] and set(p.filas) == {(clave, VERO), (clave, ANA)}
    assert [(c, u) for _, c, u in p.puente] == [(clave, VERO), (clave, VERO), (clave, ANA)]
    assert p.fusiones == {clave: ["00000004000040008000000000000004", "00000005000040008000000000000005",
                                  "00000006000040008000000000000006"]}


def test_in_a_merge_the_last_edited_page_wins_the_catalogue_and_others_keep_corrections():
    p = plan("url_repetida")
    clave = "https://acme.test/jobs/77"
    assert p.ofertas[clave]["puesto"] == "Senior Backend Dev"
    assert p.ofertas[clave]["descripcion"] == "Old description"  # only one page had it
    assert p.filas[clave, ANA]["correcciones"] == {"puesto": "Backend Dev"}


def test_merging_two_pages_of_one_user_never_loses_the_application():
    fila = plan("url_repetida").filas["https://acme.test/jobs/77", VERO]
    assert fila["personal"]["estado"] == "Enviado"  # not the newer Pendiente duplicate
    assert fila["personal"]["notas"] == "applied from the old one\nseen again"
    assert fila["candidatura"] == {"via_envio": "LinkedIn", "fecha_envio": "2026-11-03"}
    assert fila["correcciones"] == {}  # her newest page is the one in the catalogue


def test_a_sent_to_company_page_has_application_documents_events_and_no_send_attempt():
    ficha = migrar.traducir_ficha(paginas("enviado_empresa")[0], MAPA, VERO)
    assert ficha.personal["estado"] == "Enviado a empresa" and "intento_envio" not in ficha.personal
    assert ficha.candidatura == {"via_envio": "Email", "fecha_envio": "2026-11-04",
                                 "email_enviado": "vero@example.com"}
    assert ficha.documentos == [
        {"tipo": "cv", "link_drive": "https://drive.test/cv", "nombre": "cv-acme.docx"},
        {"tipo": "carta", "texto": "Dear Acme", "aviso_autonoma": True}]
    assert ficha.eventos == [("envio", "2026-11-04"), ("enviado_empresa", "2026-11-06")]


@pytest.mark.parametrize("estado, propiedades, hay", [
    ("Pendiente", {}, False), ("Aprobado", {}, False),
    ("Enviado", {}, True), ("Enviado a empresa", {}, True), ("Entrevista", {}, True),
    ("Rechazado", {}, True), ("Contactada directamente", {}, True),
    ("Pendiente", {"Via envio": {"type": "select", "select": {"name": "Email"}}}, True),
    ("Pendiente", {"Email Enviado": {"type": "email", "email": "a@b.test"}}, True),
    ("Pendiente", {"Fecha envio": {"type": "date", "date": {"start": "2026-11-01"}}}, True),
    # documents hang from an application, so a CV alone creates it too
    ("En proceso", {"Link CV Drive": {"type": "url", "url": "https://drive.test/x"}}, True),
])
def test_when_a_page_counts_as_an_application(estado, propiedades, hay):
    pagina = paginas("sin_relacion")[0]
    pagina["properties"].update(propiedades, Estado={"type": "select", "select": {"name": estado}})
    assert (migrar.traducir_ficha(pagina, MAPA, VERO).candidatura is not None) is hay


@pytest.mark.parametrize("nombre, valor", [("Modalidad", "Teletrabajo"), ("Idioma", "fr")])
def test_values_the_schema_rejects_are_left_out(nombre, valor):
    pagina = paginas("sin_relacion")[0]
    pagina["properties"][nombre] = {"type": "select", "select": {"name": valor}}
    assert nombre.lower() not in migrar.traducir_ficha(pagina, MAPA, VERO).oferta


# --- D8, R14: stop before writing anything ------------------------------------------------------

def test_an_unknown_state_stops_and_lists_it_with_its_page():
    with pytest.raises(migrar.ParadaDeCopia) as parada:
        plan("ficha_normal", "estado_desconocido")
    assert "Oferta recibida" in str(parada.value) and "00000008000040008000000000000008" in str(parada.value)


def test_a_user_without_account_stops_and_is_named():
    usuarias = migrar.mapa_de_usuarias(paginas("usuarios"), lambda emails: {
        "vero@example.com": VERO, "ana@example.com": ANA}.get(sorted(emails)[0]))
    with pytest.raises(migrar.ParadaDeCopia) as parada:
        plan("ficha_normal", "usuaria_sin_cuenta", mapa=usuarias)
    assert "Nadia Sin Cuenta" in str(parada.value)


def test_a_user_without_account_who_owns_no_page_does_not_stop_the_copy():
    usuarias = migrar.mapa_de_usuarias(paginas("usuarios"), lambda emails: None if
                                       "nadia@example.com" in emails else VERO)
    assert plan("ficha_normal", mapa=usuarias).filas


def test_a_relation_to_a_page_that_is_not_in_users_stops():
    with pytest.raises(migrar.ParadaDeCopia, match=NADIE_NOTION):
        plan("usuaria_sin_cuenta")


# --- R12: the dry run never touches production --------------------------------------------------

PRODUCCION = "postgresql://u:clave@ep-real.eu.neon.test/neondb?sslmode=require"


@pytest.mark.parametrize("destino", [
    PRODUCCION,
    "postgres://otra:pw@EP-REAL.eu.neon.test:5432/neondb",
    "postgresql+psycopg://u:clave@ep-real-pooler.eu.neon.test/neondb",  # pooled endpoint, same database
])
def test_the_dry_run_refuses_the_production_database(destino):
    with pytest.raises(migrar.ParadaDeCopia) as parada:
        migrar.comprobar_destino(destino, PRODUCCION, simulacro=True)
    assert "clave" not in str(parada.value) and "neon.test" not in str(parada.value)


def test_the_dry_run_refuses_to_run_when_it_cannot_know_which_one_is_production():
    with pytest.raises(migrar.ParadaDeCopia, match="DATABASE_URL_PRODUCCION"):
        migrar.comprobar_destino(PRODUCCION, "", simulacro=True)


@pytest.mark.parametrize("destino, simulacro", [
    ("postgresql://u:pw@ep-branch.eu.neon.test/neondb", True),
    (PRODUCCION, False),  # the real copy does go to production
])
def test_allowed_targets(destino, simulacro):
    migrar.comprobar_destino(destino, PRODUCCION, simulacro=simulacro)


# --- R15: the recount, broken down by user and state (D18 merges are expected) --------------------

def test_the_recount_passes_when_every_user_and_state_match():
    cuenta = {(VERO, "Pendiente"): 2, (ANA, "Enviado"): 1}
    assert migrar.recuento(cuenta, dict(cuenta)) == []


def test_one_missing_row_is_reported_with_its_state_and_user():
    fallos = migrar.recuento({(VERO, "Pendiente"): 2}, {(VERO, "Pendiente"): 1})
    assert fallos == [f"user {VERO}, state 'Pendiente': expected 2, found 1"]


def test_rows_given_to_the_wrong_user_fail_even_with_equal_totals():
    fallos = migrar.recuento({(VERO, "Pendiente"): 2, (ANA, "Pendiente"): 1},
                             {(VERO, "Pendiente"): 1, (ANA, "Pendiente"): 2})
    assert len(fallos) == 2 and any(VERO in f for f in fallos) and any(ANA in f for f in fallos)


# --- D21: what she deleted stays deleted --------------------------------------------------------

JOBS_1 = "https://acme.test/jobs/1"
PAGINA_1 = "00000001000040008000000000000001"


@pytest.mark.parametrize("huellas, lapidas, existentes, borrada", [
    (set(), set(), set(), False),
    ({(JOBS_1, VERO)}, set(), set(), True),                  # footprint of the offer
    (set(), {PAGINA_1}, set(), True),                        # tombstone of one of its pages
    ({(JOBS_1, ANA)}, set(), set(), False),                  # somebody else's footprint
    (set(), {PAGINA_1}, {(JOBS_1, VERO)}, False),            # restored: the row is there again
])
def test_a_row_is_skipped_only_when_she_deleted_it(huellas, lapidas, existentes, borrada):
    assert migrar.filas_borradas(plan("ficha_normal"), huellas, lapidas, existentes) == (
        {(JOBS_1, VERO)} if borrada else set())


# --- R34: a failure never shows the connection string or the token --------------------------------

def _falla(*args, **kwargs):
    raise RuntimeError("could not reach postgresql://u:s3cret@db.test/x with token ntn_hidden")


@pytest.mark.parametrize("donde", ["notion", "base_de_datos"])
def test_a_failure_logs_neither_the_token_nor_the_connection_string(donde, monkeypatch, capsys, caplog):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:s3cret@db.test/x")
    monkeypatch.setenv("NOTION_TOKEN_LECTURA", "ntn_hidden")
    monkeypatch.setenv("NOTION_DB_OFERTAS", "db")
    if donde == "notion":
        monkeypatch.setattr(migrar, "leer_notion", _falla)
    else:
        monkeypatch.setattr(migrar, "leer_notion", lambda *a: ([], []))
        monkeypatch.setattr(migrar.base_de_datos, "crear_motor", _falla)
    assert migrar.main(["--aplicar", "--veronica-email", "vero@example.com"]) == 1
    salida = "".join(capsys.readouterr()) + caplog.text
    assert "RuntimeError" in salida
    assert not any(s in salida for s in ("s3cret", "ntn_hidden", "db.test"))


@pytest.mark.parametrize("falta", ["DATABASE_URL", "NOTION_TOKEN_LECTURA", "NOTION_DB_OFERTAS"])
def test_a_missing_variable_is_named_and_nothing_is_read(falta, monkeypatch, capsys):
    for nombre in ("DATABASE_URL", "NOTION_TOKEN_LECTURA", "NOTION_DB_OFERTAS"):
        monkeypatch.setenv(nombre, "x")
    monkeypatch.delenv(falta)
    monkeypatch.setattr(migrar, "leer_notion", _falla)
    assert migrar.main(["--aplicar", "--veronica-email", "vero@example.com"]) == 1
    assert falta in capsys.readouterr().err


def test_only_the_profiles_can_be_copied_again():
    args = migrar._argumentos(["--aplicar", "--solo-perfiles", "--veronica-email", "me@example.com"])
    assert args.solo_perfiles is True
