"""Acceso a Notion: usuarios y ofertas.

Las dos bases que usa el sistema. Lee sus credenciales del entorno igual que el
servidor, asi que no importa nada de `server`.

Extraido de `server.py` el 28-ago-2026.
"""
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

logger = logging.getLogger(__name__)

NOTION_TOKEN = os.getenv("NOTION_TOKEN", "")
NOTION_DB_USUARIOS = os.getenv("NOTION_DB_USUARIOS", "")
NOTION_DB_OFERTAS = os.getenv("NOTION_DB_OFERTAS", "")
# Users database has several data sources: every Users call goes through this one.
NOTION_DS_USUARIOS = os.getenv("NOTION_DS_USUARIOS", "")

VERSION_NOTION = "2022-06-28"          # Ofertas, pages
VERSION_NOTION_DATA_SOURCES = "2025-09-03"  # Users (data sources API)


def notion_headers(version: str = VERSION_NOTION):
    return {
        "Authorization":  f"Bearer {NOTION_TOKEN}",
        "Notion-Version": version,
        "Content-Type":   "application/json",
    }


class DataSourceUsuariosError(requests.RequestException):
    """The Users data source could not be determined (fail closed, never guess)."""


_ds_resuelto: dict = {}


def ds_usuarios() -> str:
    """Id of the Users data source.

    Uses NOTION_DS_USUARIOS when set. Otherwise it is resolved once from the database
    (`data_sources`): the one named "Users", or the only one. Anything else raises
    DataSourceUsuariosError. Only successful resolutions are cached.
    """
    if NOTION_DS_USUARIOS:
        return NOTION_DS_USUARIOS
    if not NOTION_DB_USUARIOS:
        raise DataSourceUsuariosError("NOTION_DB_USUARIOS no configurada")
    if _ds_resuelto.get(NOTION_DB_USUARIOS):
        return _ds_resuelto[NOTION_DB_USUARIOS]
    try:
        resp = requests.get(
            f"https://api.notion.com/v1/databases/{NOTION_DB_USUARIOS}",
            headers=notion_headers(VERSION_NOTION_DATA_SOURCES), timeout=15,
        )
        if resp.status_code != 200:
            raise DataSourceUsuariosError(f"HTTP {resp.status_code} resolving Users data source")
        fuentes = resp.json().get("data_sources") or []
    except DataSourceUsuariosError:
        raise
    except (requests.RequestException, ValueError) as e:
        raise DataSourceUsuariosError(f"cannot resolve Users data source: {type(e).__name__}") from e
    por_nombre = [f for f in fuentes if (f.get("name") or "").strip() == "Users"]
    if len(por_nombre) == 1:
        elegida = por_nombre[0]
    elif len(fuentes) == 1 and not por_nombre:
        elegida = fuentes[0]
    else:
        raise DataSourceUsuariosError(
            f"cannot pick the Users data source ({len(fuentes)} found); set NOTION_DS_USUARIOS")
    if not elegida.get("id"):
        raise DataSourceUsuariosError("Users data source has no id; set NOTION_DS_USUARIOS")
    _ds_resuelto[NOTION_DB_USUARIOS] = elegida["id"]
    return elegida["id"]


# Campo de Notion (Users) con las direcciones ADICIONALES por las que entran ofertas
# del mismo usuario. `Email` sigue siendo la principal.
#
# El nombre lo escribe una persona en Notion, asi que se aceptan las variantes
# razonables (singular/plural, mayusculas). Exigir coincidencia exacta produce el
# peor fallo posible: el campo existe, el codigo no lo ve y NO hay error — el
# usuario simplemente se queda sin alias. Paso el 28jul2026 con "Email Alias".
CAMPO_EMAILS_ALIAS = os.getenv("CAMPO_EMAILS_ALIAS", "Emails alias")
_ALIAS_ACEPTADOS = {"emails alias", "email alias", "emails_alias", "email_alias",
                    "emails alternativos", "email alternativo"}


def _es_campo_de_alias(nombre: str) -> bool:
    return nombre.strip().lower() in _ALIAS_ACEPTADOS or nombre == CAMPO_EMAILS_ALIAS


def campos_alias_candidatos() -> list:
    """Nombres con los que INTENTAR la consulta a Notion, en orden.

    Tolerar el nombre al LEER no sirve de nada si al PREGUNTAR se usa uno solo:
    Notion filtra por nombre exacto y devuelve 400 si no existe. Paso el 28jul2026
    con 'Email alias' (la propiedad) frente a 'Emails alias' (lo que se consultaba):
    la busqueda por alias nunca encontraba nada y no habia error visible.
    """
    orden = [CAMPO_EMAILS_ALIAS, "Email alias", "Emails alias",
             "Emails alternativos", "Email alternativo"]
    vistos, out = set(), []
    for n in orden:
        if n.lower() not in vistos:
            vistos.add(n.lower()); out.append(n)
    return out

# --- Caches (per process, in memory) -------------------------------------------
# The Usuarios schema rarely changes, so it is read once per hour. The per-email
# result is kept for a minute: enough for the two GET /yo calls of one sign-in to hit
# Notion once, short enough that an edit in Notion shows up almost immediately.
TTL_ESQUEMA = 3600.0
TTL_USUARIO = 60.0

_candado = threading.Lock()
_esquema_alias: dict = {}      # {"campos": [...], "hasta": monotonic deadline}
_campos_ausentes: set = set()  # alias properties Notion answered 400 "not found" for
_usuarios_cache: dict = {}     # email -> (monotonic deadline, profile or None)


def reiniciar_caches() -> None:
    """Empty every cache. Used by tests."""
    with _candado:
        _esquema_alias.clear()
        _campos_ausentes.clear()
        _usuarios_cache.clear()
        _ds_resuelto.clear()


def _campos_alias_existentes() -> list:
    """Alias properties to query: the ones the database really has.

    Reads the schema once (GET /v1/data_sources/{id}) and keeps the properties that
    look like an alias field. If the schema cannot be read (network, permissions) it
    falls back to the candidate names minus the ones already known to be missing,
    and the failure is NOT cached so the next call tries again.
    """
    ahora = time.monotonic()
    with _candado:
        if _esquema_alias and _esquema_alias["hasta"] > ahora:
            return list(_esquema_alias["campos"])
    try:
        resp = requests.get(
            f"https://api.notion.com/v1/data_sources/{ds_usuarios()}",
            headers=notion_headers(VERSION_NOTION_DATA_SOURCES), timeout=15,
        )
        if resp.status_code != 200:
            raise ValueError(f"HTTP {resp.status_code}")
        nombres = list((resp.json().get("properties") or {}).keys())
    except (requests.RequestException, ValueError) as e:
        logger.warning("Notion schema read failed, using candidate alias names: %s",
                       type(e).__name__)
        with _candado:
            return [c for c in campos_alias_candidatos() if c not in _campos_ausentes]
    campos = [n for n in nombres if _es_campo_de_alias(n)]
    # Configured name first, so the order stays predictable.
    campos.sort(key=lambda n: n != CAMPO_EMAILS_ALIAS)
    with _candado:
        _esquema_alias.update({"campos": campos, "hasta": ahora + TTL_ESQUEMA})
    return list(campos)


_SEPARADORES_EMAIL = re.compile(r"[,;\n\r]+")
_ES_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def emails_de_usuario(props: dict) -> set:
    """Todas las direcciones por las que se puede identificar a un usuario.

    Una persona con dos buzones es UN usuario con dos emails, no dos usuarios: dos
    registros derivan (masters distintos, campos a medias) y el CV sale distinto
    segun por donde entre la oferta. Caso real, 28jul2026: ver ADR-003.
    """
    emails = set()
    principal = (props.get("Email", {}) or {}).get("email") or ""
    if principal.strip():
        emails.add(principal.strip().lower())

    crudo = ""
    for nombre, campo in props.items():
        if _es_campo_de_alias(nombre):
            crudo += "".join(t.get("plain_text", "") for t in ((campo or {}).get("rich_text") or []))
            crudo += ","
    for trozo in _SEPARADORES_EMAIL.split(crudo):
        t = trozo.strip().lower()
        if t and _ES_EMAIL.match(t):
            emails.add(t)
    return emails


def usuario_tiene_email(props: dict, email: str) -> bool:
    """¿Este usuario responde a esta direccion? Comparacion EXACTA.

    Importa que sea exacta: el filtro `contains` de Notion es de subcadena, asi que
    'vero@gmail.com' casa con 'notvero@gmail.com'. Sin esta verificacion final un
    usuario podria recibir el CV de otro.
    """
    return (email or "").strip().lower() in emails_de_usuario(props)


def _consultar_usuario_ok(filtro: dict, email: str, verificar: bool) -> tuple:
    """Una consulta a Users. Devuelve (pagina o None, ok).

    `ok` is False when the call failed (network, HTTP error) so the caller can avoid
    caching a result that should be retried. A 400 "property not found" is a
    permanent answer: the property is remembered, logged once, and counts as ok.
    """
    campo = filtro.get("property")
    with _candado:
        if campo in _campos_ausentes:
            return None, True
    try:
        resp = requests.post(
            f"https://api.notion.com/v1/data_sources/{ds_usuarios()}/query",
            headers=notion_headers(VERSION_NOTION_DATA_SOURCES),
            json={"filter": filtro, "page_size": 5 if verificar else 1},
            timeout=15,
        )
    except requests.RequestException as e:
        logger.warning("Notion query fallo (%s): %s", campo, e)
        return None, False
    if resp.status_code == 400 and "Could not find property" in (resp.text or ""):
        with _candado:
            nuevo = campo not in _campos_ausentes
            _campos_ausentes.add(campo)
        if nuevo:
            logger.warning("Notion property %r does not exist in Usuarios; "
                           "it will not be queried again in this process", campo)
        return None, True
    if resp.status_code != 200:
        logger.warning("Notion query error %s (%s): %s",
                       resp.status_code, campo, resp.text[:200])
        return None, False
    for page in resp.json().get("results", []):
        if not verificar or usuario_atiende(page.get("properties", {}), email):
            return page, True
    return None, True


def _consultar_usuario(filtro: dict, email: str, verificar: bool) -> dict | None:
    return _consultar_usuario_ok(filtro, email, verificar)[0]


def usuario_atiende(props: dict, email: str) -> bool:
    """¿Este registro atiende esta direccion? Exige que este ACTIVO.

    Desactivar un registro tiene que significar "ya no atiende a nadie". Sin esto,
    un duplicado desactivado seguia ganando: la busqueda mira primero el `Email`
    exacto, lo encontraba ahi, y nunca llegaba al alias del registro bueno. Costo
    un CV generado con la identidad equivocada el 28jul2026 (ver ADR-003).

    Sin columna `Activo` se asume activo, para no romper bases que no la tengan.
    """
    activo = props.get("Activo", {}).get("checkbox", True) if "Activo" in props else True
    return bool(activo) and usuario_tiene_email(props, email)


def buscar_usuario_por_email(email: str) -> dict | None:
    """Consulta Notion por email (principal o alias). Devuelve el perfil o None.

    The result (found or not found) is cached for `TTL_USUARIO` seconds. Failed
    calls are never cached.
    """
    if not NOTION_DB_USUARIOS:
        return None
    clave = (email or "").strip().lower()
    with _candado:
        hit = _usuarios_cache.get(clave)
        if hit and hit[0] > time.monotonic():
            return hit[1]
    perfil, ok = _buscar_usuario_sin_cache(email)
    if ok:
        with _candado:
            _usuarios_cache[clave] = (time.monotonic() + TTL_USUARIO, perfil)
    return perfil


def _buscar_usuario_sin_cache(email: str) -> tuple:
    """(perfil o None, ok). ok=False si alguna consulta fallo y no se debe cachear."""
    # verificar=True tambien en la pasada por Email exacto: hay que comprobar que el
    # registro este ACTIVO, cosa que el filtro de Notion no hace.
    page, ok = _consultar_usuario_ok(
        {"property": "Email", "email": {"equals": email}}, email, verificar=True
    )
    if page is None:
        # Segunda pasada por los alias. `contains` es de subcadena, de ahi el
        # verificar=True: se confirma la coincidencia exacta en Python.
        for campo in _campos_alias_existentes():
            page, ok_alias = _consultar_usuario_ok(
                {"property": campo, "rich_text": {"contains": email}},
                email, verificar=True,
            )
            ok = ok and ok_alias
            if page is not None:
                break
    if page is None:
        return None, ok
    return _perfil_de_pagina(page), True


_OPCION_DE_MODALIDAD = re.compile(r"(remoto|h[ií]brido|presencial)(?:\s+(.+))?", re.IGNORECASE)
_CIUDADES_ABREVIADAS = {"bcn": "Barcelona"}  # the search compares the full city name


def separar_modalidad(opciones: list) -> tuple[list, list, list]:
    """(modalities, hybrid cities, options not fully understood) of the «Modalidad» options, which
    may carry a city («Híbrido BCN»). Nothing holds an on-site city, nor a remote region."""
    modalidades, ciudades, sin_reconocer = {}, {}, []
    for opcion in opciones:
        partes = _OPCION_DE_MODALIDAD.fullmatch(opcion.strip())
        modalidad = partes[1].capitalize().replace("í", "i") if partes else None
        ciudad = (partes[2] or "").strip() if partes else ""
        if not modalidad or (modalidad == "Remoto" and ciudad):
            sin_reconocer.append(opcion)
            continue
        modalidades[modalidad] = None
        if ciudad and modalidad == "Hibrido":
            ciudades[_CIUDADES_ABREVIADAS.get(ciudad.lower(), ciudad)] = None
        elif ciudad:
            sin_reconocer.append(opcion)
    return list(modalidades), list(ciudades), sin_reconocer


def _opciones_de_modalidad(page: dict) -> list:
    return [m["name"] for m in page.get("properties", {}).get("Modalidad", {}).get("multi_select", [])]


def _perfil_de_pagina(page: dict) -> dict:
    p = page.get("properties", {})
    modalidad, ciudades_hibrido, _ = separar_modalidad(_opciones_de_modalidad(page))
    return {
        "notion_id":          page.get("id", ""),
        "nombre":             (p.get("Name", {}).get("title") or [{}])[0].get("plain_text", ""),
        "email":              p.get("Email", {}).get("email", ""),
        "email_cv":           (p.get("Email CV", {}).get("email", "")
                               or (p.get("Email CV", {}).get("rich_text") or [{}])[0].get("plain_text", "")),
        "activo":             p.get("Activo", {}).get("checkbox", False),
        "perfil":             (p.get("Perfil", {}).get("rich_text") or [{}])[0].get("plain_text", ""),
        "rol":                (p.get("Rol objetivo", {}).get("rich_text") or [{}])[0].get("plain_text", ""),
        "stack":              [s["name"] for s in p.get("Stack", {}).get("multi_select", [])],
        "salario_min":        p.get("Salario min", {}).get("number", 0) or 0,
        "modalidad":          modalidad,
        "ciudades_hibrido":   ciudades_hibrido,
        "ciudad":             (p.get("Ciudad", {}).get("rich_text") or [{}])[0].get("plain_text", ""),
        "telefono":           (p.get("Teléfono", {}).get("rich_text") or [{}])[0].get("plain_text", ""),
        "linkedin":           p.get("LinkedIn", {}).get("url", "") or "",
        "cv_master_url":      p.get("CV Master URL", {}).get("url", "") or "",
        "cv_master_url_es":   p.get("CV Master URL ES", {}).get("url", "") or "",
        "cv_master_file_id":  (p.get("cv_master_file_id", {}).get("rich_text") or [{}])[0].get("plain_text", ""),
    }


def buscar_oferta_en_notion(empresa: str, puesto: str) -> dict | None:
    """Busca una oferta en la DB de Ofertas por Empresa + Puesto.

    Sirve para recuperar datos que n8n guardó en Notion al crear la oferta
    pero que no llegan en el body de /generar-cv o /generar-carta (sobre todo
    la Descripción, clave para detectar el idioma). Devuelve dict o None.
    """
    if not NOTION_DB_OFERTAS or not empresa or not puesto:
        return None
    try:
        resp = requests.post(
            f"https://api.notion.com/v1/databases/{NOTION_DB_OFERTAS}/query",
            headers=notion_headers(),
            json={"filter": {"and": [
                {"property": "Empresa", "title": {"equals": empresa}},
                {"property": "Puesto", "rich_text": {"equals": puesto}},
            ]}, "page_size": 1},
            timeout=15,
        )
    except requests.RequestException as e:
        logger.warning("Notion query oferta falló: %s", e)
        return None
    if resp.status_code != 200:
        logger.warning("Notion query oferta error %s: %s", resp.status_code, resp.text[:200])
        return None
    results = resp.json().get("results", [])
    if not results:
        return None
    p = results[0].get("properties", {})
    return {
        "descripcion":     (p.get("Descripción", {}).get("rich_text") or [{}])[0].get("plain_text", ""),
        "nombre_contacto": (p.get("Nombre Contacto", {}).get("rich_text") or [{}])[0].get("plain_text", ""),
        "idioma":          (p.get("Idioma", {}).get("select") or {}).get("name", ""),
    }


def guardar_link_cv_en_notion(empresa: str, puesto: str, link_drive: str,
                              nombre_archivo: str) -> bool:
    """Escribe el enlace del CV en la ficha de la oferta, aqui y ahora.

    Nace el 30jul2026. Hasta hoy este enlace lo escribia n8n DESPUES de recibir
    la respuesta de /generar-cv, en una rama paralela a la del email. El nodo que
    llama aqui tiene timeout de 120s: con Sonnet la generacion se pasa de ahi,
    n8n aborta, y este servidor termina y sube el DOCX a Drive igualmente. El
    resultado es un CV huerfano — existe en Drive, y ni la ficha ni Veronica se
    enteran. Paso tres veces el mismo dia (tres empresas distintas).

    El enlace se escribe donde se sube el fichero para que la invariante sea
    cierta por construccion: si el CV existe, el enlace existe. Lo que haga n8n
    despues deja de importar para esto.

    Best-effort a proposito: si Notion falla, se loguea y se sigue. Un CV
    generado no se tira por no haber podido anotarlo.
    """
    if not NOTION_DB_OFERTAS or not empresa or not puesto or not link_drive:
        return False
    try:
        resp = requests.post(
            f"https://api.notion.com/v1/databases/{NOTION_DB_OFERTAS}/query",
            headers=notion_headers(),
            json={"filter": {"and": [
                {"property": "Empresa", "title": {"equals": empresa}},
                {"property": "Puesto", "rich_text": {"equals": puesto}},
            ]}, "page_size": 1},
            timeout=15,
        )
        if resp.status_code != 200:
            logger.warning("Notion: query oferta error %s", resp.status_code)
            return False
        results = resp.json().get("results", [])
        if not results:
            logger.warning("Notion: no se encontro la oferta para anotar el CV")
            return False

        return anotar_cv_en_pagina(results[0]["id"], link_drive, nombre_archivo)
    except requests.RequestException as e:
        logger.warning("Notion: no se pudo anotar el enlace del CV: %s", e)
        return False


def anotar_cv_en_pagina(page_id: str, link_drive: str, nombre_archivo: str) -> bool:
    """Write the CV link on that offer page. Best effort: False if Notion does not take it."""
    try:
        patch = requests.patch(
            f"https://api.notion.com/v1/pages/{page_id}",
            headers=notion_headers(),
            json={"properties": {
                "Link CV Drive": {"url": link_drive},
                "CV usado": {"rich_text": [{"text": {"content": nombre_archivo[:2000]}}]},
            }},
            timeout=15,
        )
    except requests.RequestException as e:
        logger.warning("Notion: no se pudo anotar el enlace del CV: %s", type(e).__name__)
        return False
    if patch.status_code != 200:
        logger.warning("Notion: patch link CV error %s", patch.status_code)
        return False
    logger.info("Notion: enlace del CV anotado")
    return True


# ══════════════════════════════════════════════
# SEMANTIC-FIT SCORE (ADR-011)
# ══════════════════════════════════════════════
MAX_OFERTAS_POR_LOTE = 100   # Notion's page_size ceiling and the batch the route embeds at once


def escribir_encaje(page_id: str, encaje: int, avisos: list[str]) -> None:
    """Write `Encaje` (number) and `Avisos` (multi_select) on an offer page.

    Raises requests.RequestException on any failure: the caller counts it as one failed
    offer and keeps going. 0 is a valid score and is written (an empty `Encaje` means
    "not scored yet").
    """
    resp = requests.patch(
        f"https://api.notion.com/v1/pages/{page_id}",
        headers=notion_headers(),
        json={"properties": {
            "Encaje": {"number": encaje},
            "Avisos": {"multi_select": [{"name": a} for a in avisos]},
        }},
        timeout=15,
    )
    resp.raise_for_status()


def _consultar_todo(url: str, cuerpo: dict, limite: int | None = None,
                    version: str = VERSION_NOTION) -> list:
    """POST a Notion query and follow `next_cursor` until `limite` results (or the end)."""
    resultados, cursor = [], None
    while True:
        peticion = dict(cuerpo)
        if cursor:
            peticion["start_cursor"] = cursor
        resp = requests.post(url, headers=notion_headers(version), json=peticion, timeout=15)
        resp.raise_for_status()
        datos = resp.json()
        resultados += datos.get("results", [])
        cursor = datos.get("next_cursor")
        if not datos.get("has_more") or not cursor or (limite and len(resultados) >= limite):
            return resultados[:limite] if limite else resultados


def ofertas_por_puntuar(usuario_notion_id: str, limite: int = MAX_OFERTAS_POR_LOTE) -> list[dict]:
    """Her `Pendiente` offers that have no `Encaje` yet, at most `limite` (never over 100).

    Without NOTION_DB_OFERTAS it raises requests.RequestException and makes no request,
    like `crear_oferta_en_notion`.
    """
    if not NOTION_DB_OFERTAS:
        raise requests.RequestException("NOTION_DB_OFERTAS no configurada")
    limite = min(limite, MAX_OFERTAS_POR_LOTE)
    resp = requests.post(
        f"https://api.notion.com/v1/databases/{NOTION_DB_OFERTAS}/query",
        headers=notion_headers(),
        json={"filter": {"and": [
            {"property": "Usuario", "relation": {"contains": usuario_notion_id}},
            {"property": "Estado", "select": {"equals": "Pendiente"}},
            {"property": "Encaje", "number": {"is_empty": True}},
        ]}, "page_size": limite},
        timeout=15,
    )
    resp.raise_for_status()
    ofertas = []
    for pagina in resp.json().get("results", [])[:limite]:
        p = pagina.get("properties", {})
        ofertas.append({
            "page_id":     pagina.get("id", ""),
            "empresa":     "".join(t.get("plain_text", "") for t in (p.get("Empresa") or {}).get("title") or []),
            "puesto":      _texto_rico(p.get("Puesto")),
            "descripcion": _texto_rico(p.get("Descripción")),
            "salario":     _texto_rico(p.get("Salario")),
            "modalidad":   ((p.get("Modalidad") or {}).get("select") or {}).get("name", ""),
            "ubicacion":   _texto_rico(p.get("Ubicación")),
        })
    return ofertas


def paginas_usuarios_activos() -> list:
    """Raw Notion pages of the active users (all pages), straight from the Users data source."""
    return _consultar_todo(
        f"https://api.notion.com/v1/data_sources/{ds_usuarios()}/query",
        {"filter": {"property": "Activo", "checkbox": {"equals": True}}},
        version=VERSION_NOTION_DATA_SOURCES)


def usuarios_activos() -> list[dict]:
    """Active Notion users with the profile fields the score needs.

    Each dict is `_perfil_de_pagina` plus `emails` (primary + aliases, sorted) and `evitar`
    (text of the optional `Evitar` field, None when the field is missing or empty).
    """
    if not NOTION_DB_USUARIOS:
        raise requests.RequestException("NOTION_DB_USUARIOS no configurada")
    paginas = paginas_usuarios_activos()
    usuarios = []
    for pagina in paginas:
        perfil = _perfil_de_pagina(pagina)
        props = pagina.get("properties", {})
        perfil["emails"] = sorted(emails_de_usuario(props))
        perfil["evitar"] = _texto_rico(props.get("Evitar")).strip() or None
        usuarios.append(perfil)
    return usuarios


def _extraer_drive_file_id(url: str) -> str:
    """Extrae el file ID de una URL de Google Drive."""
    import re
    m = re.search(r'/d/([a-zA-Z0-9_-]+)', url) or re.search(r'id=([a-zA-Z0-9_-]+)', url)
    return m.group(1) if m else ""


def crear_usuario_en_notion(datos: dict) -> dict:
    """Crea un usuario en la BD de Notion."""
    url = "https://api.notion.com/v1/pages"
    cv_master_url = datos.get("cv_master_url") or ""
    cv_master_file_id = _extraer_drive_file_id(cv_master_url) if cv_master_url else ""
    props = {
        "Name":           {"title":  [{"text": {"content": datos.get("nombre", "")}}]},
        "Email":          {"email":   datos.get("email", "")},
        "Perfil":         {"rich_text": [{"text": {"content": datos.get("perfil", "")}}]},
        "Rol objetivo":   {"rich_text": [{"text": {"content": datos.get("rol_objetivo", "") or datos.get("rol", "")}}]},
        "Stack":          {"multi_select": [{"name": s} for s in datos.get("stack", [])]},
        "Salario min":    {"number": datos.get("salario_min") or datos.get("salario") or 0},
        "Modalidad":      {"multi_select": [{"name": m} for m in datos.get("modalidad", [])]},
        "Ciudad":         {"rich_text": [{"text": {"content": datos.get("ciudad", "")}}]},
        "LinkedIn":       {"url": datos.get("linkedin") or None},
        "CV Master URL":  {"url": cv_master_url or None},
        "Activo":         {"checkbox": True},
    }
    if cv_master_file_id:
        props["cv_master_file_id"] = {"rich_text": [{"text": {"content": cv_master_file_id}}]}
    # Filtrar propiedades con valor None que Notion rechaza
    payload = {
        "parent": {"type": "data_source_id", "data_source_id": ds_usuarios()},
        "properties": {k: v for k, v in props.items() if v is not None and v != {"url": None}},
    }
    resp = requests.post(url, headers=notion_headers(VERSION_NOTION_DATA_SOURCES),
                         json=payload, timeout=15)
    resp.raise_for_status()
    return resp.json()


def crear_oferta_en_notion(oferta: dict, idioma: str = "", usuario_notion_id: str = "") -> dict:
    """Crea una oferta en la DB Ofertas con TODOS sus campos mapeados.

    Centraliza el mapeo oferta→Notion en código (en vez de la UI de n8n).
    `oferta` es el dict que devuelve /buscar-ofertas-reales (real_jobs.py).
    """
    if not NOTION_DB_OFERTAS:
        # Same family of error the caller already turns into a 502; no request is made.
        raise requests.RequestException("NOTION_DB_OFERTAS no configurada")

    def _txt(v: str) -> dict:
        return {"rich_text": [{"text": {"content": (v or "")[:2000]}}]}

    props = {
        "Empresa":       {"title": [{"text": {"content": oferta.get("empresa", "")}}]},
        "Puesto":        _txt(oferta.get("puesto", "")),
        "Descripción":   _txt(oferta.get("descripcion", "")),
        "Salario":       _txt(oferta.get("salario", "")),
        "Ubicación":     _txt(oferta.get("ubicacion", "")),
        "Tipo Contrato": _txt(oferta.get("tipo_contrato", "")),
        "Estado":        {"select": {"name": "Pendiente"}},
    }
    modalidad = oferta.get("modalidad", "")
    if modalidad in ("Remoto", "Hibrido", "Presencial"):
        props["Modalidad"] = {"select": {"name": modalidad}}
    tags = [t for t in (oferta.get("tags") or []) if t]
    if tags:
        props["Tags"] = {"multi_select": [{"name": t[:100]} for t in tags]}
    if oferta.get("link"):
        props["Link oferta"] = {"url": oferta["link"]}
    if oferta.get("fecha_publicacion"):
        props["Fecha Publicacion"] = {"date": {"start": oferta["fecha_publicacion"]}}
    if idioma in ("en", "es"):
        props["Idioma"] = {"select": {"name": idioma}}
    if usuario_notion_id:
        props["Usuario"] = {"relation": [{"id": usuario_notion_id}]}

    payload = {"parent": {"database_id": NOTION_DB_OFERTAS}, "properties": props}
    resp = requests.post("https://api.notion.com/v1/pages",
                         headers=notion_headers(), json=payload, timeout=15)
    resp.raise_for_status()
    return resp.json()


# ══════════════════════════════════════════════
# OFERTAS DE UNA USUARIA (C13, ADR-009)
# ══════════════════════════════════════════════
# An offer is hers only if its "Usuario" relation holds her Notion page id. Everything
# else (no owner, another owner, another database, archived, missing, malformed id) is
# the same answer, None, so the route can answer one identical 404. A Notion failure is
# NOT "not found": it raises ErrorDeNotion and the route fails closed.

MAX_HILOS_NOTION = 3   # Notion averages ~3 requests per second per integration
_ESPERA_MAXIMA_429 = 2.0


class ErrorDeNotion(Exception):
    """Notion is unconfigured, unreachable or answered something unexpected.

    Carries no detail on purpose: it must never reach a response or a log.
    """


def normalizar_id(valor) -> str | None:
    """A Notion id as 32 lowercase hex characters, or None if it is not one."""
    if not isinstance(valor, str):
        return None
    plano = valor.strip().replace("-", "").lower()
    return plano if re.fullmatch(r"[0-9a-f]{32}", plano) else None


def _texto_rico(prop: dict) -> str:
    return "".join(t.get("plain_text", "") for t in (prop or {}).get("rich_text") or [])


def _exigir_configuracion() -> str:
    """The offers database id (plain), or ErrorDeNotion when Notion is not configured."""
    base = normalizar_id(NOTION_DB_OFERTAS)
    if not NOTION_TOKEN or base is None:
        raise ErrorDeNotion()
    return base


def comprobar_ofertas() -> None:
    """The smallest query on the offers database: ErrorDeNotion if Notion does not answer (R39)."""
    base = _exigir_configuracion()
    try:
        resp = requests.post(f"https://api.notion.com/v1/databases/{base}/query",
                             headers=notion_headers(), json={"page_size": 1}, timeout=10)
    except requests.RequestException:
        raise ErrorDeNotion() from None
    if resp.status_code != 200:
        raise ErrorDeNotion()


def _pedir_pagina(pagina_id: str):
    """GET one page. One retry on 429 (the only error that is worth waiting for)."""
    for intento in range(2):
        try:
            resp = requests.get(f"https://api.notion.com/v1/pages/{pagina_id}",
                                headers=notion_headers(), timeout=10)
        except requests.RequestException:
            raise ErrorDeNotion() from None
        if resp.status_code != 429 or intento == 1:
            return resp
        try:
            espera = float(resp.headers.get("Retry-After", 1))
        except (TypeError, ValueError):
            espera = 1.0
        time.sleep(min(max(espera, 0.0), _ESPERA_MAXIMA_429))


def _propiedades_de_oferta(pagina_id: str, base: str) -> dict | None:
    """The properties of a live page of the offers database, or None."""
    resp = _pedir_pagina(pagina_id)
    if resp.status_code in (400, 403, 404):
        return None
    if resp.status_code != 200:
        raise ErrorDeNotion()
    try:
        pagina = resp.json()
    except ValueError:
        raise ErrorDeNotion() from None
    if not isinstance(pagina, dict):
        raise ErrorDeNotion()
    if pagina.get("archived") or pagina.get("in_trash"):
        return None
    # The page must live in the offers database: a page elsewhere may carry a "Usuario"
    # property too, and the id in the URL is chosen by the caller.
    if normalizar_id((pagina.get("parent") or {}).get("database_id")) != base:
        return None
    return pagina.get("properties") or {}


def _duenas(props: dict) -> list[str]:
    return [normalizar_id(r.get("id")) for r in (props.get("Usuario") or {}).get("relation") or []
            if isinstance(r, dict)]


def leer_oferta_por_id(oferta_id) -> dict | None:
    """One offer page with its owners, for the machine key (F1-5b). ErrorDeNotion on failure."""
    base = _exigir_configuracion()
    pagina_id = normalizar_id(oferta_id)
    props = None if pagina_id is None else _propiedades_de_oferta(pagina_id, base)
    if props is None:
        return None
    return {
        "empresa":         "".join(t.get("plain_text", "") for t in (props.get("Empresa") or {}).get("title") or []),
        "puesto":          _texto_rico(props.get("Puesto")),
        "descripcion":     _texto_rico(props.get("Descripción")),
        "idioma":          ((props.get("Idioma") or {}).get("select") or {}).get("name", ""),
        "nombre_contacto": _texto_rico(props.get("Nombre Contacto")),
        "notas":           _texto_rico(props.get("Notas")),
        "duenas":          _duenas(props),
    }


def email_de_usuaria(usuario_notion_id: str) -> str | None:
    """The primary mailbox of that user page, or None."""
    resp = _pedir_pagina(usuario_notion_id)
    if resp.status_code != 200:
        raise ErrorDeNotion()
    try:
        return ((resp.json().get("properties") or {}).get("Email") or {}).get("email") or None
    except ValueError:
        raise ErrorDeNotion() from None


def leer_oferta_de_usuaria(oferta_id, usuario_notion_id) -> dict | None:
    """The offer `oferta_id` if it belongs to `usuario_notion_id`, else None.

    Raises ErrorDeNotion when Notion is not configured or fails.
    """
    base = _exigir_configuracion()
    pagina_id, dueno = normalizar_id(oferta_id), normalizar_id(usuario_notion_id)
    if pagina_id is None or dueno is None:
        return None
    props = _propiedades_de_oferta(pagina_id, base)
    if props is None or dueno not in _duenas(props):
        return None
    return {
        "puesto":      _texto_rico(props.get("Puesto")),
        "descripcion": _texto_rico(props.get("Descripción")),
        "tags":        [t.get("name", "") for t in (props.get("Tags") or {}).get("multi_select") or []],
        "idioma":      ((props.get("Idioma") or {}).get("select") or {}).get("name", ""),
    }


def leer_ofertas_de_usuaria(ids, usuario_notion_id) -> dict:
    """{plain id: offer} for the ids that are hers; the rest are silently absent.

    Notion cannot filter a database query by page id, and a relation query would have to
    page through ALL her offers, so each distinct id is fetched on its own, `MAX_HILOS_NOTION`
    at a time (the route caps the list at 50). Any Notion failure fails the whole batch.
    """
    _exigir_configuracion()
    unicos = list(dict.fromkeys(i for i in (normalizar_id(x) for x in ids) if i))
    if not unicos:
        return {}
    with ThreadPoolExecutor(max_workers=MAX_HILOS_NOTION) as pool:
        ofertas = list(pool.map(lambda i: leer_oferta_de_usuaria(i, usuario_notion_id), unicos))
    return {i: o for i, o in zip(unicos, ofertas) if o is not None}
