"""Catalogo de mensajes para la usuaria (R32) y conversion a `ToolError` (R29b, R31).

Todo lo que ve la usuaria sale de aqui, en espanol y sin jerga. NUNCA se reenvia el
texto de una excepcion ni el `CVError.message` (puede traer `str(e)` de Drive, emails o
rutas): se traduce por codigo/estado y se escribe el texto del catalogo.
"""
from datetime import datetime

from mcp.server.mcpserver.exceptions import ToolError

_RENUEVA_SIN_FECHA = "mes que viene"

# Her own key skips both the quota and the global cap (ADR-010, amended 9-dic), so both refusals say it.
_CLAVE_PROPIA = ("Si quieres seguir ahora sin pagar, crea una clave gratuita de Groq y añádela en tu panel, "
                 "en Cuenta → Tu clave de IA: esas generaciones usan tu clave y no cuentan en esta cuota.")

_TEXTOS = {
    "cuota_agotada": "Has llegado al límite de tu cuota de este mes. Se renueva el {se_renueva}. " + _CLAVE_PROPIA,
    "tope_mensual": "El servicio ha llegado a su límite de gasto de este mes. Se renueva el {se_renueva}. "
                    + _CLAVE_PROPIA,
    "no_invitada": "Tu cuenta todavía no está en la lista de invitadas. Pide acceso a quien te invitó.",
    "sin_perfil": "No encuentro tu perfil en el sistema. Primero hay que darte de alta; "
                         "no se te ha descontado nada.",
    "master_ilegible": "No pude leer tu CV maestro en Drive (archivo ilegible o sin permisos). "
                       "Revísalo y vuelve a intentarlo. No se te descontó nada.",
    "drive": "No se pudo guardar el CV en Drive. No se te descontó nada de tu cuota. "
             "Puedes intentarlo de nuevo.",
    "modelo_no_disponible": "El servicio de generación no está disponible ahora mismo. "
                            "No se te descontó nada. Inténtalo de nuevo en unos minutos.",
    "byok_denegado": "No puedes generar sin tu clave propia ni generaciones gratuitas disponibles. "
                     "Añade tu clave en tu perfil.",
    "ocupado": "El servidor está ocupado con otras generaciones. "
               "No se te descontó nada. Inténtalo de nuevo en unos minutos.",
    "limite": "Estás pidiendo demasiado rápido. Vuelve a intentarlo en {espera} {segundos}.",
    "interrumpido": "La generación se interrumpió (el servidor se reinició). "
                    "No se te descontó nada. Vuelve a pedirlo.",
    "no_encontrado": "No encuentro ese trabajo.",
    "interno": "Algo ha fallado por mi parte. No se te descontó nada. Inténtalo de nuevo más tarde.",
    # Estados de un trabajo (R32)
    "en_cola": "Tu CV está en cola. Vuelve a pedirlo con consultar_cv en un minuto. "
               "Tu id es {trabajo_id}.",
    "generando": "Estoy generando tu CV (suele tardar 1-2 minutos; si el servidor estaba dormido, "
                 "hasta 1 minuto más). Pregunta con consultar_cv usando el id {trabajo_id}.",
    "listo": "Tu CV está listo: {link}",
    "listo_repetido": "Ya tenías este CV hecho, no se te ha cobrado de nuevo: {link}",
    "fallido": "No se pudo generar el CV. No se te descontó nada de tu cuota. Puedes intentarlo de nuevo.",
}

# Codigo guardado en `trabajos_cv.error_codigo` -> codigo del catalogo (solo cuando difiere).
_DE_TRABAJO = {"cuota": "cuota_agotada", "tope": "tope_mensual"}
# `error_codigo` de un trabajo fallido que tiene texto propio en el catalogo (el resto: texto generico).
_CAUSAS_DE_FALLO = {"ocupado", "drive", "master_ilegible", "modelo_no_disponible", "byok_denegado",
                    "sin_perfil"}
_POR_STATUS = {403: "byok_denegado", 404: "sin_perfil", 500: "drive", 502: "master_ilegible",
               503: "modelo_no_disponible"}


def _fecha(se_renueva) -> str:
    """dd/mm/aaaa a partir de un ISO; si no se entiende, no se inventa ni se cuela el valor."""
    try:
        return datetime.fromisoformat(str(se_renueva)).strftime("%d/%m/%Y")
    except ValueError:
        return _RENUEVA_SIN_FECHA


def mensaje(codigo: str, **datos) -> str:
    """Texto del catalogo. Un codigo desconocido cae en `interno`: nunca se inventa."""
    texto = _TEXTOS.get(codigo) or _TEXTOS["interno"]
    espera = int(datos.get("espera") or 1)
    return texto.format(
        se_renueva=_fecha(datos["se_renueva"]) if datos.get("se_renueva") else _RENUEVA_SIN_FECHA,
        espera=espera, segundos="segundo" if espera == 1 else "segundos",
        trabajo_id=datos.get("trabajo_id", ""), link=datos.get("link", ""))


def mensaje_de_estado(estado: str, *, codigo: str | None = None, trabajo_id=None, link: str | None = None,
                      avisos=(), se_renueva=None, repetido: bool = False) -> str:
    """Mensaje de un trabajo segun su estado de `trabajos_cv` (R32)."""
    if codigo == "sin_perfil_notion":  # rows written before the rename (F1-5a)
        codigo = "sin_perfil"
    if estado == "listo":
        texto = mensaje("listo_repetido" if repetido else "listo", link=link or "")
        return "\n".join([texto, *[f"Aviso: {a}" for a in avisos]])
    if estado == "rechazado":
        return mensaje(_DE_TRABAJO.get(codigo, "cuota_agotada"), se_renueva=se_renueva)
    if estado == "fallido" and codigo in _CAUSAS_DE_FALLO:
        return mensaje(codigo)  # causa concreta; todas dicen que no se descontó nada o que hay que actuar
    if estado in ("en_cola", "generando", "fallido", "interrumpido"):
        return mensaje(estado, trabajo_id=str(trabajo_id or ""))
    return mensaje("interno")


_VALIDACION = {
    "idioma": "El idioma debe ser «es» (español) o «en» (inglés).",
    "vacio": "Falta el campo {campo}: no puede estar vacío.",
    "largo": "El campo {campo} es demasiado largo (máximo {maximo} caracteres).",
}


def validacion(tipo: str, *, campo: str = "", maximo: int = 0) -> ToolError:
    """Entrada mal formada (R18): se dice QUE campo falla, sin tocar cuota ni modelo."""
    return ToolError(_VALIDACION[tipo].format(campo=campo, maximo=maximo))


def tool_error(codigo: str, **datos) -> ToolError:
    return ToolError(mensaje(codigo, **datos))


def desde_cverror(error) -> ToolError:
    """Traduce un `CVError` por su status: su `message` NUNCA llega a la usuaria (R29b)."""
    status = getattr(error, "status", None)
    if status == 429:
        extra = getattr(error, "extra", None) or {}
        codigo = "tope_mensual" if extra.get("motivo") == "tope" else "cuota_agotada"
        return tool_error(codigo, se_renueva=extra.get("se_renueva"))
    return tool_error(_POR_STATUS.get(status, "interno"))


def desde_excepcion(_error: BaseException) -> ToolError:
    """Cualquier otra excepcion: mensaje generico. Quien llama registra solo el tipo."""
    return tool_error("interno")
