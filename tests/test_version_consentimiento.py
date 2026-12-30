"""Consent version v3: a consent given under an older text no longer authorises anything.

v2 said the CV was sent "once" to extract the profile. With her own AI key (D38) the extraction
is repeatable and goes through her own Anthropic or Groq account, so the text changed in
substance and users must accept again. `/yo` tells the panel which consents are current, so a
user who already has a profile is sent back to the consent step (the panel cannot infer it from
`tiene_perfil`). Real PostgreSQL, real tokens.
"""
import base64
import io
import os
from types import SimpleNamespace

import pytest
from fabrica_de_cvs import CV_ES, pdf_con_texto
from sqlalchemy import text
from test_rutas_alta import _llamar, _usuario_id, bd, cliente, migrado, par, personas  # noqa: F401

import base_de_datos
import cifrado
import fuente_master
from repositorio import VERSION_DE_CONSENTIMIENTO, RepositorioDeUsuaria

pytestmark = pytest.mark.bd


@pytest.fixture(autouse=True)
def claves(monkeypatch):
    monkeypatch.setenv("CV_CLAVES", "1:" + base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("CV_CLAVE_ACTIVA", "1")


def _dar_antiguos(persona, *tipos, version="v2"):
    """Consents as they were stored before the bump."""
    with base_de_datos.transaccion() as c:
        for tipo in tipos:
            c.execute(text("INSERT INTO consentimientos (usuario_id, tipo, version) VALUES (:u, :t, :v)"),
                      {"u": _usuario_id(persona), "t": tipo, "v": version})


def _guardar_master(uid, contenido="Frontend senior con Angular"):
    with base_de_datos.transaccion() as c:
        version, nonce, cif = cifrado.cifrar(contenido, uid, "es")
        RepositorioDeUsuaria(c, uid).guardar_cv("es", "pdf", version, nonce, cif, len(contenido))


def test_the_current_version_is_v3():
    assert VERSION_DE_CONSENTIMIENTO == "v3"


@pytest.mark.parametrize("antigua", ["v1", "v2"])
def test_the_server_refuses_to_record_an_old_consent_and_accepts_v3(cliente, personas, antigua):
    vieja = _llamar(cliente, "POST", "/consentimientos", personas["ana"],
                    {"tipo": "enviar_cv_a_ia", "version": antigua})
    assert vieja.status_code == 422
    nueva = _llamar(cliente, "POST", "/consentimientos", personas["ana"], {"tipo": "enviar_cv_a_ia", "version": "v3"})
    assert nueva.status_code == 201


@pytest.mark.parametrize("antigua", ["v1", "v2"])
def test_an_old_consent_does_not_count_for_either_type(cliente, personas, antigua):
    _llamar(cliente, "GET", "/yo", personas["ana"])
    _dar_antiguos(personas["ana"], "almacenar_cv", "enviar_cv_a_ia", version=antigua)
    with base_de_datos.transaccion() as c:
        repo = RepositorioDeUsuaria(c, _usuario_id(personas["ana"]))
        assert not repo.tiene_consentimiento("almacenar_cv") and not repo.tiene_consentimiento("enviar_cv_a_ia")


def test_a_v2_consent_stops_the_neon_master_the_extraction_and_the_upload(cliente, personas):
    _llamar(cliente, "GET", "/yo", personas["ana"])
    uid = _usuario_id(personas["ana"])
    _guardar_master(uid)
    _dar_antiguos(personas["ana"], "almacenar_cv", "enviar_cv_a_ia")
    assert fuente_master.MasterEnBase(fuente_master._RepoEfimero(uid)).leer("es").texto == ""
    assert _llamar(cliente, "POST", "/extraccion", personas["ana"]).status_code == 403
    subida = cliente.post("/cv", headers=personas["ana"].cabeceras,
                          data={"archivo": (io.BytesIO(pdf_con_texto(CV_ES)), "cv.pdf", "application/pdf")})
    assert subida.status_code == 403


def test_with_only_a_v2_consent_generation_reads_the_drive_master_instead(cliente, personas):
    """What production (FUENTE_DATOS=notion) does until she accepts v3: no error, Drive only."""
    _llamar(cliente, "GET", "/yo", personas["ana"])
    uid = _usuario_id(personas["ana"])
    _guardar_master(uid, "CV subido al panel")
    _dar_antiguos(personas["ana"], "almacenar_cv", "enviar_cv_a_ia")
    base = fuente_master.MasterEnBase(fuente_master._RepoEfimero(uid))

    def drive(usuario, idioma):
        return SimpleNamespace(texto=usuario.get("en_drive", ""), url="")

    con_drive = fuente_master.resolver_master({"en_drive": "CV de Drive"}, "es", base=base, leer_drive=drive)
    assert con_drive.texto == "CV de Drive"
    # Without a Drive master there is nothing left: the uploaded CV is not used.
    assert fuente_master.resolver_master({}, "es", base=base, leer_drive=drive).texto == ""


def test_yo_reports_which_consents_are_current_so_the_panel_can_ask_again(cliente, personas):
    assert _llamar(cliente, "GET", "/yo", personas["ana"]).get_json()["consentimientos"] == {
        "almacenar_cv": False, "enviar_cv_a_ia": False}
    _dar_antiguos(personas["ana"], "almacenar_cv", "enviar_cv_a_ia")
    assert _llamar(cliente, "GET", "/yo", personas["ana"]).get_json()["consentimientos"] == {
        "almacenar_cv": False, "enviar_cv_a_ia": False}
    _llamar(cliente, "POST", "/consentimientos", personas["ana"], {"tipo": "almacenar_cv", "version": "v3"})
    assert _llamar(cliente, "GET", "/yo", personas["ana"]).get_json()["consentimientos"] == {
        "almacenar_cv": True, "enviar_cv_a_ia": False}


def test_yo_omits_the_field_without_a_database(cliente, personas, monkeypatch):
    from test_rutas_alta import srv
    monkeypatch.setattr(srv.usuarias, "consentimientos_vigentes",
                        lambda *a, **k: (_ for _ in ()).throw(srv.usuarias.BaseDeDatosNoDisponible()))
    cuerpo = _llamar(cliente, "GET", "/yo", personas["ana"]).get_json()
    assert "consentimientos" not in cuerpo
