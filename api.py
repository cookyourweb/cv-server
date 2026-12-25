from dotenv import load_dotenv
load_dotenv()

"""API FastAPI del cv-server (ADR-001).

Capa HTTP tipada con Pydantic sobre la lógica de negocio de server.
Coexiste con Flask; se migra endpoint por endpoint. Servir con:  uvicorn api:app
"""
import hmac
import logging
import hashlib
import os
from pathlib import Path
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, Security, UploadFile
from fastapi.security import HTTPBearer
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, model_validator

import limite_peticiones
import fuente_datos
import server
import usuarias
import cuota
from server import registrar_invitada
import puntuacion
import notion
import notion_resumen
import rag
import rutas_maquina
import rutas_ofertas
import real_jobs
import base_de_datos
import time
import alta_core
import encaje_core
from repositorio import RepositorioDeUsuaria, PerfilEntrada, ConsentimientoEntrada, InteresEntrada
import base_de_datos
from server import CVError, generar_cv_core, generar_carta_core
from seguridad_prompt import MAX_CONTACTO, MAX_DESCRIPCION, MAX_EMPRESA, MAX_PUESTO

fuente_datos.actual()  # a typo in FUENTE_DATOS stops the start, not the first request (R17)

# strict_content_type=False: read a JSON body even without `Content-Type: application/json`,
# like Flask's request.get_json(force=True). FastAPI 0.132+ rejects it by default (422).
app = FastAPI(title="cv-server API", version="0.1.0", strict_content_type=False)

# Paridad con Flask: CVError -> {"ok": False, "error": ..., **extra} con el status del error.
@app.exception_handler(CVError)
async def _cv_error_handler(request, exc):
    return JSONResponse(status_code=exc.status, content={"ok": False, "error": exc.message, **exc.extra})

# Log de acceso de uvicorn SIN query string (R29b, R38): `/buscar-para-usuaria/progress`
# lleva la clave de maquina en `?token=`. gunicorn no tenia access log; uvicorn si.
class _QuitarQueryString(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        # uvicorn: args = (cliente, metodo, ruta_con_query, version_http, estado)
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            record.args = args[:2] + (args[2].split("?", 1)[0],) + args[3:]
        return True


_acceso = logging.getLogger("uvicorn.access")
_acceso.filters = [f for f in _acceso.filters if f.__class__.__name__ != "_QuitarQueryString"]
_acceso.addFilter(_QuitarQueryString())

# CORS: misma regla que Flask (server.cabeceras_cors), para que pasar de gunicorn a
# uvicorn no cambie nada. Solo las rutas del panel, solo un origen EXACTO de
# CORS_ORIGENES (o la vista previa de Vercel), nunca "*" ni credenciales. Se lee de
# `server` en cada peticion: una sola fuente de verdad. Para desarrollo local hay que
# poner CORS_ORIGENES=http://localhost:4200 (como ya dice el README).
def _aplica_cors(origen: str, ruta: str) -> bool:
    return bool(origen) and server._origen_permitido(origen) and bool(server._RUTAS_CON_CORS.match(ruta))


def _poner_cors(request: Request, respuesta: Response) -> Response:
    """CORS headers for a panel origin. Also used by the request limit, whose 429 is answered
    before this middleware runs: without them the browser hides the 429 from the panel."""
    origen = request.headers.get("origin")
    if _aplica_cors(origen, request.url.path):
        respuesta.headers["Access-Control-Allow-Origin"] = origen
        respuesta.headers["Vary"] = "Origin"
        if request.method == "OPTIONS":
            respuesta.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
            respuesta.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
    return respuesta


@app.middleware("http")
async def _cabeceras_cors(request: Request, call_next):
    if request.method == "OPTIONS" and _aplica_cors(request.headers.get("origin"), request.url.path):
        respuesta = Response(status_code=200)
    else:
        respuesta = await call_next(request)
    return _poner_cors(request, respuesta)


_PORTADA = Path(__file__).parent / "templates" / "inicio.html"


@app.get("/", include_in_schema=False)
def portada():
    """Portada estatica (paridad con Flask `index`): sin cache, para ver los cambios al desplegar."""
    return HTMLResponse(
        _PORTADA.read_text(encoding="utf-8"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


class ClaveApiRequest(BaseModel):
    proveedor: str = "anthropic"
    api_key: str = Field(min_length=10)


class ClaveApiEstado(BaseModel):
    proveedor: str
    configurada: bool
    trial_restante: int

class AjusteDeExtraccion(BaseModel):
    activa: bool

class EncajesRequest(BaseModel):
    ids: list[str] = []

class RagPregunta(BaseModel):
    email: str = Field(min_length=1)
    pregunta: str = Field(min_length=1)
    idioma: str = "es"
class _PorOfertaOPorDatos(BaseModel):
    """`oferta_id` (the store then decides owner and data, D19) or all of e-mail, company and position."""
    oferta_id: str | None = Field(default=None, max_length=64)
    email: str = ""
    empresa: str = Field(default="", max_length=MAX_EMPRESA)
    puesto: str = Field(default="", max_length=MAX_PUESTO)

    @model_validator(mode="after")
    def _completos(self):
        if not self.oferta_id and not (self.email and self.empresa and self.puesto):
            raise ValueError("email, empresa and puesto are required without oferta_id")
        return self


class GenerarCVRequest(_PorOfertaOPorDatos):
    descripcion: str = Field(default="", max_length=MAX_DESCRIPCION)
    idioma: str | None = None  # "en" | "es"


class DescripcionOferta(BaseModel):
    """¿Habia material en la oferta para adaptar el CV? Guardrail de ENTRADA."""
    suficiente: bool
    chars: int
    aviso: str


class GenerarCVResponse(BaseModel):
    ok: bool
    link: str
    modelo_usado: str
    archivo: str
    email: str
    cv_master_usado: bool
    idioma: str
    cv_master_url: str
    # True = el master leido es de otro idioma que el del CV.
    master_traducido: bool = False
    # GUARDRAILS. Van declarados aqui a proposito: `response_model` FILTRA todo campo
    # que no figure en el modelo, asi que un guardrail sin declarar se calcula, se
    # loguea y NUNCA llega a quien llama. Vacio = nada que revisar.
    cifras_no_respaldadas: list[str] = []
    tecnologias_no_respaldadas: list[str] = []
    titular_fuera_de_contrato: list[str] = []
    # Guardrails skipped because the master is in another language (translated mode).
    no_evaluables: list[str] = []
    descripcion_oferta: DescripcionOferta | None = None
    # Tokens que gasto la generacion (ADR-004: lo paga la clave de la usuaria).
    consumo: dict | None = None


def requiere_clave_maquina(x_clave_maquina: str = Header(default="")):
    """Lo mismo que el decorador de server.py (ADR-003): sin la clave, 401. Falla cerrado."""
    clave = server.CLAVE_MAQUINA
    if not clave or not hmac.compare_digest(x_clave_maquina.encode(), clave.encode()):
        raise HTTPException(status_code=401, detail="no autorizado")


def _autorizar_invitada(identidad):
    """Callback de invitacion: usa la BD si esta configurada, si no la lista de config."""
    if not base_de_datos.configurada():
        return identidad.email.strip().lower() in (server.CONFIG_OIDC.invitadas or set())
    try:
        with base_de_datos.transaccion() as conexion:
            uid = usuarias.id_por_emails([identidad.email], conexion)
            if uid is not None:
                return True
            # sin fila en Neon: solo si esta en la lista heredada
            return identidad.email.strip().lower() in (server.CONFIG_OIDC.invitadas or set())
    except Exception:
        return False


# Solo para OpenAPI: hace que Swagger (/docs) muestre el boton "Authorize" y mande
# "Authorization: Bearer <token>". auto_error=False: no valida nada; la regla sigue
# siendo la de `identificar`, que recibe la cabecera cruda (paridad con Flask).
_token_de_google = HTTPBearer(auto_error=False, scheme_name="TokenDeGoogle",
                              description="ID token de Google (el que usa el panel). Caduca en ~1 h.")


def get_current_user(request: Request, _documentado=Security(_token_de_google)):
    """Resuelve la identidad y el usuario_id de Neon a partir del token de Google."""
    authorization = request.headers.get("authorization", "")
    try:
        identidad = server.identificar(authorization, server.CONFIG_OIDC, server.CLAVES,
                                     autorizar=_autorizar_invitada)
    except server.ErrorDeAutenticacion:
        raise HTTPException(status_code=401, detail="no autenticada")
    except (server.NoInvitada, server.ProveedorNoDisponible):
        # Same 401 as before (callers depend on it); only the exception text is no longer exposed.
        raise HTTPException(status_code=401, detail="no autenticada")
    usuario_id = None
    if base_de_datos.configurada():
        try:
            with base_de_datos.transaccion() as conexion:
                usuario_id = usuarias.resolver_o_crear(identidad, conexion=conexion)
        except Exception:
            usuario_id = None
    if usuario_id is None:
        # modo heredado sin BD: None permitido para rutas que no requieren Neon
        pass
    return identidad, usuario_id



@app.get("/clave-api", response_model=ClaveApiEstado)
def estado_clave_api(proveedor: str | None = None, user=Depends(get_current_user)):
    """Without `proveedor`: does she have an own key of ANY provider (Anthropic or Groq)?"""
    if proveedor is not None and proveedor not in {"anthropic", "groq"}:
        raise HTTPException(status_code=422, detail="proveedor no válido")
    identidad, usuario_id = user
    if usuario_id is None:
        raise HTTPException(status_code=401, detail="usuario no registrado en la base de datos")
    from repositorio import RepositorioDeUsuaria, PerfilEntrada, ConsentimientoEntrada, InteresEntrada
    with base_de_datos.transaccion() as conexion:
        repo = RepositorioDeUsuaria(conexion, usuario_id)
        if proveedor is None:
            reciente = repo.proveedor_de_clave_reciente()
            return {
                "proveedor": reciente or "anthropic",
                "configurada": reciente is not None,
                "trial_restante": repo.trial_restante(),
            }
        return {
            "proveedor": proveedor,
            "configurada": repo.tiene_clave_api(proveedor),
            "trial_restante": repo.trial_restante(),
        }


@app.put("/clave-api")
def guardar_clave_api(req: ClaveApiRequest, user=Depends(get_current_user)):
    if req.proveedor not in {"anthropic", "groq"}:
        raise HTTPException(status_code=422, detail="proveedor no válido")
    identidad, usuario_id = user
    if usuario_id is None:
        raise HTTPException(status_code=401, detail="usuario no registrado en la base de datos")
    from repositorio import RepositorioDeUsuaria, PerfilEntrada, ConsentimientoEntrada, InteresEntrada
    with base_de_datos.transaccion() as conexion:
        repo = RepositorioDeUsuaria(conexion, usuario_id)
        try:
            repo.guardar_clave_api(req.proveedor, req.api_key)
        except Exception:
            raise HTTPException(status_code=422, detail="no se pudo guardar la clave")
    return {"configurada": True, "proveedor": req.proveedor}


@app.delete("/clave-api/{proveedor}")
def borrar_clave_api(proveedor: str, user=Depends(get_current_user)):
    if proveedor not in {"anthropic", "groq"}:
        raise HTTPException(status_code=422, detail="proveedor no válido")
    identidad, usuario_id = user
    if usuario_id is None:
        raise HTTPException(status_code=401, detail="usuario no registrado en la base de datos")
    from repositorio import RepositorioDeUsuaria, PerfilEntrada, ConsentimientoEntrada, InteresEntrada
    with base_de_datos.transaccion() as conexion:
        repo = RepositorioDeUsuaria(conexion, usuario_id)
        repo.borrar_clave_api(proveedor)
    return {"ok": True}


class GenerarCartaRequest(_PorOfertaOPorDatos):
    descripcion: str = Field(default="", max_length=MAX_DESCRIPCION)
    idioma: str | None = None
    contacto: str | None = Field(default=None, max_length=MAX_CONTACTO)


class GenerarCartaResponse(BaseModel):
    ok: bool
    carta: str
    modelo_usado: str
    consumo: dict | None = None
    email: str
    cv_master_usado: bool
    master_traducido: bool = False
    avisos: list = []
    no_evaluables: list = []


@app.post("/puntuar-ofertas", dependencies=[Depends(requiere_clave_maquina)])
def puntuar_ofertas():
    """Thin route: scores every exempt user's pending offers (ADR-011)."""
    try:
        return puntuacion.puntuar_ofertas_core()
    except usuarias.BaseDeDatosNoDisponible:
        raise HTTPException(status_code=503, detail="servicio no disponible")
    except Exception as e:
        raise HTTPException(status_code=502, detail="Notion no disponible")



@app.get("/usuarios", dependencies=[Depends(requiere_clave_maquina)])
def usuarios(formato: str = None):
    """Active users of the live store."""
    try:
        return server.listar_usuarias(formato, notion.paginas_usuarios_activos)
    except CVError as e:
        raise HTTPException(status_code=e.status, detail=e.message)
    except Exception as e:
        import logging; logging.getLogger(__name__).warning("usuarios: error %s", type(e).__name__)
        raise HTTPException(status_code=500, detail="servicio no disponible")


class BuscarOfertasRequest(BaseModel):
    perfil: str = ""
    rol: str = ""
    stack: list = []
    salario_min: int = 0
    modalidad: list = []
    ciudad: str = ""
    top_n: int = 5


@app.post("/buscar-ofertas-reales", dependencies=[Depends(requiere_clave_maquina)])
def buscar_ofertas_reales(req: BuscarOfertasRequest):
    try:
        return real_jobs.buscar_ofertas_reales(
            perfil=req.perfil, rol=req.rol, stack=req.stack,
            salario_min=req.salario_min, modalidad=req.modalidad,
            ciudad=req.ciudad, top_n=req.top_n)
    except Exception as e:
        import logging; logging.getLogger(__name__).warning("buscar_ofertas_reales: error %s", type(e).__name__)
        raise HTTPException(status_code=500, detail="servicio no disponible")


class CrearOfertaRequest(BaseModel):
    email: str = ""
    empresa: str = Field(min_length=1)
    puesto: str = Field(min_length=1)
    descripcion: str = ""
    modalidad: str = ""
    ubicacion: str = ""
    salario: str = ""
    tipo_contrato: str = ""
    link: str = ""
    fecha_publicacion: str = ""
    logo_empresa: str = ""
    tags: list = []


@app.post("/crear-oferta", dependencies=[Depends(requiere_clave_maquina)])
def crear_oferta(req: CrearOfertaRequest):
    oferta = req.model_dump()
    if not oferta.get("empresa") or not oferta.get("puesto"):
        raise HTTPException(status_code=400, detail="empresa y puesto son requeridos")
    idioma = server.idioma_de_oferta(oferta["puesto"], oferta.get("descripcion", ""), oferta["empresa"])
    usuario_notion_id = ""
    if req.email:
        u = server.perfil_de(req.email)
        if u:
            usuario_notion_id = u.get("notion_id", "")
    try:
        page = server.crear_oferta_en_notion(oferta, idioma, usuario_notion_id)
    except Exception as e:
        import logging; logging.getLogger(__name__).warning("crear_oferta: error %s", type(e).__name__)
        raise HTTPException(status_code=502, detail="servicio no disponible")
    return {"ok": True, "notion_page_id": page.get("id", ""), "idioma": idioma}


class BuscarParaUsuariaRequest(BaseModel):
    usuario_id: str = Field(min_length=1)
    email: str = ""
    top_n: int = 5


_CAMPOS_DEL_CORREO = ("empresa", "puesto", "link", "salario", "modalidad", "ubicacion", "tipo_contrato")


def _oferta_para_correo(id_oferta: str, oferta: dict, idioma: str) -> dict:
    """What the notification e-mail needs about a new offer (R41)."""
    return {"id": id_oferta, "idioma": idioma, **{k: oferta.get(k, "") for k in _CAMPOS_DEL_CORREO}}


@app.post("/buscar-para-usuaria", dependencies=[Depends(requiere_clave_maquina)])
def buscar_para_usuaria(req: BuscarParaUsuariaRequest):
    if not base_de_datos.configurada():
        raise HTTPException(status_code=503, detail="BD no configurada")
    inicio = time.monotonic()
    usuario_id = req.usuario_id
    email = req.email.strip().lower() if req.email else ""
    try:
        with base_de_datos.motor().begin() as conexion:
            repo = RepositorioDeUsuaria(conexion, usuario_id)
            perfil = repo.obtener_perfil()
    except Exception:
        raise HTTPException(status_code=503, detail="BD no disponible")
    if perfil is None and email:
        try:
            with base_de_datos.motor().begin() as conexion:
                uid_interno = usuarias.id_por_emails([email], conexion)
            if uid_interno and uid_interno != usuario_id:
                usuario_id = uid_interno
                with base_de_datos.motor().begin() as conexion:
                    repo = RepositorioDeUsuaria(conexion, usuario_id)
                    perfil = repo.obtener_perfil()
        except Exception:
            pass
    if perfil is None:
        raise HTTPException(status_code=404, detail="perfil no encontrado")

    # T7: cuota Neon — no procesar si la usuaria agotó su cuota (solo no exentas).
    if not cuota.es_exenta(email or ""):
        estado = cuota.estado_de_usuaria(usuario_id, email or "")
        if estado is not None and estado.get("unidades_restantes", 1) <= 0:
            raise HTTPException(status_code=429, detail="cuota agotada")

    errores = []
    try:
        resultado = real_jobs.buscar_ofertas_reales(perfil=perfil, top_n=req.top_n)
    except Exception as e:
        errores.append("busqueda de ofertas no disponible")
        resultado = {"ok": False, "ofertas": [], "total_encontradas": 0, "total_filtradas": 0}

    duena = {"user_id": usuario_id, "notion_id": ""}
    if email:
        u = server.perfil_de(email)
        if u:
            duena["notion_id"] = u.get("notion_id", "")

    almacen = server.ofertas_de_la_fuente()
    ofertas_creadas = 0
    notion_page_ids = []
    ofertas_nuevas = []
    for oferta in (resultado.get("ofertas") or []):
        try:
            idioma = server.idioma_de_oferta(oferta.get("puesto", ""), oferta.get("descripcion", ""), oferta.get("empresa", ""))
            id_oferta, nueva = almacen.crear_para_usuaria(duena, oferta, idioma)
            if id_oferta:
                oferta[almacen.campo_id] = id_oferta
                if almacen.campo_id == "notion_page_id":
                    notion_page_ids.append(id_oferta)
            if nueva:
                ofertas_creadas += 1
                if id_oferta:
                    ofertas_nuevas.append(_oferta_para_correo(id_oferta, oferta, idioma))
        except Exception as e:
            errores.append(f"{almacen.etiqueta}: {oferta.get('empresa','?')}/{oferta.get('puesto','?')}")

    duracion_ms = int((time.monotonic() - inicio) * 1000)
    return {
        "ok": len(errores) == 0,
        "usuario_id": usuario_id,
        "ofertas_encontradas": resultado.get("total_encontradas", 0),
        "ofertas_creadas": ofertas_creadas,
        "notion_page_ids": notion_page_ids,
        "ofertas_nuevas": ofertas_nuevas,
        "ofertas_descartadas": max(0, resultado.get("total_encontradas", 0) - resultado.get("total_filtradas", 0)),
        "errores": errores,
        "duracion_ms": duracion_ms,
        "ofertas": resultado.get("ofertas", []),
    }


class RegistroRequest(BaseModel):
    email: str = Field(min_length=1)


@app.post("/registro", dependencies=[Depends(requiere_clave_maquina)])
def registro(req: RegistroRequest):
    datos = req.model_dump()
    email = (req.email or "").strip().lower()
    if not email:
        raise HTTPException(status_code=400, detail="email requerido")
    try:
        perfil, creado, disparada = registrar_invitada(email, datos)
    except CVError:
        raise  # the CVError handler answers with its own status
    except Exception:
        raise HTTPException(status_code=500, detail="no se pudo completar el registro")
    if not creado:
        mensaje = ("Ya estabas registrado. Buscando ofertas ahora mismo."
                   if disparada else
                   "Ya estabas registrado. No se pudo lanzar la búsqueda ahora; "
                   "entrarás en el barrido de las 9:00.")
    else:
        mensaje = ("Usuario registrado. Buscando tus primeras ofertas ahora mismo."
                   if disparada else
                   "Usuario registrado. Recibirás ofertas en el barrido de las 9:00.")
    return {"ok": True, "mensaje": mensaje, "email": email, "busqueda_disparada": disparada}


@app.get("/yo")
def yo(user=Depends(get_current_user)):
    """Quien es la usuaria que llama, segun su token de Google."""
    identidad, usuario_id = user
    estado_cuota = server.cuota.estado_de_usuaria(usuario_id, identidad.email)
    body = {"sub": identidad.sub, "email": identidad.email, "nombre": identidad.nombre}
    body.update(server._estado_del_perfil(usuario_id, identidad.email))
    body.update(server._consentimientos_de(usuario_id))
    if estado_cuota is not None:
        body["cuota"] = estado_cuota
    return body


@app.get("/perfil")
def leer_perfil(user=Depends(get_current_user)):
    identidad, usuario_id = user
    if usuario_id is None:
        raise HTTPException(status_code=403, detail="acceso no permitido")
    from repositorio import RepositorioDeUsuaria
    with base_de_datos.transaccion() as conexion:
        repo = RepositorioDeUsuaria(conexion, usuario_id)
        perfil = repo.obtener_perfil()
    if perfil is None:
        raise HTTPException(status_code=404, detail="perfil no encontrado")
    return perfil


@app.put("/perfil")
def guardar_perfil(perfil: PerfilEntrada, user=Depends(get_current_user)):
    identidad, usuario_id = user
    if usuario_id is None:
        raise HTTPException(status_code=403, detail="acceso no permitido")
    from repositorio import RepositorioDeUsuaria
    with base_de_datos.transaccion() as conexion:
        repo = RepositorioDeUsuaria(conexion, usuario_id)
        repo.guardar_perfil(perfil)
        return repo.obtener_perfil()


@app.post("/consentimientos", status_code=201)
def registrar_consentimiento(consentimiento: ConsentimientoEntrada, user=Depends(get_current_user)):
    identidad, usuario_id = user
    if usuario_id is None:
        raise HTTPException(status_code=403, detail="acceso no permitido")
    from repositorio import RepositorioDeUsuaria
    with base_de_datos.transaccion() as conexion:
        repo = RepositorioDeUsuaria(conexion, usuario_id)
        repo.registrar_consentimiento(consentimiento.tipo, consentimiento.version)
    return {"tipo": consentimiento.tipo, "version": consentimiento.version}


@app.delete("/consentimientos/{tipo}", status_code=204)
def revocar_consentimiento(tipo: str, user=Depends(get_current_user)):
    if tipo not in ("almacenar_cv", "enviar_cv_a_ia"):
        raise HTTPException(status_code=422, detail="datos no validos")
    identidad, usuario_id = user
    if usuario_id is None:
        raise HTTPException(status_code=403, detail="acceso no permitido")
    from repositorio import RepositorioDeUsuaria
    with base_de_datos.transaccion() as conexion:
        repo = RepositorioDeUsuaria(conexion, usuario_id)
        repo.revocar_consentimiento(tipo)
    return Response(status_code=204)


@app.post("/interes", status_code=201)
def registrar_interes(interes: InteresEntrada, user=Depends(get_current_user)):
    identidad, usuario_id = user
    if usuario_id is None:
        raise HTTPException(status_code=403, detail="acceso no permitido")
    from repositorio import RepositorioDeUsuaria
    with base_de_datos.transaccion() as conexion:
        repo = RepositorioDeUsuaria(conexion, usuario_id)
        organizacion = repo.registrar_interes(interes.tipo, interes.organizacion)
    return {"tipo": interes.tipo, "organizacion": organizacion}


@app.delete("/cuenta", status_code=204)
def borrar_cuenta(user=Depends(get_current_user)):
    identidad, usuario_id = user
    if usuario_id is None:
        raise HTTPException(status_code=403, detail="acceso no permitido")
    from repositorio import RepositorioDeUsuaria
    with base_de_datos.transaccion() as conexion:
        repo = RepositorioDeUsuaria(conexion, usuario_id)
        ok = repo.borrar_cuenta()
    if not ok:
        raise HTTPException(status_code=404, detail="no encontrado")
    return ""


def _oferta_para_el_panel(oferta: dict) -> dict:
    """Only the fields the panel shows; a link that is not http(s) is dropped."""
    link = str(oferta.get("link") or "")
    if not link.startswith(("https://", "http://")):
        link = ""
    return {
        "puesto": oferta.get("puesto") or "",
        "empresa": oferta.get("empresa") or "",
        "ubicacion": oferta.get("ubicacion") or "",
        "modalidad": oferta.get("modalidad") or "",
        "salario": oferta.get("salario") or "",
        "link": link,
        "score": oferta.get("score"),
        "fuente": oferta.get("source") or "",
    }


@app.get("/buscar-para-usuaria/progress")
async def buscar_para_usuaria_progress(usuario_id: str, email: str = "", top_n: int = 5, token: str = ""):
    """SSE: emite progreso de la búsqueda en tiempo real.

    EventSource no puede enviar cabeceras, así que el token de máquina va en la URL
    (?token=...). Se valida con comparación en tiempo constante (fail-closed).
    """
    import hmac
    clave = server.CLAVE_MAQUINA
    autorizado = bool(clave) and hmac.compare_digest(token.encode(), clave.encode())
    # Opcion B: aceptar tambien un JWT de Google del panel (token en URL por EventSource).
    if not autorizado and token:
        try:
            identidad = server.identificar(f"Bearer {token}", server.CONFIG_OIDC, server.CLAVES)
            # The token says who the caller is: the search runs for the Neon user
            # that owns the token's email, never for the usuario_id in the query
            # (the panel sends its Google sub there). That also rules out IDOR.
            if (identidad.email or "").strip().lower():
                if base_de_datos.configurada():
                    with base_de_datos.transaccion() as conexion:
                        uid = usuarias.id_por_emails([identidad.email], conexion)
                        if uid is not None:
                            usuario_id = str(uid)
                            autorizado = True
                else:
                    # Modo heredado: aceptar si el email del token coincide con el param email.
                    if email and identidad.email.strip().lower() == email.strip().lower():
                        autorizado = True
        except Exception:
            autorizado = False
    if not autorizado:
        raise HTTPException(status_code=401, detail="no autorizado")
    import asyncio, json, threading

    loop = asyncio.get_running_loop()
    queue = asyncio.Queue()

    def enqueue(event):
        loop.call_soon_threadsafe(queue.put_nowait, event)

    def progress_cb(event):
        enqueue(event)

    def worker():
        try:
            import base_de_datos, real_jobs
            from repositorio import RepositorioDeUsuaria
            if not base_de_datos.configurada():
                enqueue({"stage": "error", "detail": "BD no configurada"})
                return
            with base_de_datos.motor().begin() as conexion:
                repo = RepositorioDeUsuaria(conexion, usuario_id)
                perfil = repo.obtener_perfil()
            if perfil is None:
                enqueue({"stage": "error", "detail": "perfil no encontrado"})
                return
            resultado = real_jobs.buscar_ofertas_reales(perfil=perfil, top_n=top_n, progress_cb=progress_cb)
            ofertas = [_oferta_para_el_panel(o) for o in resultado.get("ofertas", [])]
            enqueue({"stage": "done", "summary": {"ok": resultado.get("ok"), "creadas": len(ofertas), "ofertas": ofertas}})
        except Exception as e:
            enqueue({"stage": "error", "detail": "error interno"})
        finally:
            enqueue(None)

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()

    async def event_stream():
        while True:
            event = await queue.get()
            if event is None:
                break
            yield f"data: {json.dumps(event)}\n\n"
            await asyncio.sleep(0)

    return StreamingResponse(event_stream(), media_type="text/event-stream")

@app.get("/health")
def health():
    return {
        "ok": True,
        "status": "ok",
        "version": "v2.4",
        "modelos": {
            "cv": server.CV_MODEL,
            "carta": server.CARTA_MODEL,
            "fallback": server.GROQ_MODEL,
        },
        "fallbacks": {
            "gemini": bool(server.GEMINI_API_KEY),
            "claude": bool(server.CLAUDE_API_KEY),
        },
        "fuente_datos": fuente_datos.actual(),
        "deploy": {
            "branch": os.environ.get("RENDER_GIT_BRANCH", "local"),
            "commit": (os.environ.get("RENDER_GIT_COMMIT", "") or "")[:7],
        },
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.post("/cv-master/check", dependencies=[Depends(requiere_clave_maquina)])
async def cv_master_check(request: Request):
    """Diagnóstico del CV maestro (port de server.py /cv-master/check)."""
    import checker

    datos = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    texto = datos.get("markdown") or datos.get("texto") or datos.get("text") or ""
    if not texto.strip():
        raise HTTPException(status_code=400, detail="Texto vacío")

    normalizado = checker.normalizar_cv(texto)
    claims = checker.detectar_claims_sin_metrica(texto)
    skills = checker.detectar_skills_sin_evidencia(texto)
    gaps = checker.detectar_gaps_temporales(texto)
    secciones_faltantes = checker.detectar_secciones_recuperables(normalizado)

    findings = []
    for claim in claims:
        findings.append({"type": "needs-evidence", "message": "Claim sin métrica ni evidencia.", "evidence": claim})
    for skill in skills:
        findings.append({"type": "unsupported-skill", "message": "Skill declarada sin evidencia en experiencia.", "evidence": skill})
    for gap in gaps:
        findings.append({"type": "gap", "message": "Gap temporal detectado.", "evidence": gap})
    for seccion in secciones_faltantes:
        findings.append({"type": "missing-section", "message": "Sección recomendada ausente.", "evidence": seccion})

    if not normalizado["secciones_presentes"]:
        status = checker.Status.INSUFFICIENT_CONTENT.value
    elif findings:
        status = checker.Status.WARNING.value
    else:
        status = checker.Status.OK.value

    proposals = [{"type": "section", "message": f"Añadir o completar la sección `{s}`.", "section": s} for s in secciones_faltantes]

    hash_cv = hashlib.sha256(normalizado["texto_normalizado"].encode("utf-8")).hexdigest()
    persistido = checker.persistir_analisis(hash_cv, {
        "status": status, "findings": findings, "proposals": proposals,
        "hash_cv": hash_cv, "version_label": datos.get("version_label"),
    })

    return {"ok": True, "analisis": persistido}


@app.post("/generar-cv", response_model=GenerarCVResponse, dependencies=[Depends(requiere_clave_maquina)])
def generar_cv(req: GenerarCVRequest):
    """Ruta FastAPI: contrato Pydantic + delega en generar_cv_core (ADR-001)."""
    try:
        server.exigir_oferta_id(req.oferta_id)
        result = generar_cv_core(
            oferta_id=req.oferta_id or "",
            email=req.email,
            empresa=req.empresa,
            puesto=req.puesto,
            descripcion=req.descripcion,
            idioma_in=(req.idioma or ""),
        )
    except CVError as e:
        return JSONResponse(status_code=e.status, content={"ok": False, "error": e.message, **e.extra})
    return result


@app.post("/generar-carta", response_model=GenerarCartaResponse, dependencies=[Depends(requiere_clave_maquina)])
def generar_carta(req: GenerarCartaRequest):
    """Ruta FastAPI: delega en generar_carta_core (ADR-001)."""
    try:
        server.exigir_oferta_id(req.oferta_id)
        result = generar_carta_core(
            oferta_id=req.oferta_id or "",
            email=req.email,
            empresa=req.empresa,
            puesto=req.puesto,
            descripcion=req.descripcion,
            idioma_in=(req.idioma or "").strip().lower(),
            contacto=(req.contacto or "").strip(),
        )
    except CVError as e:
        return JSONResponse(status_code=e.status, content={"ok": False, "error": e.message, **e.extra})
    return result


@app.get("/resumen-pendientes", dependencies=[Depends(requiere_clave_maquina)])
def resumen_pendientes(email: str | None = None):
    """Resumen operativo (solo lectura) de las ofertas en estado 'Pendiente' del almacen activo.

    Devuelve Markdown legible + total + número de incompletas. No modifica nada. Con Postgres es
    de UNA usuaria: `email`, obligatorio en cuanto hay mas de una cuenta.
    """
    import logging
    log = logging.getLogger(__name__)
    try:
        ofertas = fuente_datos.fuente().ofertas.pendientes(email)
    except CVError as e:
        raise HTTPException(status_code=e.status, detail=e.message)
    except usuarias.BaseDeDatosNoDisponible:
        raise HTTPException(status_code=503, detail="servicio no disponible")
    except Exception as e:
        log.warning("resumen_pendientes: Notion falló: %s", type(e).__name__)
        raise HTTPException(status_code=502, detail="No se pudo leer Notion")
    markdown = notion_resumen.resumen_pendientes_markdown(ofertas)
    incompletas = sum(1 for o in ofertas if notion_resumen.es_incompleta(o))
    return {"ok": True, "markdown": markdown, "total": len(ofertas), "incompletas": incompletas}


@app.post("/rag/preguntar")
def rag_preguntar(req: RagPregunta, user=Depends(get_current_user)):
    """RAG con citas sobre el CV master, solo para la duena. Las reglas: rag.preguntar_de_duena."""
    identidad, _ = user
    try:
        return rag.preguntar_de_duena(identidad, req.pregunta, req.idioma, req.email,
                                      server.perfil_de, server._resolver_master)
    except CVError as e:
        raise HTTPException(status_code=e.status, detail=e.message)


@app.post("/extraccion")
def extraer_perfil(user=Depends(get_current_user)):
    """Extracción owner-paid del perfil. Delega en alta_core (body ignorado)."""
    _identidad, usuario_id = user
    return alta_core.extraer_perfil_core(usuario_id)


@app.post("/cv", status_code=201)
def subir_cv(archivo: UploadFile = File(...), user=Depends(get_current_user)):
    """Sube y cifra un CV. Delega en alta_core (consentimiento antes de parsear)."""
    identidad, usuario_id = user
    # Tope a nivel de framework (3 MB) antes de leer completo (REQ: LIMITE_BYTES=2 MB lógico).
    LIMITE_FRAMEWORK = 3 * 1024 * 1024
    contenido = archivo.file.read(LIMITE_FRAMEWORK + 1)
    if len(contenido) > LIMITE_FRAMEWORK:
        raise HTTPException(status_code=413, detail="archivo demasiado grande")
    return alta_core.subir_cv_core(usuario_id, contenido)


@app.get("/ofertas/{oferta_id}/encaje")
def encaje_de_oferta(oferta_id: str, user=Depends(get_current_user)):
    identidad, usuario_id = user
    return encaje_core.encaje_de_oferta_core(usuario_id, identidad.email, oferta_id)


@app.post("/encajes")
def encajes_batch(req: EncajesRequest, user=Depends(get_current_user)):
    identidad, usuario_id = user
    return encaje_core.encajes_batch_core(usuario_id, identidad.email, req.ids)


@app.get("/cv")
def listar_cvs(user=Depends(get_current_user)):
    """Lista los CVs guardados (solo metadatos). Delega en alta_core."""
    _identidad, usuario_id = user
    return alta_core.listar_cvs_core(usuario_id)


@app.delete("/cv/{idioma}", status_code=204)
def borrar_cv(idioma: str, user=Depends(get_current_user)):
    """Borra el CV del idioma indicado. Delega en alta_core."""
    _identidad, usuario_id = user
    alta_core.borrar_cv_core(usuario_id, idioma)
    return None


@app.put("/ajustes/extraccion", dependencies=[Depends(requiere_clave_maquina)])
def fijar_extraccion(req: AjusteDeExtraccion):
    """Kill switch del gasto de extracción (solo machine key). Delega en alta_core."""
    return alta_core.fijar_extraccion_core(req.activa)



# Panel read API (F1-8a).
rutas_ofertas.registrar(app, get_current_user)
# Machine API for n8n (F1-6a).
rutas_maquina.registrar(app, requiere_clave_maquina)


# --- MCP remoto con OAuth propio (cambio mcp-remoto-oauth). Apagado salvo MCP_REMOTO_ACTIVO=1. Va AL FINAL:
# la sub-app se monta en "/" y asi las rutas de arriba siempre ganan.
async def _sin_dcr(client_id: str):
    return None  # con el registro dinamico apagado no hay clientes dinamicos: ni se toca la base


def montar_mcp(destino=None, entorno=None) -> bool:
    from functools import partial
    from autenticacion import verificar_token
    from mcp_remoto import montaje
    from mcp_remoto.cimd import DescargadorCIMD
    from mcp_remoto.clientes import BuscadorClientes, leer_dcr_de_bd
    from mcp_remoto.config import ConfiguracionMCP

    entorno_real = os.environ if entorno is None else entorno
    dcr_activo = ConfiguracionMCP.desde_entorno(entorno_real).dcr_activo
    buscador = BuscadorClientes(
        descargador=DescargadorCIMD(), entorno=entorno_real,
        leer_dcr=leer_dcr_de_bd(base_de_datos.motor) if dcr_activo else _sin_dcr)
    def servicios_reales():  # fabrica: ejecutor, hilos y limites solo existen si de verdad se monta
        from mcp_remoto import servicios
        return servicios.construir_servicios(base_de_datos.motor, entorno_real)

    return montaje.montar(
        app if destino is None else destino, entorno=entorno, motor=base_de_datos.motor,
        buscar_cliente=buscador.buscar, autorizar=_autorizar_invitada,
        resolver_usuario=usuarias.resolver_o_crear,
        verificar=partial(verificar_token, config=server.CONFIG_OIDC, claves=server.CLAVES),
        google_client_id=server.CONFIG_OIDC.audiencia, servicios=servicios_reales)


montar_mcp()



# Request limit and security headers: same rules as Flask (server.limitar_peticiones and
# server.cabeceras_de_seguridad), from the same module. Registered LAST on purpose: in
# Starlette the last middleware is the outermost, so a 429 never reaches the routes and every
# response, CORS preflights and 429s included, gets the security headers.
@app.middleware("http")
async def _limite_y_cabeceras_de_seguridad(request: Request, call_next):
    espera = None
    if request.method != "OPTIONS":
        espera = limite_peticiones.esperar_antes_de(
            request.url.path,
            limite_peticiones.ip_del_cliente(request.headers, request.client.host if request.client else None),
            server.clave_maquina_valida(request.headers.get("x-clave-maquina", "")),
        )
    if espera is not None:
        respuesta = _poner_cors(request, JSONResponse(
            {"ok": False, "error": limite_peticiones.MENSAJE_429},
            status_code=429, headers={"Retry-After": str(espera)}))
    else:
        respuesta = await call_next(request)
    tipo = (respuesta.headers.get("content-type") or "").split(";")[0]
    for nombre, valor in limite_peticiones.cabeceras_de_seguridad(tipo).items():
        respuesta.headers.setdefault(nombre, valor)
    return respuesta
