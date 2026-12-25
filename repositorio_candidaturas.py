"""Acceso a la capa personal de ofertas y candidaturas, atado a UNA usuaria (F1-3, D3/D14/D15).

`RepositorioCandidaturas(conexion, usuario_id)` se construye con la dueña ya resuelta y
ninguna funcion acepta otra: toda sentencia lleva `usuario_id = :u` (R7). Un id ajeno, inexistente
o mal formado da la MISMA respuesta (`None`/`False`) y los `UPDATE`/`DELETE` ajenos tocan 0
filas (R8). No hay RLS (D2): este filtro, las FK compuestas y los tests de guardia son el aislamiento.

La conexion (y su transaccion) es del llamador: aqui no se hace commit. Todavia no lo usa
ninguna ruta (el interruptor `FUENTE_DATOS` llega en F1-5a).
"""
import json
import uuid

from sqlalchemy import text

import encaje_semantico

EDITABLES = ("notas", "fase", "seguimiento", "fecha_entrevista", "formato_tecnico",
             "palabras_clave", "verificada", "link_prep")
_CANDIDATURA = ("via_envio", "modo_contratacion", "fecha_envio", "email_enviado")
_FILA = ("SELECT ou.*, o.url_normalizada, o.url, o.empresa, o.puesto "
         "FROM ofertas_usuaria ou JOIN ofertas o ON o.id = ou.oferta_id WHERE ou.usuario_id = :u ")
# The list also carries what the panel shows: catalogue fields, application, documents and the
# day it really reached the company. Every joined personal table repeats the owner filter.
_LISTA = (
    "SELECT ou.*, o.url_normalizada, o.url, o.empresa, o.puesto, o.descripcion, o.ubicacion, o.modalidad, "
    "o.salario_publicado, o.tipo_contrato, o.idioma, o.fecha_publicacion, o.contacto_nombre, "
    "o.contacto_email, o.contacto_telefono, ca.via_envio, ca.modo_contratacion, ca.fecha_envio, "
    "ca.email_enviado, cv.link_drive AS cv, cv.nombre AS cv_usado, carta.texto AS carta, "
    "carta.aviso_autonoma, (SELECT max(e.fecha) FROM eventos e WHERE e.usuario_id = :u "
    "AND e.candidatura_id = ca.id AND e.tipo = 'enviado_empresa') AS enviado_empresa "
    "FROM ofertas_usuaria ou JOIN ofertas o ON o.id = ou.oferta_id "
    "LEFT JOIN candidaturas ca ON ca.oferta_usuaria_id = ou.id AND ca.usuario_id = :u "
    "LEFT JOIN documentos cv ON cv.candidatura_id = ca.id AND cv.usuario_id = :u AND cv.tipo = 'cv' "
    "LEFT JOIN documentos carta ON carta.candidatura_id = ca.id AND carta.usuario_id = :u AND carta.tipo = 'carta' "
    "WHERE ou.usuario_id = :u ")
DUPLICADA = "posible_duplicada"


def _uuid(valor):
    """El uuid en texto, o None si no lo es: un id mal formado cuenta como inexistente."""
    try:
        return str(uuid.UUID(str(valor)))
    except ValueError:
        return None


def _fila(registro) -> dict | None:
    if registro is None:
        return None
    return {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in registro.items()}


class RepositorioCandidaturas:
    def __init__(self, conexion, usuario_id):
        if usuario_id is None:
            raise TypeError("RepositorioCandidaturas needs a usuario_id")
        self._c = conexion
        self._u = str(usuario_id)

    def crear_fila(self, oferta_id) -> tuple[str, bool] | None:
        """(id, nueva) de la fila personal de esta oferta. `None` si la usuaria la elimino
        (huella en `huellas_eliminadas`: no se reimporta) o la oferta no existe."""
        oid = _uuid(oferta_id)
        if oid is None:
            return None
        nueva = self._c.execute(text(
            "INSERT INTO ofertas_usuaria (usuario_id, oferta_id) "
            "SELECT :u, o.id FROM ofertas o WHERE o.id = :o AND NOT EXISTS "
            "(SELECT 1 FROM huellas_eliminadas h WHERE h.usuario_id = :u AND h.url_normalizada = o.url_normalizada) "
            "ON CONFLICT (usuario_id, oferta_id) DO NOTHING RETURNING id"), {"u": self._u, "o": oid}).scalar_one_or_none()
        if nueva is not None:
            return str(nueva), True
        existente = self._c.execute(text(
            "SELECT id FROM ofertas_usuaria WHERE usuario_id = :u AND oferta_id = :o"),
            {"u": self._u, "o": oid}).scalar_one_or_none()
        return None if existente is None else (str(existente), False)

    def leer(self, fila_id) -> dict | None:
        fid = _uuid(fila_id)
        if fid is None:
            return None
        return _fila(self._c.execute(text(_FILA + "AND ou.id = :i"),
                                     {"u": self._u, "i": fid}).mappings().first())

    def listar(self, estado: str | None = None) -> list[dict]:
        filas = self._c.execute(text(
            _LISTA + "AND (CAST(:e AS text) IS NULL OR ou.estado = :e) "
            "ORDER BY ou.creado_en DESC, ou.id"), {"u": self._u, "e": estado}).mappings().all()
        return [_fila(f) for f in filas]

    def eliminadas(self) -> list[dict]:
        """Her deleted offers, newest first: the stored copy plus the catalogue fields."""
        filas = self._c.execute(text(
            "SELECT h.copia, h.eliminada_en, o.url, o.empresa, o.puesto, o.descripcion, o.ubicacion, "
            "o.modalidad, o.salario_publicado, o.tipo_contrato, o.idioma, o.fecha_publicacion, "
            "o.contacto_nombre, o.contacto_email, o.contacto_telefono "
            "FROM huellas_eliminadas h LEFT JOIN ofertas o ON o.url_normalizada = h.url_normalizada "
            "WHERE h.usuario_id = :u ORDER BY h.eliminada_en DESC, h.url_normalizada"),
            {"u": self._u}).mappings().all()
        return [dict(f) for f in filas]

    def valores_usados(self) -> dict[str, list[str]]:
        """The values she already typed in the free-choice fields, for the panel dropdowns."""
        filas = self._c.execute(text(
            "SELECT 'fase' AS campo, fase AS valor FROM ofertas_usuaria WHERE usuario_id = :u "
            "UNION SELECT 'formatoTecnico', formato_tecnico FROM ofertas_usuaria WHERE usuario_id = :u "
            "UNION SELECT 'viaEnvio', via_envio FROM candidaturas WHERE usuario_id = :u "
            "UNION SELECT 'modoContratacion', modo_contratacion FROM candidaturas WHERE usuario_id = :u "
            "ORDER BY 1, 2"), {"u": self._u}).all()
        valores = {c: [] for c in ("fase", "formatoTecnico", "viaEnvio", "modoContratacion")}
        for campo, valor in filas:
            if valor:
                valores[campo].append(valor)
        return valores

    def transicion(self, fila_id, desde: list[str], a: str, **extra) -> dict | None:
        """Cambia de estado SOLO si ahora esta en `desde` (D14): una sola sentencia, sin leer antes.
        `None` si no cambio. `Enviado a empresa` guarda un `intento_envio` nuevo; salir de ahi lo borra (D15)."""
        fid = _uuid(fila_id)
        if fid is None:
            return None
        sets = self._sets(extra)
        registro = self._c.execute(text(
            "UPDATE ofertas_usuaria SET estado = :a, actualizado_en = now(), "
            "intento_envio = CASE WHEN :a = 'Enviado a empresa' THEN gen_random_uuid() END{sets} "
            "WHERE usuario_id = :u AND id = :i AND estado = ANY(:desde) RETURNING id".format(sets=sets)),
            {"u": self._u, "i": fid, "a": a, "desde": list(desde), **extra}).first()
        return None if registro is None else self.leer(fid)

    def editar(self, fila_id, **campos) -> dict | None:
        fid = _uuid(fila_id)
        sets = self._sets(campos)
        if fid is None or not campos:
            return None if fid is None else self.leer(fid)
        registro = self._c.execute(text(
            "UPDATE ofertas_usuaria SET actualizado_en = now(){sets} "
            "WHERE usuario_id = :u AND id = :i RETURNING id".format(sets=sets)), {"u": self._u, "i": fid, **campos}).first()
        return None if registro is None else self.leer(fid)

    @staticmethod
    def _sets(campos: dict) -> str:
        intrusos = set(campos) - set(EDITABLES)
        if intrusos:
            raise ValueError(f"not editable: {sorted(intrusos)}")
        return "".join(f", {k} = :{k}" for k in campos)

    def eliminar(self, fila_id) -> bool:
        """Borra la fila personal y deja la huella (con una copia para `restaurar`)."""
        fid = _uuid(fila_id)
        if fid is None:
            return False
        return self._c.execute(text(
            "WITH borrada AS (DELETE FROM ofertas_usuaria ou USING ofertas o "
            "WHERE ou.usuario_id = :u AND ou.id = :i AND o.id = ou.oferta_id "
            "RETURNING ou.usuario_id, o.url_normalizada, to_jsonb(ou) AS copia) "
            "INSERT INTO huellas_eliminadas (usuario_id, url_normalizada, copia) "
            "SELECT usuario_id, url_normalizada, copia FROM borrada "
            "ON CONFLICT (usuario_id, url_normalizada) DO UPDATE SET copia = EXCLUDED.copia, eliminada_en = now() "
            "RETURNING 1"), {"u": self._u, "i": fid}).first() is not None

    def restaurar(self, url_normalizada: str) -> str | None:
        """Recrea la fila eliminada (mismo id) y levanta la huella. `None` si no hay huella suya."""
        nueva = self._c.execute(text(
            "WITH h AS (DELETE FROM huellas_eliminadas WHERE usuario_id = :u AND url_normalizada = :l RETURNING copia) "
            "INSERT INTO ofertas_usuaria SELECT (jsonb_populate_record(NULL::ofertas_usuaria, copia)).* FROM h "
            "RETURNING id"), {"u": self._u, "l": url_normalizada}).scalar_one_or_none()
        return None if nueva is None else str(nueva)

    def registrar_candidatura(self, fila_id, **datos) -> str | None:
        """Crea (o actualiza) la candidatura de una fila PROPIA. `None` si la fila no es suya."""
        fid = _uuid(fila_id)
        intrusos = set(datos) - set(_CANDIDATURA)
        if intrusos:
            raise ValueError(f"unknown fields: {sorted(intrusos)}")
        if fid is None:
            return None
        columnas = "".join(f", {k}" for k in datos)
        valores = "".join(f", :{k}" for k in datos)
        cambios = "".join(f", {k} = EXCLUDED.{k}" for k in datos)
        nueva = self._c.execute(text(
            f"INSERT INTO candidaturas (usuario_id, oferta_usuaria_id{columnas}) "
            f"SELECT ou.usuario_id, ou.id{valores} FROM ofertas_usuaria ou WHERE ou.usuario_id = :u AND ou.id = :i "
            f"ON CONFLICT (oferta_usuaria_id) DO UPDATE SET actualizado_en = now(){cambios} RETURNING id"),
            {"u": self._u, "i": fid, **datos}).scalar_one_or_none()
        return None if nueva is None else str(nueva)

    def mas_parecida(self, oferta_id, modelo: str) -> tuple[str, float] | None:
        """La oferta de ESTA usuaria mas parecida a `oferta_id` (JOIN con su capa personal, R10)."""
        oid = _uuid(oferta_id)
        if oid is None:
            return None
        fila = self._c.execute(text(
            "SELECT e.oferta_id, 1 - (e.vector <=> mia.vector) AS similitud "
            "FROM ofertas_embeddings mia "
            "JOIN ofertas_embeddings e ON e.modelo = mia.modelo AND e.oferta_id <> mia.oferta_id "
            "JOIN ofertas_usuaria ou ON ou.oferta_id = e.oferta_id AND ou.usuario_id = :u "
            "WHERE mia.oferta_id = :o AND mia.modelo = :m ORDER BY e.vector <=> mia.vector LIMIT 1"),
            {"u": self._u, "o": oid, "m": modelo}).first()
        return None if fila is None else (str(fila.oferta_id), float(fila.similitud))

    def marcar_si_duplicada(self, fila_id, oferta_id, modelo: str) -> bool:
        """Anade el aviso `posible_duplicada` si hay otra oferta MUY parecida de la misma usuaria."""
        parecida = self.mas_parecida(oferta_id, modelo)
        if parecida is None or not encaje_semantico.es_duplicada(parecida[1]):
            return False
        fid = _uuid(fila_id)
        if fid is not None:
            self._c.execute(text(
                "UPDATE ofertas_usuaria SET avisos = array_append(avisos, :a), actualizado_en = now() "
                "WHERE usuario_id = :u AND id = :i AND NOT (:a = ANY(avisos))"), {"u": self._u, "i": fid, "a": DUPLICADA})
        return True
