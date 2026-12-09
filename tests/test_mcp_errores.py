"""Catalogo de mensajes (R32) y conversion a ToolError (R29b, R31).

Los textos son los de la spec, letra por letra: son lo que lee la usuaria.
"""
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_remoto import errores

ID = "11111111-2222-3333-4444-555555555555"


@pytest.mark.parametrize("estado,esperado", [
    ("en_cola", f"Tu CV está en cola. Vuelve a pedirlo con consultar_cv en un minuto. Tu id es {ID}."),
    ("generando", "Estoy generando tu CV (suele tardar 1-2 minutos; si el servidor estaba dormido, "
                  f"hasta 1 minuto más). Pregunta con consultar_cv usando el id {ID}."),
    ("fallido", "No se pudo generar el CV. No se te descontó nada de tu cuota. Puedes intentarlo de nuevo."),
    ("interrumpido", "La generación se interrumpió (el servidor se reinició). "
                     "No se te descontó nada. Vuelve a pedirlo."),
])
def test_texto_exacto_por_estado(estado, esperado):
    assert errores.mensaje_de_estado(estado, trabajo_id=ID) == esperado


def test_listo_lleva_el_link_y_los_avisos():
    assert errores.mensaje_de_estado("listo", link="https://drive/x") == "Tu CV está listo: https://drive/x"
    con_avisos = errores.mensaje_de_estado("listo", link="https://drive/x", avisos=["Revisa el titular"])
    assert con_avisos == "Tu CV está listo: https://drive/x\nAviso: Revisa el titular"


def test_listo_repetido_avisa_de_que_no_se_cobro_otra_vez():
    assert errores.mensaje_de_estado("listo", link="https://drive/x", repetido=True) == (
        "Ya tenías este CV hecho, no se te ha cobrado de nuevo: https://drive/x")


def test_rechazado_por_cuota_y_por_tope_dicen_cuando_se_renueva():
    assert errores.mensaje_de_estado("rechazado", codigo="cuota", se_renueva="2030-02-01") == (
        "Has llegado al límite de tu cuota de este mes. Se renueva el 01/02/2030. Si quieres seguir ahora sin pagar, crea una clave gratuita de Groq y añádela en tu panel, en Cuenta → Tu clave de IA: esas generaciones usan tu clave y no cuentan en esta cuota.")
    assert errores.mensaje_de_estado("rechazado", codigo="tope", se_renueva="2030-02-01") == (
        "El servicio ha llegado a su límite de gasto de este mes. Se renueva el 01/02/2030. Si quieres seguir ahora sin pagar, crea una clave gratuita de Groq y añádela en tu panel, en Cuenta → Tu clave de IA: esas generaciones usan tu clave y no cuentan en esta cuota.")


def test_rechazado_sin_fecha_no_inventa_una():
    assert errores.mensaje_de_estado("rechazado", codigo="cuota") == (
        "Has llegado al límite de tu cuota de este mes. Se renueva el mes que viene. Si quieres seguir ahora sin pagar, crea una clave gratuita de Groq y añádela en tu panel, en Cuenta → Tu clave de IA: esas generaciones usan tu clave y no cuentan en esta cuota.")


def test_fecha_de_renovacion_ilegible_no_se_cuela_en_el_mensaje():
    texto = errores.mensaje_de_estado("rechazado", codigo="cuota", se_renueva="<script>")
    assert "<script>" not in texto and texto.startswith(
        "Has llegado al límite de tu cuota de este mes. Se renueva el mes que viene. ")


def test_no_encontrado_es_un_solo_texto():
    assert errores.mensaje("no_encontrado") == "No encuentro ese trabajo."


def test_un_fallido_por_ocupado_pide_esperar_en_vez_de_reintentar_ya():
    texto = errores.mensaje_de_estado("fallido", codigo="ocupado")
    assert "ocupado" in texto.lower() and "No se te descontó nada" in texto


def test_estado_desconocido_cae_al_mensaje_interno_sin_romper():
    assert errores.mensaje_de_estado("raro") == errores.mensaje("interno")


def test_el_limite_dice_cuantos_segundos_esperar():
    assert "45 segundos" in errores.mensaje("limite", espera=45)
    assert "1 segundo." in errores.mensaje("limite", espera=1)


CODIGOS = ["cuota_agotada", "tope_mensual", "no_invitada", "sin_perfil_notion", "master_ilegible", "drive",
           "modelo_no_disponible", "byok_denegado", "ocupado", "limite", "interrumpido", "no_encontrado",
           "interno"]


@pytest.mark.parametrize("codigo", CODIGOS)
def test_cada_codigo_del_catalogo_tiene_mensaje_en_espanol_sin_jerga(codigo):
    texto = errores.mensaje(codigo, espera=5, se_renueva="2030-02-01")
    assert texto and "Traceback" not in texto and "{" not in texto


def test_tool_error_lleva_el_mensaje_del_catalogo():
    error = errores.tool_error("no_invitada")
    assert isinstance(error, ToolError) and str(error) == errores.mensaje("no_invitada")


def test_codigo_desconocido_es_interno_no_se_inventa_texto():
    assert errores.mensaje("inventado") == errores.mensaje("interno")


class _CVErrorConSecretos(Exception):
    """Como el CVError real: `message` mete detalles internos (str(e) de Drive, emails...)."""

    def __init__(self, status, message, extra=None):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra or {}


@pytest.mark.parametrize("status,codigo", [(404, "sin_perfil_notion"), (403, "byok_denegado"),
                                           (502, "master_ilegible"), (500, "drive"),
                                           (503, "modelo_no_disponible"), (418, "interno")])
def test_un_cverror_nunca_pasa_su_texto_original(status, codigo):
    secreto = "token=ya29.SECRETO vero@example.com /tmp/x"
    error = errores.desde_cverror(_CVErrorConSecretos(status, secreto))
    assert isinstance(error, ToolError)
    assert str(error) == errores.mensaje(codigo)
    assert "SECRETO" not in str(error) and "vero@example.com" not in str(error)


def test_un_cverror_429_distingue_cuota_y_tope_y_trae_la_fecha():
    cuota = errores.desde_cverror(_CVErrorConSecretos(429, "x", {"motivo": "cuota", "se_renueva": "2030-02-01"}))
    tope = errores.desde_cverror(_CVErrorConSecretos(429, "x", {"motivo": "tope", "se_renueva": "2030-02-01"}))
    assert str(cuota) == errores.mensaje("cuota_agotada", se_renueva="2030-02-01")
    assert str(tope) == errores.mensaje("tope_mensual", se_renueva="2030-02-01")
    assert str(cuota) != str(tope)


def test_una_excepcion_cualquiera_es_interno_y_no_filtra_su_texto():
    error = errores.desde_excepcion(RuntimeError("postgres://user:clave@host/db"))
    assert str(error) == errores.mensaje("interno") and "clave" not in str(error)


@pytest.mark.parametrize("codigo", ["drive", "master_ilegible", "modelo_no_disponible", "byok_denegado",
                                    "sin_perfil_notion"])
def test_un_fallido_con_causa_conocida_dice_la_causa_del_catalogo(codigo):
    assert errores.mensaje_de_estado("fallido", codigo=codigo) == errores.mensaje(codigo)


def test_un_fallido_con_codigo_raro_cae_en_el_texto_generico_de_la_spec():
    assert errores.mensaje_de_estado("fallido", codigo="inventado") == errores.mensaje_de_estado("fallido")
