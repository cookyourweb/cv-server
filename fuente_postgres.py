"""Postgres adapter of the ports in `cvserver.puertos`: users are the Neon accounts.

Offers are a shared catalogue row plus her personal row (F1-5b).

A profile has the same keys as the Notion one (D35): the search preferences come from `perfil`
and the rest from `ficha_usuaria`. An account with no `ficha_usuaria` row is active.
"""
import logging
import uuid
from contextlib import contextmanager
from datetime import date

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

import base_de_datos
import embeddings
import encaje_semantico
import notion
import vectores
from catalogo_ofertas import CatalogoOfertas
from cvserver.puertos import AltaSinInvitacion
from errores import CVError
from repositorio import RepositorioDeUsuaria
from repositorio_candidaturas import RepositorioCandidaturas
from usuarias import BaseDeDatosNoDisponible, id_por_emails

logger = logging.getLogger(__name__)

NO_ENCONTRADA = "oferta no encontrada"
# `perfil.modalidad` is lowercase; the Notion options are not.
_MODALIDAD = {"remoto": "Remoto", "hibrido": "Hibrido", "presencial": "Presencial"}
# summary field -> column
_DEL_RESUMEN = {"id": "id", "empresa": "empresa", "puesto": "puesto", "ubicacion": "ubicacion",
                "modalidad": "modalidad", "salario": "salario_publicado", "enlace": "url",
                "fecha_publicacion": "fecha_publicacion", "via_envio": "via_envio", "notas": "notas"}


@contextmanager
def _transaccion():
    """A transaction whose failures carry no SQL, parameters or connection string."""
    try:
        with base_de_datos.transaccion() as conexion:
            yield conexion
    except (SQLAlchemyError, base_de_datos.ErrorDeBaseDeDatos) as error:
        logger.error("database error: %s", type(error).__name__)
        raise BaseDeDatosNoDisponible() from None


class UsuariasPostgres:
    perfil_basta_sin_master = False  # never generate without a CV master (D24)

    def configurada(self) -> bool:
        return True

    def perfil_por_email(self, email: str) -> dict | None:
        with _transaccion() as c:
            usuario_id = id_por_emails([email or ""], c)
            if usuario_id is None:
                return None
            cuenta = c.execute(text(
                "SELECT u.nombre, e.email FROM usuarios u "
                "LEFT JOIN usuario_emails e ON e.usuario_id = u.id AND e.principal WHERE u.id = :usuario_id"),
                {"usuario_id": usuario_id}).first()
            repo = RepositorioDeUsuaria(c, usuario_id)
            perfil = repo.obtener_perfil() or {}
            ficha = repo.obtener_ficha() or {}
        if ficha.get("activo") is False:  # as Notion: an inactive user is not found
            return None
        return {
            "user_id":     str(usuario_id),
            "notion_id":   "",
            "nombre":      ficha.get("nombre_cv") or cuenta.nombre or "",
            "email":       cuenta.email or email.strip().lower(),
            "activo":      True,
            "rol":         perfil.get("rol") or "",
            "stack":       list(perfil.get("stack") or []),
            "modalidad":   [_MODALIDAD.get(m, m) for m in perfil.get("modalidad") or []],
            "ciudades_hibrido": list(perfil.get("ciudades_hibrido") or []),
            "ciudad":      perfil.get("ubicacion") or "",
            "salario_min": perfil.get("salario_min") or 0,
            "perfil":      ficha.get("perfil_texto") or "",
            **{campo: ficha.get(campo) or "" for campo in (
                "email_cv", "telefono", "linkedin", "cv_master_url", "cv_master_url_es", "cv_master_file_id")},
        }

    def activas(self) -> list[dict]:
        with _transaccion() as c:
            filas = c.execute(text(
                "SELECT e.usuario_id, coalesce(f.nombre_cv, u.nombre) AS nombre, e.email FROM usuarios u "
                "JOIN usuario_emails e ON e.usuario_id = u.id AND e.principal "
                "LEFT JOIN ficha_usuaria f ON f.usuario_id = u.id WHERE coalesce(f.activo, true) "
                "ORDER BY u.creado_en, e.email")).all()
        return [{"id": str(f.usuario_id), "nombre": f.nombre or "", "email": f.email, "activo": True}
                for f in filas]

    def para_puntuar(self) -> list[dict]:
        usuarias = []
        for cuenta in self.activas():
            perfil = self.perfil_por_email(cuenta["email"])
            with _transaccion() as c:
                buzones = c.execute(text("SELECT email FROM usuario_emails WHERE usuario_id = :u ORDER BY email"),
                                    {"u": cuenta["id"]}).scalars().all()
                evitar = (RepositorioDeUsuaria(c, cuenta["id"]).obtener_perfil() or {}).get("evitar")
            usuarias.append({**perfil, "emails": list(buzones), "evitar": (evitar or "").strip() or None})
        return usuarias

    def crear(self, datos: dict) -> dict:
        raise AltaSinInvitacion()


def resolver_id_maquina(conexion, id_opaco: str) -> tuple[str, str]:
    """(owner, row) of an opaque id. Unknown, deleted and malformed ids give the same 404."""
    plano = notion.normalizar_id(id_opaco)  # a uuid without hyphens has the same shape
    fila = None
    if plano is not None:
        fila = conexion.execute(text(
            "SELECT usuario_id, oferta_usuaria_id AS fila_id, ambigua FROM ofertas_notion "
            "WHERE notion_page_id = :p"), {"p": plano}).first()
        if fila is None:
            fila = conexion.execute(text(
                "SELECT usuario_id, id AS fila_id, false AS ambigua FROM ofertas_usuaria "
                "WHERE id = CAST(:p AS uuid)"), {"p": str(uuid.UUID(plano))}).first()
    if fila is not None and fila.ambigua:
        raise CVError(409, "oferta ambigua", {"motivo": "ambigua"})
    if fila is None or fila.fila_id is None:  # NULL without `ambigua`: a tombstone (D21)
        raise CVError(404, NO_ENCONTRADA)
    return str(fila.usuario_id), str(fila.fila_id)


def _fecha(valor) -> date | None:
    try:
        return date.fromisoformat(str(valor or "")[:10])
    except ValueError:
        return None


def _para_catalogo(oferta: dict, idioma: str) -> dict:
    """A search result as catalogue columns. A value the schema rejects is left out."""
    modalidad = oferta.get("modalidad")
    return {
        "descripcion":       oferta.get("descripcion") or "",
        "ubicacion":         oferta.get("ubicacion") or None,
        "modalidad":         modalidad if modalidad in ("Remoto", "Hibrido", "Presencial") else None,
        "salario_publicado": oferta.get("salario") or None,
        "tipo_contrato":     oferta.get("tipo_contrato") or None,
        "idioma":            idioma if idioma in ("es", "en") else None,
        "fuente":            oferta.get("fuente") or None,
        "fecha_publicacion": _fecha(oferta.get("fecha_publicacion")),
    }


def _vectorizar(usuario_id, fila_id: str, oferta_id: str, nueva: bool) -> None:
    """Embed the catalogue text unless it is already stored (R19), then flag a near duplicate
    among HER offers (R10). Best effort: the offer is already saved."""
    try:
        with _transaccion() as c:
            catalogo = CatalogoOfertas(c)
            texto = encaje_semantico.texto_de_oferta(catalogo.leer(oferta_id))
            huella = vectores.huella(texto)
            guardada = catalogo.huella_de_vector(oferta_id, embeddings.MODELO)
        if guardada != huella:
            [vector] = embeddings.embeddings([texto])  # no connection held during the call
            with _transaccion() as c:
                CatalogoOfertas(c).guardar_vector(oferta_id, embeddings.MODELO, huella, vector)
        if nueva:
            with _transaccion() as c:
                RepositorioCandidaturas(c, usuario_id).marcar_si_duplicada(fila_id, oferta_id, embeddings.MODELO)
    except Exception as error:
        logger.warning("embedding an offer failed: %s", type(error).__name__)


class OfertasPostgres:
    campo_id = "id"
    etiqueta = "oferta"

    def crear_para_usuaria(self, usuaria: dict, oferta: dict, idioma: str) -> tuple[str | None, bool]:
        if not usuaria.get("user_id"):
            raise CVError(422, "falta una usuaria con cuenta")  # never a default owner (D19)
        with _transaccion() as c:
            oferta_id, _ = CatalogoOfertas(c).obtener_o_crear(
                oferta.get("link"), oferta.get("empresa") or "", oferta.get("puesto") or "",
                **_para_catalogo(oferta, idioma))
            creada = RepositorioCandidaturas(c, usuaria["user_id"]).crear_fila(oferta_id)
        if creada is None:
            return None, False
        fila_id, nueva = creada
        _vectorizar(usuaria["user_id"], fila_id, oferta_id, nueva)
        return fila_id, nueva

    def exige_id(self) -> bool:
        return len(UsuariasPostgres().activas()) >= 2

    def leer_por_id(self, id_opaco: str) -> tuple[str, dict] | None:
        with _transaccion() as c:
            usuario_id, fila_id = resolver_id_maquina(c, id_opaco)
            fila = RepositorioCandidaturas(c, usuario_id).detalle(fila_id)
            email = c.execute(text("SELECT email FROM usuario_emails WHERE usuario_id = :u AND principal"),
                              {"u": usuario_id}).scalar_one_or_none()
        if fila is None:
            return None
        if not email:
            raise CVError(422, "la oferta no tiene dueña")
        datos = {**fila, **(fila["correcciones"] or {})}  # her corrections win (D6)
        return email, {**{k: datos.get(k) or "" for k in ("empresa", "puesto", "descripcion", "idioma")},
                       "contacto": datos.get("contacto_nombre") or ""}

    def guardar_documentos(self, id_opaco: str, link_cv: str, cv_usado: str) -> bool:
        try:
            with _transaccion() as c:
                usuario_id, fila_id = resolver_id_maquina(c, id_opaco)
                return RepositorioCandidaturas(c, usuario_id).guardar_cv(fila_id, link_cv, cv_usado)
        except Exception as error:  # the CV is already on Drive: never lose it over this
            logger.warning("noting the CV on the offer failed: %s", type(error).__name__)
            return False

    def por_puntuar(self, usuaria: dict, limite: int = 100) -> list[dict]:
        with _transaccion() as c:
            filas = RepositorioCandidaturas(c, usuaria["user_id"]).por_puntuar(limite)
        ofertas = []
        for fila in filas:
            datos = {**fila, **(fila["correcciones"] or {})}  # her rules see her corrections (D6)
            ofertas.append({
                "id": fila["id"], "oferta_id": fila["oferta_id"],
                **{k: datos.get(k) or "" for k in ("empresa", "puesto", "descripcion", "modalidad", "ubicacion")},
                "salario": datos.get("salario_publicado") or "",
                # The vector is shared by everybody: catalogue text only, never her corrections.
                "texto": encaje_semantico.texto_de_oferta(fila),
            })
        return ofertas

    def vectores(self, textos_perfil: list[str], ofertas: list[dict]) -> tuple[list, list]:
        """The profile on its own; offers reuse the stored vector unless their text changed (R19)."""
        with _transaccion() as c:
            catalogo = CatalogoOfertas(c)
            guardados = {o["oferta_id"]: catalogo.vector(o["oferta_id"], embeddings.MODELO) for o in ofertas}
        faltan = [o for o in ofertas if (guardados[o["oferta_id"]] or ("",))[0] != vectores.huella(o["texto"])]
        vs_perfil = embeddings.embeddings(textos_perfil)
        if faltan:
            nuevos = embeddings.embeddings([o["texto"] for o in faltan])
            with _transaccion() as c:
                for o, vector in zip(faltan, nuevos):
                    huella = vectores.huella(o["texto"])
                    CatalogoOfertas(c).guardar_vector(o["oferta_id"], embeddings.MODELO, huella, vector)
                    guardados[o["oferta_id"]] = (huella, vector)
        return vs_perfil, [guardados[o["oferta_id"]][1] for o in ofertas]

    def es_duplicada(self, usuaria: dict, oferta: dict, vector: list[float]) -> bool | None:
        """Against the offers she had already seen scored or acted on: the later one is flagged."""
        try:
            with _transaccion() as c:
                parecida = RepositorioCandidaturas(c, usuaria["user_id"]).mas_parecida(
                    oferta["oferta_id"], embeddings.MODELO, solo_vistas=True)
        except BaseDeDatosNoDisponible:
            return None
        return parecida is not None and encaje_semantico.es_duplicada(parecida[1])

    def escribir_encaje(self, usuaria: dict, id_opaco: str, encaje: int, avisos: list[str]) -> None:
        with _transaccion() as c:
            if not RepositorioCandidaturas(c, usuaria["user_id"]).escribir_encaje(id_opaco, encaje, avisos):
                raise LookupError(NO_ENCONTRADA)

    def leer_de_usuaria(self, usuaria: dict, ids: list[str]) -> dict:
        if not usuaria.get("user_id"):
            raise BaseDeDatosNoDisponible()  # her account could not be resolved: not "no offers"
        planos = [p for p in map(notion.normalizar_id, ids) if p]  # a row id has the same shape
        with _transaccion() as c:
            filas = RepositorioCandidaturas(c, usuaria["user_id"]).leer_varias(planos)
        ofertas = {}
        for fila in filas:
            datos = {**fila, **(fila["correcciones"] or {})}
            ofertas[fila["id"].replace("-", "")] = {
                "puesto": datos["puesto"], "descripcion": datos["descripcion"],
                "idioma": datos["idioma"] or "", "tags": []}
        return ofertas

    def pendientes(self, email: str | None) -> list[dict]:
        """Never across users (R21): the machine key names one, unless there is only one."""
        with _transaccion() as c:
            if email:
                usuario_id = id_por_emails([email], c)
                if usuario_id is None:
                    raise CVError(404, "usuaria no encontrada")
            else:
                cuentas = UsuariasPostgres().activas()
                if len(cuentas) != 1:
                    raise CVError(422, "falta el email")
                usuario_id = cuentas[0]["id"]
            filas = RepositorioCandidaturas(c, usuario_id).listar("Pendiente")
        ofertas = []
        for fila in filas:
            datos = {**fila, **(fila["correcciones"] or {})}
            ofertas.append({nombre: str(datos.get(columna) or "") for nombre, columna in _DEL_RESUMEN.items()})
        return ofertas

    def detalle_maquina(self, id_opaco: str) -> dict:
        with base_de_datos.transaccion() as c:
            usuario_id, fila_id = resolver_id_maquina(c, id_opaco)
            fila = RepositorioCandidaturas(c, usuario_id).detalle(fila_id)
            email = c.execute(text("SELECT email FROM usuario_emails WHERE usuario_id = :u AND principal"),
                              {"u": usuario_id}).scalar_one_or_none()
        if fila is None:
            raise CVError(404, NO_ENCONTRADA)
        return {**fila, "email_usuaria": email}

    def aplicar_accion(self, id_opaco: str, accion: str, intento: str | None = None) -> dict:
        with base_de_datos.transaccion() as c:
            usuario_id, fila_id = resolver_id_maquina(c, id_opaco)
            repo = RepositorioCandidaturas(c, usuario_id)
            hecho = repo.aplicar_accion(fila_id, accion, intento=intento)
            if hecho is None:
                raise CVError(404, NO_ENCONTRADA)
            if hecho["cambiado"]:
                hecho["fila"] = repo.detalle(fila_id)
        return hecho

    def poner_documentos(self, id_opaco: str, carta: str | None, link_cv: str | None,
                         cv_usado: str | None) -> None:
        with base_de_datos.transaccion() as c:
            usuario_id, fila_id = resolver_id_maquina(c, id_opaco)
            if not RepositorioCandidaturas(c, usuario_id).poner_documentos(fila_id, carta, link_cv, cv_usado):
                raise CVError(404, NO_ENCONTRADA)

    def por_estado(self, estado: str, limite: int) -> list[dict]:
        """TEMPORARY (D20, deleted in F1-11b): the only listing across users, ids only (R21)."""
        with base_de_datos.transaccion() as c:
            filas = c.execute(text(
                "SELECT id, usuario_id FROM ofertas_usuaria WHERE estado = :e "
                "ORDER BY actualizado_en, id LIMIT :n"), {"e": estado, "n": limite}).all()
        return [{"id": str(f.id), "usuario_id": str(f.usuario_id)} for f in filas]

    def buscar_sin_id(self, empresa: str, puesto: str) -> dict | None:
        return None  # by company and position could be another user's offer (R42)

    def guardar_cv_sin_id(self, empresa: str, puesto: str, link_cv: str, cv_usado: str) -> bool:
        return False
