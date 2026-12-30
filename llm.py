"""Capa LLM: quien escribe cada documento, en que orden se cae y con que backend.

CUATRO cadenas (`call_llm_extraccion` y `call_llm_invitada` son solo Claude y Groq, nada mas), y confundirlas ha costado tiempo antes:

- `call_llm`: Groq primario, luego Gemini, luego Claude. Uso general.
- `call_llm_calidad`: **Claude primario**, con Groq de fallback. Es la que escribe
  el CV y la carta, o sea lo que sale hacia las empresas. Solo para la duena y el modo heredado.
- `call_llm_invitada`: Claude (clave general) y Groq. El CV y la carta de las usuarias con
  cuenta en la base de datos: su consentimiento nombra solo a Anthropic y Groq, asi que
  nunca Gemini. `server` la elige a traves de `cuota.generar`.

DOS backends para la primera, elegidos con `LLM_BACKEND`:

- `casera` (por defecto): tres llamadas con `requests`, cero dependencias extra.
- `litellm`: la libreria estandar del sector. Escrita y probada, APAGADA por
  defecto. Cuesta +146 MB de disco, +5,96 s de arranque y 207 MB de RAM frente a
  los 9 MB del proceso pelado. Se enciende el dia que el alojamiento lo aguante,
  sin tocar una linea. El porque esta medido en `docs/ADR-004-llm-backend.md`.

Los modelos se retiran sin avisar y la cadena de fallback casi nunca se ejercita,
asi que puede llevar meses muerta sin que nadie lo note. Por eso los defaults de
aqui estan cubiertos por `tests/test_modelos_retirados.py`.

Lee sus credenciales del entorno igual que el servidor: no importa nada de
`server`. Extraido el 28-ago-2026.
"""
import contextvars
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturoSinRespuesta
from contextlib import contextmanager
from typing import NamedTuple, Protocol

import anthropic
import requests

logger = logging.getLogger(__name__)

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.6-flash")

CLAUDE_API_KEY = os.getenv("CLAUDE_API_KEY", "")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-haiku-4-5")

CV_MODEL = os.getenv("CV_MODEL", "claude-haiku-4-5")
CARTA_MODEL = os.getenv("CARTA_MODEL", "claude-sonnet-4-6")

class RespuestaLLM(NamedTuple):
    """Respuesta de un LLM junto al modelo que la generó DE VERDAD.

    Sin esto no se puede saber si el CV lo escribió Claude o el fallback
    de Groq: los endpoints reportaban el modelo configurado, no el usado.
    """
    contenido: str
    modelo:    str
    # Lo que gasto la llamada, tal como lo informa el proveedor. None si no lo
    # informa: nunca un cero inventado. Ver tests/test_consumo_tokens.py.
    tokens_entrada: int | None = None
    tokens_salida:  int | None = None


class TextoConConsumo(str):
    """El texto de Claude, que ademas recuerda cuantos tokens costo.

    Es un `str` a proposito: quien solo quiere el texto lo usa igual que antes,
    y los dobles de test que devuelven un `str` normal siguen valiendo.
    """
    tokens_entrada: int | None = None
    tokens_salida:  int | None = None


def describir_error(e: Exception) -> str:
    """Tipo y codigo HTTP de un error, para registrarlo. Nunca su mensaje.

    El mensaje lo arma una libreria de terceros y puede llevar la URL completa:
    con `requests`, un `HTTPError` incluye la direccion de la peticion, y el
    2-oct-2026 eso escribia la clave de Gemini en los registros. Ver
    tests/test_claves_fuera_de_los_registros.py.
    """
    codigo = getattr(getattr(e, "response", None), "status_code", None)
    codigo = codigo or getattr(e, "status_code", None)
    return f"{type(e).__name__}" + (f" (HTTP {codigo})" if codigo else "")


class BackendLLM(Protocol):
    """Lo que cualquier backend de la cascada tiene que ofrecer. Nada mas.

    Un `Protocol` no se hereda: cualquier objeto con estos dos miembros vale.

    ═══ SI VAS A ESCRIBIR UN BACKEND NUEVO, LEE ESTO ═══

    La regla: **el sustituto puede prometer MAS, nunca menos.** Quien llama a
    `call_llm` no sabe cual le ha tocado, asi que todos tienen que comportarse
    igual ante la misma llamada.

    Las tres formas de romperlo:

    1. `modelo` es el que RESPONDIO, no el que estaba configurado. Si devuelves
       el configurado, se pierde la unica forma de saber quien escribio el CV.
    2. Si fallan todos, se lanza `RuntimeError`. No devuelvas `None` ni un
       `RespuestaLLM` con el contenido vacio: quien llama no lo comprueba.
    3. No cargues tu dependencia al importar el modulo. El backend apagado no
       puede costar ni un byte, que es justo el motivo de que haya dos.
    """
    nombre: str

    def completar(self, prompt: str) -> RespuestaLLM: ...


class CascadaCasera:
    """Groq, luego Gemini, luego Claude, a pelo con `requests`.

    Sesenta lineas y cero dependencias extra. Mientras el servicio sea pequeño,
    esto gana a cualquier libreria por pura economia.
    """
    nombre = "casera"

    def completar(self, prompt: str) -> RespuestaLLM:
        # ── 1. Groq ──────────────────────────────
        espera = _espera_maxima(30)  # outside the try: an exhausted budget is not "Groq failed"
        try:
            resp = _con_tope_de_reloj(espera, requests.post,
                "https://api.groq.com/openai/v1/chat/completions",
                headers={
                    "Content-Type":  "application/json",
                    "Authorization": f"Bearer {GROQ_API_KEY}",
                },
                json={
                    "model":      GROQ_MODEL,
                    "messages":   [{"role": "user", "content": prompt}],
                    "max_tokens": 4096,
                    "temperature": 0.7,
                },
                timeout=espera,
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            logger.info("LLM: Groq OK (%s)", GROQ_MODEL)
            return RespuestaLLM(content, GROQ_MODEL)
        except Exception as e:
            logger.warning("Groq falló: %s — probando fallbacks", describir_error(e))

        # ── 2. Gemini (fallback) ──────────────────
        if GEMINI_API_KEY:
            espera = _espera_maxima(30)
            try:
                resp = _con_tope_de_reloj(espera, requests.post,
                    f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
                    # En cabecera, nunca en la URL: una URL acaba en los mensajes
                    # de error y de ahi en los registros.
                    headers={"x-goog-api-key": GEMINI_API_KEY},
                    json={"contents": [{"parts": [{"text": prompt}]}]},
                    timeout=espera,
                )
                resp.raise_for_status()
                content = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                logger.info("LLM: Gemini fallback OK (%s)", GEMINI_MODEL)
                return RespuestaLLM(content, GEMINI_MODEL)
            except Exception as e:
                logger.warning("Gemini fallback falló: %s — probando Claude", describir_error(e))

        # ── 3. Claude (fallback) ──────────────────
        if CLAUDE_API_KEY:
            espera = _espera_maxima(30)
            try:
                resp = _con_tope_de_reloj(espera, requests.post,
                    "https://api.anthropic.com/v1/messages",
                    headers={
                        "Content-Type":      "application/json",
                        "x-api-key":         CLAUDE_API_KEY,
                        "anthropic-version": "2023-06-01",
                    },
                    json={
                        "model":      CLAUDE_MODEL,
                        "max_tokens": 4096,
                        "messages":   [{"role": "user", "content": prompt}],
                    },
                    timeout=espera,
                )
                resp.raise_for_status()
                content = resp.json()["content"][0]["text"]
                logger.info("LLM: Claude fallback OK (%s)", CLAUDE_MODEL)
                return RespuestaLLM(content, CLAUDE_MODEL)
            except Exception as e:
                logger.error("Claude fallback falló: %s", describir_error(e))

        raise RuntimeError("Todos los LLMs fallaron. Revisa las API keys y el estado de los servicios.")


# Las variables de este proyecto NO se llaman como las que busca litellm. El caso
# real es Claude: aqui es `CLAUDE_API_KEY` desde el primer dia y litellm busca
# `ANTHROPIC_API_KEY`. Sin este mapeo el ULTIMO eslabon de la cascada esta muerto,
# y eso no se nota hasta el dia que caen los otros dos a la vez. Comprobado con
# llamadas reales el 29-ago-2026: sin mapear, `APIConnectionError`; mapeando,
# Claude contesto en 1,0 s.
NOMBRES_QUE_ESPERA_LITELLM = {"ANTHROPIC_API_KEY": "CLAUDE_API_KEY"}


def _alinear_credenciales_para_litellm() -> None:
    """Publica nuestras claves con el nombre que litellm sabe buscar.

    No pisa lo que ya hubiera en el entorno: si alguien define
    `ANTHROPIC_API_KEY` a mano, manda esa.
    """
    for espera_litellm, la_nuestra in NOMBRES_QUE_ESPERA_LITELLM.items():
        valor = globals().get(la_nuestra) or os.getenv(la_nuestra, "")
        if valor:
            # `setdefault` y no asignacion por indice: si alguien ya la definio a
            # mano, manda la suya. Ademas deja el modulo libre de accesos por
            # corchetes, que es lo que vigila tests/test_modulos_sin_entorno.py.
            os.environ.setdefault(espera_litellm, valor)


class CascadaLiteLLM:
    """La misma cascada, delegada en LiteLLM. APAGADA por defecto.

    Lo que gana frente a la casera: una sola llamada en vez de tres bloques
    escritos a mano, y los nombres de modelo normalizados por una libreria que
    sigue los cambios de los proveedores. El 28-ago-2026 se retiraron TRES
    modelos en un dia; esa es la clase de problema que LiteLLM absorbe.

    Lo que cuesta, medido: +146 MB de disco, +5,96 s de `import` y 207 MB de RAM.
    Por eso el `import` esta DENTRO del metodo. Mientras nadie encienda este
    backend, el proceso no paga nada. Ese contrato lo vigila
    `tests/test_backend_llm.py::test_importar_llm_no_carga_litellm`.
    """
    nombre = "litellm"

    def completar(self, prompt: str) -> RespuestaLLM:
        import litellm  # perezoso A PROPOSITO: ver el docstring de la clase

        _alinear_credenciales_para_litellm()

        # ONE cap for the whole LiteLLM call: its internal fallbacks share it.
        espera = _espera_maxima(30)
        resp = _con_tope_de_reloj(
            espera, litellm.completion,
            model=f"groq/{GROQ_MODEL}",
            messages=[{"role": "user", "content": prompt}],
            fallbacks=[
                f"gemini/{GEMINI_MODEL}",
                f"anthropic/{CLAUDE_MODEL}",
            ],
            max_tokens=4096,
            temperature=0.7,
            timeout=espera,
        )
        # `resp.model` es el que RESPONDIO, que con fallbacks no tiene por que
        # ser el primario. Mantiene el contrato de `RespuestaLLM`.
        return RespuestaLLM(resp.choices[0].message.content, resp.model)


BACKENDS: dict[str, type] = {
    CascadaCasera.nombre:  CascadaCasera,
    CascadaLiteLLM.nombre: CascadaLiteLLM,
}


def backend_activo() -> BackendLLM:
    """El backend que dice `LLM_BACKEND`, o la casera si no dice nada.

    Se lee en cada llamada, no al importar, para que un test pueda cambiarlo y
    para que en Render baste reiniciar el servicio.
    """
    nombre = os.getenv("LLM_BACKEND", CascadaCasera.nombre)
    try:
        return BACKENDS[nombre]()
    except KeyError:
        raise ValueError(
            f"LLM_BACKEND={nombre!r} no existe. Los que hay: "
            f"{', '.join(sorted(BACKENDS))}"
        ) from None


def call_llm(prompt: str) -> RespuestaLLM:
    """Puerta publica de la cascada. Quien llama no sabe que backend hay debajo."""
    return backend_activo().completar(prompt)


# ── Capa CALIDAD: Claude primario para el CV (lo que va a empresas) ──
_anthropic_client = None

# Render serves Flask with gunicorn `--timeout 120`. The SDK default (600 s plus 2 retries)
# let a hung Claude call outlive the worker, so the Groq fallback never ran. 75 s covers a
# full 4096-token CV and leaves room for the fallback inside the 120 s.
TIMEOUT_CALIDAD_S = 75

# ── One total budget for the whole chain (deadline propagation) ──
# Each link had its own timeout and nobody watched the sum: Claude 75 + Groq 30 + Gemini 30
# + Haiku 30 = 165 s, past gunicorn's 120. Now `call_llm_calidad` opens ONE budget and every
# link asks `_espera_maxima` how long it may wait: its own cap or what is left, whichever is
# smaller. The budget lives in a ContextVar, so it reaches the cascade without changing any
# signature, and it is per request: concurrent requests never share it.
# 100 and not 110: gunicorn's clock starts when the request arrives, and the database, the
# quota and the DOCX also run inside those 120 s.
PRESUPUESTO_CALIDAD_S = 100
ESPERA_MINIMA_S = 10         # below this a new provider cannot write a CV: don't even try

_ahora = time.monotonic  # indirection so tests can use a fake clock
_fin_del_plazo: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    "fin_del_plazo", default=None)


class PlazoAgotado(RuntimeError):
    """The chain ran out of budget. A RuntimeError, so the cascade's contract still holds."""


@contextmanager
def plazo_total(segundos: float):
    """Opens a budget. A nested one can only shorten the outer one, never extend it."""
    fin = _ahora() + segundos
    exterior = _fin_del_plazo.get()
    token = _fin_del_plazo.set(fin if exterior is None else min(fin, exterior))
    try:
        yield
    finally:
        _fin_del_plazo.reset(token)


def _espera_maxima(tope_propio: float) -> float:
    """How long the next provider may wait. Outside a budget, its own cap, as before."""
    fin = _fin_del_plazo.get()
    if fin is None:
        return tope_propio
    queda = fin - _ahora()
    if queda < ESPERA_MINIMA_S:
        raise PlazoAgotado(f"Sin tiempo para otro proveedor: quedan {max(queda, 0):.0f} s del presupuesto")
    return min(tope_propio, queda)


# A hard wall-clock cap. `requests` and httpx time each socket operation, not the whole call,
# so a response that drips in can outlive the timeout it was given. Inside a budget, each
# provider call runs in a worker thread and we stop WAITING at `espera`, whatever the socket
# does. The cost, accepted: the abandoned thread lives on until its own socket timeout, and the
# provider may still bill a call that finishes after the cut. Outside a budget: a plain call.
_hilos_llm = ThreadPoolExecutor(max_workers=8, thread_name_prefix="llm-plazo")


def _con_tope_de_reloj(espera: float, funcion, *args, **kwargs):
    if _fin_del_plazo.get() is None:
        return funcion(*args, **kwargs)
    contexto = contextvars.copy_context()  # the worker thread sees the same budget
    futuro = _hilos_llm.submit(contexto.run, funcion, *args, **kwargs)
    try:
        return futuro.result(timeout=espera)
    except FuturoSinRespuesta:
        futuro.cancel()  # only helps if it was still queued; a running call is abandoned
        if _fin_del_plazo.get() - _ahora() < ESPERA_MINIMA_S:
            raise PlazoAgotado(f"El proveedor no respondió y se agotó el presupuesto ({espera:.0f} s)") from None
        raise TimeoutError(f"El proveedor no respondió en {espera:.0f} s") from None


def _cliente_calidad(api_key: str):
    return anthropic.Anthropic(api_key=api_key, timeout=TIMEOUT_CALIDAD_S, max_retries=0)


def get_anthropic_client():
    global _anthropic_client
    if _anthropic_client is None:
        if not CLAUDE_API_KEY:
            raise RuntimeError("CLAUDE_API_KEY no configurada")
        _anthropic_client = _cliente_calidad(CLAUDE_API_KEY)
    return _anthropic_client


def call_claude(prompt: str, model: str, max_tokens: int = 4096, api_key: str | None = None) -> str:
    """Llama a Claude vía SDK oficial. Para CV/carta donde la calidad importa."""
    cliente = get_anthropic_client() if api_key is None else _cliente_calidad(api_key)
    espera = _espera_maxima(TIMEOUT_CALIDAD_S)
    resp = _con_tope_de_reloj(
        espera, cliente.messages.create,
        model=model,
        max_tokens=max_tokens,
        messages=[{"role": "user", "content": prompt}],
        # A request option of the SDK, not an API parameter: ADR-002 still holds.
        timeout=espera,
    )
    texto = TextoConConsumo("".join(b.text for b in resp.content if b.type == "text"))
    uso = getattr(resp, "usage", None)
    texto.tokens_entrada = getattr(uso, "input_tokens", None)
    texto.tokens_salida = getattr(uso, "output_tokens", None)
    return texto


def call_llm_calidad(prompt: str, model: str = CV_MODEL, max_tokens: int = 4096) -> RespuestaLLM:
    """Claude primario; si falla (rate limit, red o sin key) cae a Groq.
    Para el CV y textos que van a una empresa — mejor que Groq, ~$0,02/CV.

    The whole chain, fallbacks included, runs inside ONE budget (`PRESUPUESTO_CALIDAD_S`).
    If it runs out, `PlazoAgotado` instead of gunicorn killing the worker."""
    with plazo_total(PRESUPUESTO_CALIDAD_S):
        return _calidad_dentro_del_plazo(prompt, model, max_tokens)


def _calidad_dentro_del_plazo(prompt: str, model: str, max_tokens: int) -> RespuestaLLM:
    try:
        contenido = call_claude(prompt, model=model, max_tokens=max_tokens)
        logger.info("LLM calidad: Claude OK (%s)", model)
        return RespuestaLLM(
            str(contenido), model,
            getattr(contenido, "tokens_entrada", None),
            getattr(contenido, "tokens_salida", None),
        )
    except (NameError, AttributeError, TypeError, ImportError):
        # Bug NUESTRO, no una caida del proveedor. Degradarlo a Groq lo esconde:
        # el 28-ago-2026 un `import` que falto dejo la capa de calidad muerta y
        # los CVs los escribio el fallback sin que nadie se enterase.
        raise
    except Exception as e:
        logger.warning("Claude falló (%s) — cayendo a Groq", describir_error(e))
        return call_llm(prompt)


# ── Capa EXTRACCION: la del alta, pagada por la duena (ADR-004, enmienda) ──
# El texto de consentimiento y la enmienda nombran SOLO a Anthropic y Groq. Por eso esta
# cadena es propia: Claude y, si cae, Groq. Nunca Gemini y nunca `call_llm`. Una sola
# constante para el tope de salida: la usa la llamada Y la estimacion de coste
# (`extraccion.TOKENS_SALIDA_MAX`), para que no puedan separarse.
TOKENS_SALIDA_EXTRACCION = 1200
TIMEOUT_EXTRACCION_S = 30


def _groq_con_tope(prompt: str, max_tokens: int, api_key: str | None = None) -> RespuestaLLM:
    """Una llamada a Groq con el tope de salida pedido. Compartida por la extraccion y por la
    cadena de las invitadas: el mismo proveedor, el mismo formato, un solo sitio.

    `api_key`: la clave propia de la usuaria; si no se pasa, la general de la duena."""
    resp = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={
            "Content-Type":  "application/json",
            "Authorization": f"Bearer {api_key or GROQ_API_KEY}",
        },
        json={
            "model":       GROQ_MODEL,
            "messages":    [{"role": "user", "content": prompt}],
            "max_tokens":  max_tokens,
            "temperature": 0.7,
        },
        timeout=TIMEOUT_EXTRACCION_S,
    )
    resp.raise_for_status()
    cuerpo = resp.json()
    uso = cuerpo.get("usage") or {}
    return RespuestaLLM(cuerpo["choices"][0]["message"]["content"], GROQ_MODEL,
                        uso.get("prompt_tokens"), uso.get("completion_tokens"))


def _groq_extraccion(prompt: str) -> RespuestaLLM:
    return _groq_con_tope(prompt, TOKENS_SALIDA_EXTRACCION)


def _clave_de_extraccion() -> str:
    # Leida en cada llamada y SOLO de aqui: nunca `CLAUDE_API_KEY`. Es una clave propia, con
    # su propio tope en la consola de Anthropic, para que el gasto del alta quede aislado.
    return os.getenv("ANTHROPIC_CLAVE_ALTA", "").strip()


def clave_de_extraccion_configurada() -> bool:
    return bool(_clave_de_extraccion())


def _claude_extraccion(prompt: str, model: str) -> RespuestaLLM:
    clave = _clave_de_extraccion()
    if not clave:
        raise RuntimeError("ANTHROPIC_CLAVE_ALTA no configurada")
    return _claude_con_tope(prompt, model, clave)


def _claude_con_tope(prompt: str, model: str, clave: str) -> RespuestaLLM:
    # Un solo intento por proveedor y 30 s como mucho: una peticion de la usuaria no espera
    # reintentos (el SDK reintenta por defecto 2 veces) y el coste esta acotado a una llamada.
    cliente = anthropic.Anthropic(api_key=clave, timeout=TIMEOUT_EXTRACCION_S, max_retries=0)
    resp = cliente.messages.create(
        model=model,
        max_tokens=TOKENS_SALIDA_EXTRACCION,
        messages=[{"role": "user", "content": prompt}],
    )
    uso = getattr(resp, "usage", None)
    return RespuestaLLM("".join(b.text for b in resp.content if b.type == "text"), model,
                        getattr(uso, "input_tokens", None), getattr(uso, "output_tokens", None))


def call_llm_extraccion(prompt: str, model: str = CV_MODEL) -> RespuestaLLM:
    """Claude, luego Groq, y NADA mas. Solo para POST /extraccion; el CV y la carta no la usan.

    Si fallan los dos lanza la excepcion de Groq: quien llama cierra la reserva.
    """
    if not clave_de_extraccion_configurada():
        # Fail closed: sin la clave propia del alta no se llama a NINGUN proveedor.
        raise RuntimeError("ANTHROPIC_CLAVE_ALTA no configurada")
    try:
        respuesta = _claude_extraccion(prompt, model)
        logger.info("LLM extraccion: Claude OK (%s)", model)
        return respuesta
    except (NameError, AttributeError, TypeError, ImportError):
        raise  # bug nuestro, no una caida del proveedor: no se esconde tras el fallback
    except Exception as e:
        logger.warning("Extraccion: Claude fallo (%s) — pasando a Groq", describir_error(e))
    respuesta = _groq_extraccion(prompt)
    logger.info("LLM extraccion: Groq OK (%s)", GROQ_MODEL)
    return respuesta




class FalloDeClavePropia(RuntimeError):
    """A run with her own key failed. `motivo` is all it carries: never the key, never the
    provider's message. "clave_invalida" | "limite_de_tu_clave" | "proveedor"."""

    def __init__(self, motivo: str):
        super().__init__(motivo)
        self.motivo = motivo


_MOTIVOS_POR_ESTADO = {401: "clave_invalida", 403: "clave_invalida",
                       402: "limite_de_tu_clave", 429: "limite_de_tu_clave"}


def call_llm_extraccion_con_clave_propia(prompt: str, *, model: str, api_key: str, proveedor: str) -> RespuestaLLM:
    """La extraccion con SU clave (D38): solo su proveedor, un intento, sin fallback.

    Los mismos proveedores que nombra el consentimiento (Anthropic y Groq), con el mismo tope de
    salida y el mismo timeout que la cadena de la duena. Sin clave no se llama a nadie: con
    `api_key` vacio el SDK de Anthropic leeria una del entorno.
    """
    if not api_key or proveedor not in ("anthropic", "groq"):
        raise FalloDeClavePropia("clave_invalida")
    try:
        if proveedor == "groq":
            respuesta = _groq_con_tope(prompt, TOKENS_SALIDA_EXTRACCION, api_key=api_key)
        else:
            respuesta = _claude_con_tope(prompt, model, api_key)
    except (NameError, AttributeError, TypeError, ImportError):
        raise  # bug nuestro, no de su clave
    except Exception as e:
        logger.warning("Extraccion: fallo con clave propia (%s) - sin fallback", describir_error(e))
        estado = getattr(getattr(e, "response", None), "status_code", None) or getattr(e, "status_code", None)
        raise FalloDeClavePropia(_MOTIVOS_POR_ESTADO.get(estado, "proveedor")) from None
    logger.info("LLM extraccion: OK con clave propia (%s)", respuesta.modelo)
    return respuesta


def _groq_con_clave_propia(prompt: str, max_tokens: int, api_key: str | None) -> RespuestaLLM:
    """BYOK con Groq: SOLO su clave, un intento, sin fallback a ninguna clave de la duena."""
    if not api_key:
        raise RuntimeError("La clave propia no es válida o la llamada falló")
    try:
        respuesta = _groq_con_tope(prompt, max_tokens, api_key=api_key)
    except Exception as e:
        logger.warning("Invitada: Groq fallo con clave propia (%s) - sin fallback", describir_error(e))
        # Nunca el texto de la excepcion: la libreria puede traer la clave o la URL.
        raise RuntimeError("La clave propia no es válida o la llamada falló: " + describir_error(e)) from None
    logger.info("LLM invitada: Groq OK con clave propia (%s)", GROQ_MODEL)
    return respuesta


def call_llm_invitada(prompt: str, model: str = CV_MODEL, max_tokens: int = 4096, api_key: str | None = None,
                      proveedor: str = "anthropic") -> RespuestaLLM:
    """Claude, luego Groq, y NADA mas. Para el CV y la carta de las usuarias invitadas.

    `api_key` es la clave propia de la usuaria y `proveedor` dice de quien es ("anthropic" o
    "groq"). Con clave propia no hay fallback a ninguna clave de la duena. Si no se pasa,
    cae en CLAUDE_API_KEY del entorno solo para modo trial o legado.
    """
    if proveedor == "groq":
        return _groq_con_clave_propia(prompt, max_tokens, api_key)
    try:
        contenido = call_claude(prompt, model=model, max_tokens=max_tokens, api_key=api_key)
        logger.info("LLM invitada: Claude OK (%s)", model)
        return RespuestaLLM(
            str(contenido), model,
            getattr(contenido, "tokens_entrada", None),
            getattr(contenido, "tokens_salida", None),
        )
    except (NameError, AttributeError, TypeError, ImportError):
        raise  # bug nuestro, no una caida del proveedor: no se esconde tras el fallback
    except Exception as e:
        if api_key is not None:
            # Clave propia de la usuaria: sin fallback silencioso a Groq (Spec 005).
            logger.warning("Invitada: Claude fallo con clave propia (%s) - sin fallback", describir_error(e))
            raise RuntimeError("La clave propia no es válida o la llamada falló: " + describir_error(e)) from e
        logger.warning("Invitada: Claude fallo (%s) - pasando a Groq", describir_error(e))
    try:
        respuesta = _groq_con_tope(prompt, max_tokens)
    except Exception as e:
        logger.error("Invitada: Groq fallo (%s)", describir_error(e))
        raise RuntimeError("Todos los LLMs fallaron. Revisa las API keys y el estado de los servicios.") from None
    logger.info("LLM invitada: Groq OK (%s)", GROQ_MODEL)
    return respuesta
