"""A generation the model answered but the user never received gives her units back (ADR-010).

Bug: `cuota.generar` closed the reservation as `completada` right after the model answered, and
the route still had to build the DOCX and upload it to Drive. If that failed, the user lost her
units without a CV and paid again on retry. Now a failure before delivery flips the row to
`fallida` (no units) while `coste_real` stays, so the global cap keeps counting what was spent.

Hermetic: the ledger is an in-memory fake that understands the few UPDATEs `cuota` issues; no
database, model, Drive or Notion is touched.
"""
import itertools
import re
from decimal import Decimal

import pytest

import base_de_datos
import cuota
import server as srv
from cuota import Reserva
from drive import MasterCV
from llm import RespuestaLLM
from test_guardrails_traducido import CV_SALIDA, PERFIL_BASE

CLAVE = "clave-de-prueba-larga-y-aleatoria"
EMAIL = "invitada@example.org"
DATOS = {"email": EMAIL, "empresa": "Acme", "puesto": "Frontend", "descripcion": "corta", "idioma": "es"}
CARTA = "Trabajo con React desde hace años y me interesa vuestro producto."
ESTIMADO = Decimal("0.2000")


class _Resultado:
    def __init__(self, filas):
        self.rowcount = filas


class _Libro:
    """In-memory `gastos_generacion`: just the UPDATEs of `cuota`, with their WHERE guards."""

    def __init__(self):
        self.filas = {}
        self._ids = itertools.count(1)

    def reservar(self, usuario_id, tipo, largo_prompt, *, max_tokens, modelo, ahora=None):
        id_ = next(self._ids)
        unidades = cuota.UNIDADES[tipo]
        self.filas[id_] = {"tipo": tipo, "unidades": unidades, "estado": "reservada",
                           "coste_estimado": ESTIMADO, "coste_real": None}
        return Reserva(id_, ESTIMADO, unidades)

    # what the two limits are made of, same rules as cuota.unidades_usadas / gasto_del_mes
    def unidades_usadas(self):
        return sum((f["unidades"] for f in self.filas.values() if f["estado"] != "fallida"), Decimal(0))

    def gasto(self):
        return sum((f["coste_real"] if f["coste_real"] is not None else f["coste_estimado"]
                    for f in self.filas.values()), Decimal(0))

    def estados(self):
        return [f["estado"] for f in self.filas.values()]

    # the connection the fake `transaccion` hands to cuota
    def execute(self, sentencia, params):
        sql = " ".join(str(sentencia).split())
        destino = re.search(r"SET estado = '(\w+)'", sql).group(1)
        requerido = re.search(r"AND estado = '(\w+)'", sql).group(1)
        fila = self.filas.get(params["i"])
        if fila is None or fila["estado"] != requerido:
            return _Resultado(0)
        fila["estado"] = destino
        if destino == "completada":
            fila["coste_real"] = params["c"]
        if "coste_real = NULL" in sql:
            fila["coste_real"] = None
        return _Resultado(1)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def libro(monkeypatch):
    libro = _Libro()
    monkeypatch.setattr(base_de_datos, "transaccion", lambda: libro)
    monkeypatch.setattr(cuota, "_usuaria_sujeta", lambda email: "usuaria-1")
    monkeypatch.setattr(cuota, "reservar", libro.reservar)
    for variable in ("AVISO_GASTO_EMAIL", "BREVO_API_KEY", "BREVO_REMITENTE"):
        monkeypatch.delenv(variable, raising=False)
    return libro


@pytest.fixture(autouse=True)
def entorno(monkeypatch):
    monkeypatch.setattr(srv, "CLAVE_MAQUINA", CLAVE)
    monkeypatch.setattr(srv, "buscar_oferta_en_notion", lambda e, p: None)
    monkeypatch.setattr(srv, "buscar_usuario_por_email",
                        lambda e: {"nombre": "Ana", "cv_master_url": "https://d/es", "email": e})
    monkeypatch.setattr(srv, "leer_cv_master_desde_drive",
                        lambda u, i: MasterCV(PERFIL_BASE + "\nFrontend. React.", "https://d/es"))
    monkeypatch.setattr(srv, "call_llm_invitada",
                        lambda p, **kw: RespuestaLLM(CV_SALIDA, "modelo-falso", 1000, 500))
    monkeypatch.setattr(srv, "generar_docx_con_cabecera", lambda *a, **k: b"docx")
    monkeypatch.setattr(srv, "subir_cv_a_drive", lambda b, n, **k: "https://drive/cv")
    monkeypatch.setattr(srv, "guardar_link_cv_en_notion", lambda *a, **k: True)


def _post(ruta):
    return srv.app.test_client().post(ruta, json=DATOS, headers={"X-Clave-Maquina": CLAVE})


def _drive_cae(monkeypatch):
    def cae(b, n, **k):
        raise RuntimeError("Drive: token secreto-xyz caducado")
    monkeypatch.setattr(srv, "subir_cv_a_drive", cae)


# --- cuota.devolver_unidades --------------------------------------------------------------------------

def test_returning_units_flips_a_completed_row_to_failed_and_keeps_its_real_cost(libro):
    r = libro.reservar("u", "cv", 10, max_tokens=1, modelo="m")
    assert cuota.marcar_completada(r.id, Decimal("0.0150"), 1000, 500)
    assert libro.unidades_usadas() == cuota.UNIDADES["cv"]

    assert cuota.devolver_unidades(r.id) is True

    assert libro.estados() == ["fallida"]
    assert libro.unidades_usadas() == 0
    assert libro.gasto() == Decimal("0.0150")          # the tokens were spent: the cap keeps them


@pytest.mark.parametrize("estado", ["reservada", "fallida"])
def test_returning_units_only_touches_a_completed_row(libro, estado):
    r = libro.reservar("u", "cv", 10, max_tokens=1, modelo="m")
    libro.filas[r.id]["estado"] = estado
    assert cuota.devolver_unidades(r.id) is False
    assert libro.estados() == [estado]


def test_returning_units_twice_is_harmless(libro):
    r = libro.reservar("u", "cv", 10, max_tokens=1, modelo="m")
    cuota.marcar_completada(r.id, Decimal("0.0150"), 1, 1)
    assert cuota.devolver_unidades(r.id) is True
    assert cuota.devolver_unidades(r.id) is False


# --- generar exposes the reservation ------------------------------------------------------------------------

def test_generar_reports_the_reservation_id_before_the_model_is_called(libro):
    vistos = []
    cuota.generar(EMAIL, "cv", "x", modelo="m", max_tokens=1, al_reservar=vistos.append,
                  llamar=lambda: (vistos.append("modelo"), RespuestaLLM("t", "m", 1, 1))[1])
    assert vistos == [1, "modelo"]


def test_generar_does_not_report_anything_for_a_user_not_subject_to_the_quota(monkeypatch):
    monkeypatch.setattr(cuota, "_usuaria_sujeta", lambda email: None)
    vistos = []
    cuota.generar(EMAIL, "cv", "x", modelo="m", max_tokens=1, al_reservar=vistos.append,
                  llamar=lambda: RespuestaLLM("t", "m"))
    assert vistos == []


# --- the CV route -------------------------------------------------------------------------------------------

def test_a_drive_failure_after_the_model_returns_the_units_but_the_cost_still_counts(libro, monkeypatch):
    _drive_cae(monkeypatch)
    r = _post("/generar-cv")
    assert r.status_code == 500
    assert libro.estados() == ["fallida"]
    assert libro.unidades_usadas() == 0
    assert libro.gasto() == cuota.coste_real_eur(1000, 500) > 0   # the real cost, for the global cap


def test_the_drive_error_answer_does_not_leak_the_exception_text(libro, monkeypatch):
    _drive_cae(monkeypatch)
    cuerpo = _post("/generar-cv").get_json()
    assert "secreto-xyz" not in str(cuerpo) and "RuntimeError" not in str(cuerpo)


def test_a_docx_build_failure_after_the_model_also_returns_the_units(libro, monkeypatch):
    def cae(*a, **k):
        raise ValueError("docx roto")
    monkeypatch.setattr(srv, "generar_docx_con_cabecera", cae)
    assert _post("/generar-cv").status_code == 500
    assert libro.estados() == ["fallida"] and libro.unidades_usadas() == 0


def test_a_delivered_cv_consumes_the_units_exactly_once(libro):
    r = _post("/generar-cv")
    assert r.status_code == 200
    assert libro.estados() == ["completada"]
    assert libro.unidades_usadas() == cuota.UNIDADES["cv"]


def test_a_notion_annotation_failure_does_not_refund_a_delivered_cv(libro, monkeypatch):
    monkeypatch.setattr(srv, "guardar_link_cv_en_notion", lambda *a, **k: False)
    r = _post("/generar-cv")
    assert r.status_code == 200 and r.get_json()["link_anotado_en_notion"] is False
    assert libro.estados() == ["completada"]
    assert libro.unidades_usadas() == cuota.UNIDADES["cv"]


def test_retrying_after_a_drive_failure_is_charged_once(libro, monkeypatch):
    _drive_cae(monkeypatch)
    assert _post("/generar-cv").status_code == 500
    monkeypatch.setattr(srv, "subir_cv_a_drive", lambda b, n, **k: "https://drive/cv")
    assert _post("/generar-cv").status_code == 200
    assert libro.unidades_usadas() == cuota.UNIDADES["cv"]


def test_the_owner_legacy_flow_is_not_metered_and_still_works(monkeypatch):
    monkeypatch.setattr(cuota, "_usuaria_sujeta", lambda email: None)
    monkeypatch.setattr(srv, "call_llm_calidad", lambda p, **kw: RespuestaLLM(CV_SALIDA, "modelo-falso"))
    monkeypatch.setattr(base_de_datos, "transaccion", lambda: pytest.fail("the ledger must not be touched"))
    assert _post("/generar-cv").status_code == 200
    _drive_cae(monkeypatch)
    assert _post("/generar-cv").status_code == 500


# --- the letter ---------------------------------------------------------------------------------------------

def test_a_letter_that_fails_after_the_model_returns_the_units(libro, monkeypatch):
    monkeypatch.setattr(srv, "call_llm_invitada", lambda p, **kw: RespuestaLLM(CARTA, "modelo-falso", 400, 200))

    def cae(*a, **k):
        raise ValueError("guardrail roto")
    monkeypatch.setattr(srv.guardrails, "revisar", cae)
    assert _post("/generar-carta").status_code == 500
    assert libro.estados() == ["fallida"] and libro.unidades_usadas() == 0
    assert libro.gasto() == cuota.coste_real_eur(400, 200)


def test_a_delivered_letter_consumes_its_units_once(libro, monkeypatch):
    monkeypatch.setattr(srv, "call_llm_invitada", lambda p, **kw: RespuestaLLM(CARTA, "modelo-falso", 400, 200))
    assert _post("/generar-carta").status_code == 200
    assert libro.estados() == ["completada"]
    assert libro.unidades_usadas() == cuota.UNIDADES["carta"]
