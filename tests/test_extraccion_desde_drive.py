"""POST /extraccion falls back to her own Drive master (D37). No database, no Drive, no LLM.

Every rule runs against both apps. The database, the ledger and the model chain are fakes; the
master resolver (`server._resolver_master` -> fuente_master) is the real one, over a fake Drive read.
"""
import contextlib
import logging
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import alta_core
import api
import base_de_datos
import byok
import cuota
import drive
import extraccion
import fuente_master
import llm
import privacidad
import propuestas
import rutas_alta
import server
import usuarias
from cifrado import cifrar
from drive import MasterCV
from errores import CVError
from llm import RespuestaLLM

DUENA, INVITADA = "duena@ejemplo.es", "invitada@ejemplo.es"
UID = uuid.UUID("11111111-1111-1111-1111-111111111111")
URL_EN = "https://docs.google.com/document/d/FILEID-SECRETO-EN/edit"
URL_ES = "https://docs.google.com/document/d/FILEID-SECRETO-ES/edit"
CV_EN = "DRIVE-EN-CENTINELA\nFrontend developer\nMadrid, Spain\nSkills: Angular."
CV_ES = "DRIVE-ES-CENTINELA\nFrontend developer\nMadrid, Spain\nSkills: Angular."
SALIDA = '[{"campo": "rol", "valor": "Frontend developer", "cita": "Frontend developer"}]'
PROPUESTA = [{"campo": "rol", "valor": "Frontend developer", "cita": "Frontend developer"}]


class Mundo:
    """Everything outside the route: what she has stored and what was done with it."""

    def __init__(self):
        self.email = DUENA
        self.consentimiento = True
        self.apagada = False
        self.subido = None
        self.perfil = {"cv_master_url": URL_EN, "cv_master_url_es": URL_ES}
        self.drive = {"en": CV_EN, "es": CV_ES}
        self.fallo_drive = None
        self.fallo_perfil = None
        self.rechazo = None
        self.salida = SALIDA
        self.perfiles_pedidos, self.lecturas, self.reservas, self.prompts, self.cierres = [], [], [], [], []
        # BYOK: her saved keys {provider: key}, whether the stored one can be read, the calls made with it
        self.claves, self.clave_ilegible, self.fallo_clave = {}, False, None
        self.llamadas_con_su_clave, self.origenes, self.buzon_exento = [], [], False


@pytest.fixture
def mundo(monkeypatch):
    m = Mundo()
    monkeypatch.setenv("CUOTA_EXENTAS", DUENA)
    monkeypatch.setenv("CV_CLAVES", "1:" + "QUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUE=")
    monkeypatch.setenv("CV_CLAVE_ACTIVA", "1")
    monkeypatch.setenv("ANTHROPIC_CLAVE_ALTA", "clave-alta-de-prueba")
    monkeypatch.setattr(base_de_datos, "configurada", lambda: True)
    monkeypatch.setattr(base_de_datos, "transaccion", lambda: contextlib.nullcontext(object()))

    class Repo:
        def __init__(self, conexion, usuario_id):
            assert usuario_id == UID

        def tiene_consentimiento(self, tipo):
            assert tipo == "enviar_cv_a_ia"
            return m.consentimiento

        def cv_mas_reciente(self):
            return m.subido

        def proveedor_de_clave_reciente(self):
            return next(reversed(m.claves), None)

        def tiene_clave_api(self, proveedor):
            return proveedor in m.claves

        def obtener_clave_api(self, proveedor):
            if m.clave_ilegible:
                raise byok.ErrorDeCifrado("Decryption failed")
            return m.claves[proveedor]

        def consumir_trial(self):
            raise AssertionError("an extraction never spends a generation trial")

    monkeypatch.setattr(alta_core, "RepositorioDeUsuaria", Repo)
    monkeypatch.setattr(rutas_alta, "RepositorioDeUsuaria", Repo)
    monkeypatch.setattr(extraccion, "desactivada", lambda c: m.apagada)

    def reservar(usuario_id, largo, *, modelo, origen="bienvenida"):
        m.reservas.append((usuario_id, largo))
        m.origenes.append(origen)
        return extraccion.Rechazo(m.rechazo) if m.rechazo else extraccion.Reserva(7, Decimal("0.01"))

    monkeypatch.setattr(extraccion, "reservar", reservar)
    monkeypatch.setattr(extraccion, "marcar_completada", lambda i, *a: m.cierres.append("completada"))
    monkeypatch.setattr(extraccion, "marcar_fallida", lambda i: m.cierres.append("fallida"))

    def cadena(prompt, model=None):
        m.prompts.append(prompt)
        return RespuestaLLM(m.salida, model, 100, 10)

    monkeypatch.setattr(llm, "call_llm_extraccion", cadena)

    def con_su_clave(prompt, *, model, api_key, proveedor):
        m.llamadas_con_su_clave.append((proveedor, api_key))
        if m.fallo_clave:
            raise m.fallo_clave
        return RespuestaLLM(m.salida, model, 100, 10)

    monkeypatch.setattr(llm, "call_llm_extraccion_con_clave_propia", con_su_clave, raising=False)
    monkeypatch.setattr(cuota, "_usuaria_exenta", lambda c, usuario_id: m.buzon_exento)
    monkeypatch.delenv("BYOK_PROPIETARIAS", raising=False)

    def perfil_de(email):
        m.perfiles_pedidos.append(email)
        if m.fallo_perfil:
            raise m.fallo_perfil
        return None if m.perfil is None else dict(m.perfil)

    monkeypatch.setattr(server, "perfil_de", perfil_de)

    def leer_drive(usuario, idioma):
        m.lecturas.append(idioma)
        if m.fallo_drive:
            raise m.fallo_drive
        return MasterCV(m.drive[idioma], usuario.get("cv_master_url", ""))

    monkeypatch.setattr(server, "leer_cv_master_desde_drive", leer_drive)

    # Somebody else's master stored in Neon, reachable only through a mailbox: it must never be read.
    class MasterAjeno:
        def leer(self, idioma):
            return fuente_master.LecturaMaster("MASTER-AJENO", "", idioma)

    monkeypatch.setattr(fuente_master, "base_para_email", lambda email: MasterAjeno() if email else None)
    return m


@pytest.fixture(params=["flask", "fastapi"])
def extraer(request, mundo, monkeypatch):
    """POST /extraccion on one app, signed in as `mundo.email`. Returns (status, body)."""
    def identidad():
        return SimpleNamespace(email=mundo.email, sub="sub-de-prueba", nombre="Ana")

    if request.param == "flask":
        def identificar(cabecera, config, claves, autorizar):
            quien = identidad()
            autorizar(quien)
            return quien

        monkeypatch.setattr(server, "identificar", identificar)
        monkeypatch.setattr(usuarias, "resolver_o_crear", lambda *a, **k: UID)
        cliente = server.app.test_client()

        def llamar(cuerpo=None, consulta=""):
            r = cliente.post("/extraccion" + consulta, json=cuerpo)
            return r.status_code, r.get_json()
        yield llamar
    else:
        api.app.dependency_overrides[api.get_current_user] = lambda: (identidad(), UID)
        cliente = TestClient(api.app)

        def llamar(cuerpo=None, consulta=""):
            r = cliente.post("/extraccion" + consulta, json=cuerpo)
            return r.status_code, r.json()
        yield llamar
        api.app.dependency_overrides.clear()


def _subido(texto):
    version, nonce, protegido = cifrar(texto, UID, "en")
    return SimpleNamespace(idioma="en", clave_version=version, nonce=nonce, cifrado=protegido,
                           caracteres=len(texto))


def _nada_leido_ni_gastado(mundo):
    assert mundo.lecturas == [] and mundo.reservas == [] and mundo.prompts == []


def test_without_an_upload_the_english_drive_master_is_used(extraer, mundo):
    assert extraer() == (200, {"estado": "propuesta", "propuestas": PROPUESTA, "fuente": "drive"})
    assert mundo.lecturas == ["en"]
    assert CV_EN in mundo.prompts[0]
    assert mundo.reservas == [(UID, propuestas.largo_del_prompt(len(CV_EN)))]
    assert mundo.cierres == ["completada"]
    assert mundo.perfiles_pedidos == [DUENA]


@pytest.mark.parametrize("ingles", ["", "   \n "])
def test_without_an_english_master_the_spanish_one_is_used(extraer, mundo, ingles):
    mundo.drive["en"] = ingles
    assert extraer()[1]["fuente"] == "drive"
    assert mundo.lecturas == ["en", "es"] and CV_ES in mundo.prompts[0]


@pytest.mark.parametrize("campo", ["cv_master_url", "cv_master_url_es", "cv_master_file_id"])
def test_any_configured_master_is_enough(extraer, mundo, campo):
    mundo.perfil = {campo: "x"}
    assert extraer()[1]["fuente"] == "drive"


def test_an_uploaded_cv_wins_and_drive_is_not_touched(extraer, mundo):
    mundo.subido = _subido("SUBIDO-CENTINELA\nFrontend developer")
    assert extraer() == (200, {"estado": "propuesta", "propuestas": PROPUESTA, "fuente": "subido"})
    assert "SUBIDO-CENTINELA" in mundo.prompts[0]
    assert mundo.lecturas == [] and mundo.perfiles_pedidos == []


def test_a_guest_with_a_leftover_link_never_reads_drive(extraer, mundo):
    mundo.email = INVITADA
    assert extraer() == (404, {"ok": False, "error": "no encontrado"})
    _nada_leido_ni_gastado(mundo)
    assert mundo.perfiles_pedidos == []


@pytest.mark.parametrize("perfil", [None, {}, {"cv_master_url": " ", "cv_master_url_es": ""}])
def test_an_owner_without_a_master_is_still_a_404(extraer, mundo, perfil):
    mundo.perfil = perfil
    assert extraer() == (404, {"ok": False, "error": "no encontrado"})
    _nada_leido_ni_gastado(mundo)


def test_a_profile_of_another_account_is_not_used(extraer, mundo):
    mundo.perfil["user_id"] = str(uuid.uuid4())
    assert extraer() == (404, {"ok": False, "error": "no encontrado"})
    _nada_leido_ni_gastado(mundo)


def test_her_own_profile_from_neon_is_used(extraer, mundo):
    mundo.perfil["user_id"] = str(UID)
    assert extraer()[1]["fuente"] == "drive"


def test_nothing_in_the_request_chooses_the_source(extraer, mundo):
    mundo.email = INVITADA
    estado, _ = extraer({"cv_master_url": URL_EN, "file_id": "x", "email": DUENA, "usuario_id": str(uuid.uuid4())},
                        "?email=" + DUENA)
    assert estado == 404 and mundo.perfiles_pedidos == []


def test_without_consent_drive_is_not_called(extraer, mundo):
    mundo.consentimiento = False
    assert extraer() == (403, {"ok": False, "error": "consentimiento necesario"})
    _nada_leido_ni_gastado(mundo)
    assert mundo.perfiles_pedidos == []


def test_the_kill_switch_answers_before_anything(extraer, mundo):
    mundo.apagada, mundo.consentimiento = True, False
    assert extraer() == (200, {"estado": "manual", "motivo": "desactivada"})
    _nada_leido_ni_gastado(mundo)
    assert mundo.perfiles_pedidos == []


def test_without_the_dedicated_key_drive_is_not_read(extraer, mundo, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_CLAVE_ALTA")
    assert extraer() == (200, {"estado": "manual", "motivo": "indisponible"})
    _nada_leido_ni_gastado(mundo)


@pytest.mark.parametrize("motivo", ["ya_usada", "tope", "desactivada"])
def test_the_drive_branch_does_not_bypass_the_reservation(extraer, mundo, motivo):
    mundo.rechazo = motivo
    extra = {"puede_con_su_clave": True} if motivo in ("ya_usada", "tope") else {}
    assert extraer() == (200, {"estado": "manual", "motivo": motivo, **extra})
    assert len(mundo.reservas) == 1 and mundo.prompts == [] and mundo.cierres == []


@pytest.mark.parametrize("fallo", ["lanza", "vacio"])
def test_a_drive_failure_is_the_manual_form_and_nothing_is_reserved_or_leaked(extraer, mundo, caplog, fallo):
    if fallo == "lanza":
        mundo.fallo_drive = RuntimeError(f"cannot read {URL_EN} {CV_EN}")
    else:
        mundo.drive = {"en": "", "es": ""}
    with caplog.at_level(logging.DEBUG):
        assert extraer() == (200, {"estado": "manual", "motivo": "cv_no_disponible"})
    assert mundo.reservas == [] and mundo.prompts == []
    registrado = privacidad.volcar_registros(caplog.records)
    for secreto in ("SECRETO", "CENTINELA", "docs.google.com"):
        assert secreto not in registrado


def test_an_unavailable_database_reading_the_profile_is_the_503(extraer, mundo):
    mundo.fallo_perfil = CVError(503, "servicio no disponible")
    estado, cuerpo = extraer()
    assert estado == 503 and cuerpo["error"] == "servicio no disponible"
    _nada_leido_ni_gastado(mundo)


def test_a_failing_profile_store_is_the_manual_form(extraer, mundo, caplog):
    mundo.fallo_perfil = RuntimeError("notion says FILEID-SECRETO-EN")
    assert extraer() == (200, {"estado": "manual", "motivo": "cv_no_disponible"})
    _nada_leido_ni_gastado(mundo)
    assert "SECRETO" not in privacidad.volcar_registros(caplog.records)


def test_a_citation_is_checked_against_the_text_that_was_sent(extraer, mundo):
    mundo.drive["en"] = "Frontend developer\n" + "x " * propuestas.PRESUPUESTO_DE_CV + "\nMadrid, Spain"
    mundo.salida = ('[{"campo": "rol", "valor": "Frontend developer", "cita": "Frontend developer"},'
                    ' {"campo": "ubicacion", "valor": "Madrid", "cita": "Madrid, Spain"}]')
    assert extraer()[1]["propuestas"] == PROPUESTA
    assert "Madrid, Spain" not in mundo.prompts[0]


def test_the_drive_reader_does_not_log_the_file_id_or_the_error(monkeypatch, caplog):
    class Servicio:
        def files(self):
            raise RuntimeError("https://www.googleapis.com/drive/v3/files/FILEID-SECRETO-EN CENTINELA")

    monkeypatch.setattr(drive, "get_drive_service", Servicio)
    with caplog.at_level(logging.DEBUG):
        assert drive.leer_cv_master_desde_drive({"cv_master_url": URL_EN}, "en") == MasterCV("", URL_EN)
    registrado = privacidad.volcar_registros(caplog.records)
    assert "SECRETO" not in registrado and "CENTINELA" not in registrado
    assert "RuntimeError" in registrado
