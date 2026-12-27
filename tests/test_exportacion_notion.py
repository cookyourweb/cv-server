"""exportacion_notion: a Postgres row as Notion properties (F1-9, R27). Pure, no network."""
import json

import pytest

from exportacion_notion import propiedades

TIPOS = {
    "Empresa": "title", "Puesto": "rich_text", "Descripción": "rich_text", "Link oferta": "url",
    "Estado": "select", "Modalidad": "select", "Salario": "rich_text", "Ubicación": "rich_text",
    "Tipo Contrato": "rich_text", "Idioma": "select", "Fecha Publicacion": "date",
    "Nombre Contacto": "rich_text", "Email empresa": "email", "Teléfono Contacto": "phone_number",
    "Notas": "rich_text", "Encaje": "number", "Avisos": "multi_select", "Verificada": "checkbox",
    "Fase": "select", "Seguimiento": "date", "Fecha entrevista": "date", "Formato técnico": "rich_text",
    "Palabras clave": "rich_text", "Link Prep": "url", "Via envio": "select", "Modo contratación": "select",
    "Fecha envio": "date", "Email Enviado": "email", "Fecha Envio Empresa": "date",
    "Link CV Drive": "url", "CV usado": "rich_text", "Carta Enviada": "rich_text",
    "Aviso autónoma en carta": "checkbox", "Usuario": "relation"}



def fila(**valores):
    return {"empresa": "Acme", "puesto": "Dev", "estado": "Pendiente", **valores}


def plano(props):
    """The plain value of each property."""
    salida = {}
    for nombre, prop in props.items():
        (tipo, dato), = prop.items()
        assert tipo == TIPOS[nombre], nombre
        if tipo in ("title", "rich_text"):
            dato = "".join(t["text"]["content"] for t in dato)
        elif tipo in ("select", "date"):
            dato = dato and dato["name" if tipo == "select" else "start"]
        elif tipo == "multi_select":
            dato = [o["name"] for o in dato]
        salida[nombre] = dato
    return salida


def test_the_whole_row_reaches_notion_with_the_type_of_each_property():
    entrada = fila(
        estado="Enviado a empresa", url="https://acme.test/1", descripcion="Build APIs", modalidad="Remoto",
        idioma="en", salario_publicado="60k", contacto_email="jobs@acme.test", contacto_telefono="600",
        fecha_publicacion="2026-10-30", notas="Call Monday", encaje=82, avisos=["salario_bajo"], verificada=True,
        fase="Screening", seguimiento="2027-01-10", fecha_entrevista="2027-01-12", formato_tecnico="pair",
        palabras_clave="python", link_prep="https://prep.test", via_envio="LinkedIn", fecha_envio="2027-01-04",
        email_enviado="me@example.com", enviado_empresa="2027-01-04", cv="https://drive.test/cv",
        cv_usado="cv.docx", carta="Dear Acme", aviso_autonoma=True)

    props, ausentes = propiedades(entrada, TIPOS, nueva=False)

    assert ausentes == set() and plano(props) == {
        "Empresa": "Acme", "Puesto": "Dev", "Descripción": "Build APIs", "Link oferta": "https://acme.test/1",
        "Estado": "Enviado a empresa", "Modalidad": "Remoto", "Idioma": "en", "Salario": "60k",
        "Email empresa": "jobs@acme.test", "Teléfono Contacto": "600", "Fecha Publicacion": "2026-10-30",
        "Notas": "Call Monday", "Encaje": 82, "Avisos": ["salario_bajo"], "Verificada": True, "Fase": "Screening",
        "Seguimiento": "2027-01-10", "Fecha entrevista": "2027-01-12", "Formato técnico": "pair",
        "Palabras clave": "python", "Link Prep": "https://prep.test", "Via envio": "LinkedIn",
        "Modo contratación": None, "Fecha envio": "2027-01-04", "Email Enviado": "me@example.com",
        "Fecha Envio Empresa": "2027-01-04", "Link CV Drive": "https://drive.test/cv", "CV usado": "cv.docx",
        "Carta Enviada": "Dear Acme", "Aviso autónoma en carta": True}


def test_what_she_cleared_is_cleared_and_what_neon_never_had_is_left_alone():
    """An undo removes dates; a hidden catalogue value is "". A catalogue field Neon never got
    (an odd Modalidad the copy dropped) must not wipe the Notion one."""
    entrada = fila(salario_publicado="50k", correcciones={"salario_publicado": ""})

    enviado = plano(propiedades(entrada, TIPOS, nueva=False)[0])

    assert enviado["Fecha envio"] is None and enviado["Notas"] == "" and enviado["Salario"] == ""
    assert "Modalidad" not in enviado


def test_a_new_page_only_carries_what_has_a_value():
    assert plano(propiedades(fila(), TIPOS, nueva=True)[0]) == {
        "Empresa": "Acme", "Puesto": "Dev", "Estado": "Pendiente"}


@pytest.mark.parametrize("como", [dict, json.dumps])
def test_her_corrections_win_and_the_internal_history_never_leaves(como):
    """F1-8c keeps `_historial_estado` inside `correcciones`: it is not a Notion property."""
    correcciones = {"empresa": "Acme Corp",
                    "_historial_estado": [{"de": "Pendiente", "a": "Enviado", "cuando": "marca-interna"}]}

    props, _ = propiedades(fila(correcciones=como(correcciones), avisos=como([])), TIPOS, nueva=False)

    assert plano(props)["Empresa"] == "Acme Corp"
    enviado = json.dumps(props)
    assert "_historial_estado" not in enviado and "marca-interna" not in enviado


def test_long_text_is_split_into_pieces_notion_accepts():
    props, _ = propiedades(fila(notas="x" * 4500), TIPOS, nueva=False)
    assert [len(t["text"]["content"]) for t in props["Notas"]["rich_text"]] == [1900, 1900, 700]


def test_a_property_the_database_lacks_is_skipped_and_reported():
    tipos = {n: t for n, t in TIPOS.items() if n != "Fase"}

    props, ausentes = propiedades(fila(fase="Screening", notas="kept"), tipos, nueva=False)

    assert plano(props)["Notas"] == "kept" and "Fase" not in props and ausentes == {"Fase"}


# --- Her hand edits (task 8c.8) ------------------------------------------------------------------

@pytest.mark.parametrize("como", [dict, json.dumps])
def test_the_send_date_she_typed_wins_in_both_notion_dates(como):
    """The panel that reads Notion shows "Fecha Envio Empresa" over "Fecha envio", so her date
    has to go in both when the offer reached the company (D34)."""
    entrada = fila(fecha_envio="2027-01-04", enviado_empresa="2027-01-05",
                   correcciones=como({"_fecha_envio": "2027-01-02"}))

    enviado = plano(propiedades(entrada, TIPOS, nueva=False)[0])

    assert (enviado["Fecha envio"], enviado["Fecha Envio Empresa"]) == ("2027-01-02", "2027-01-02")


def test_a_typed_send_date_does_not_say_it_reached_the_company():
    """Without a send event, "Fecha Envio Empresa" stays empty."""
    entrada = fila(correcciones={"_fecha_envio": "2027-01-02"})

    enviado = plano(propiedades(entrada, TIPOS, nueva=False)[0])

    assert enviado["Fecha envio"] == "2027-01-02" and enviado["Fecha Envio Empresa"] is None


def test_back_to_the_automatic_send_date_exports_the_automatic_ones():
    entrada = fila(fecha_envio="2027-01-04", enviado_empresa="2027-01-05", correcciones={"_fecha_envio": None})

    enviado = plano(propiedades(entrada, TIPOS, nueva=False)[0])

    assert (enviado["Fecha envio"], enviado["Fecha Envio Empresa"]) == ("2027-01-04", "2027-01-05")


def test_a_position_she_cleared_is_cleared_in_notion():
    enviado = plano(propiedades(fila(correcciones={"puesto": ""}), TIPOS, nueva=False)[0])

    assert enviado["Puesto"] == ""


def test_a_comma_she_typed_in_a_warning_or_a_choice_does_not_sink_the_row():
    """Notion rejects a whole page write when a select or multi_select name has a comma."""
    entrada = fila(avisos=["remote, but hybrid", "remote; but hybrid"], fase="Tech, round 2",
                   notas="kept, as typed")

    enviado = plano(propiedades(entrada, TIPOS, nueva=False)[0])

    assert enviado["Avisos"] == ["remote; but hybrid"] and enviado["Fase"] == "Tech; round 2"
    assert enviado["Notas"] == "kept, as typed"
