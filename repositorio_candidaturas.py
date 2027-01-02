"""Acceso a la capa personal de ofertas y candidaturas, atado a UNA usuaria (F1-3, D3/D14/D15).

`RepositorioCandidaturas(conexion, usuario_id)` se construye con la dueña ya resuelta y
ninguna funcion acepta otra: toda sentencia lleva `usuario_id = :u` (R7). Un id ajeno, inexistente
o mal formado da la MISMA respuesta (`None`/`False`) y los `UPDATE`/`DELETE` ajenos tocan 0
filas (R8). No hay RLS (D2): este filtro, las FK compuestas y los tests de guardia son el aislamiento.

La conexion (y su transaccion) es del llamador: aqui no se hace commit. El puerto `fuente_datos`
con sus adaptadores llega en F1-5a.
"""
import json
import uuid

from sqlalchemy import text

import encaje_semantico
from cvserver.dominio import transiciones

EDITABLES = ("notas", "fase", "seguimiento", "fecha_entrevista", "formato_tecnico",
             "palabras_clave", "verificada", "link_prep", "encaje", "avisos")
_CANDIDATURA = ("via_envio", "modo_contratacion", "fecha_envio", "email_enviado")
_DOCUMENTO = ("link_drive", "nombre", "texto", "aviso_autonoma")
_FILA = ("SELECT ou.*, o.url_normalizada, o.url, o.empresa, o.puesto "
         "FROM ofertas_usuaria ou JOIN ofertas o ON o.id = ou.oferta_id WHERE ou.usuario_id = :u ")
# The list also carries what the panel shows: catalogue fields, application, documents and the
# day it really reached the company. Every joined personal table repeats the owner filter.
_LISTA = (
    "SELECT ou.*, o.url_normalizada, o.url, o.empresa, o.puesto, o.descripcion, o.ubicacion, o.modalidad, "
    "o.salario_publicado, o.tipo_contrato, o.idioma, o.fuente, o.fecha_publicacion, "
    "o.contacto_nombre, o.contacto_email, o.contacto_telefono, ca.via_envio, ca.modo_contratacion, ca.fecha_envio, "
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


def motivo_de_no_envio(fila: dict) -> str | None:
    """`transiciones.motivo_para_no_enviar` on a row of `detalle`, her corrections on top (D6)."""
    datos = {**fila, **(fila["correcciones"] or {})}
    return transiciones.motivo_para_no_enviar(datos.get("contacto_email"), datos.get("carta"), datos.get("cv"))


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
            "o.modalidad, o.salario_publicado, o.tipo_contrato, o.idioma, o.fuente, o.fecha_publicacion, "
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

    def detalle(self, fila_id, bloquear: bool = False) -> dict | None:
        """One row with everything `listar` shows. `bloquear` locks it until the transaction ends."""
        fid = _uuid(fila_id)
        if fid is None:
            return None
        cerrojo = " FOR UPDATE OF ou" if bloquear else ""
        return _fila(self._c.execute(text(_LISTA + "AND ou.id = :i" + cerrojo),
                                     {"u": self._u, "i": fid}).mappings().first())

    def transicion(self, fila_id, desde: list[str], a: str, si_intento: str | None = None, **extra) -> dict | None:
        """Cambia de estado SOLO si ahora esta en `desde` (D14): una sola sentencia, sin leer antes.
        `None` si no cambio. `Enviado a empresa` guarda un `intento_envio` nuevo; salir de ahi lo borra (D15).
        Con `si_intento`, ademas solo cambia si es el intento guardado (un valor no uuid no cambia nada)."""
        fid, intento = _uuid(fila_id), _uuid(si_intento)
        if fid is None or (si_intento is not None and intento is None):
            return None
        sets = self._sets(extra)
        registro = self._c.execute(text(
            "UPDATE ofertas_usuaria SET estado = :a, actualizado_en = now(), "
            "intento_envio = CASE WHEN :a = 'Enviado a empresa' THEN gen_random_uuid() END{sets} "
            "WHERE usuario_id = :u AND id = :i AND estado = ANY(:desde) "
            "AND (CAST(:intento AS uuid) IS NULL OR intento_envio = CAST(:intento AS uuid)) "
            "RETURNING id".format(sets=sets)),
            {"u": self._u, "i": fid, "a": a, "desde": list(desde), "intento": intento, **extra}).first()
        return None if registro is None else self.leer(fid)

    def aplicar_accion(self, fila_id, accion: str, intento: str | None = None) -> dict | None:
        """Run a named action of `transiciones` on her row (D14/D15). `None` if the row is not hers;
        `cambiado: False` with the current state and a reason if it may not run."""
        regla = transiciones.ACCIONES[accion]
        if accion == "revertir-envio" and intento is None:
            raise ValueError("revertir-envio needs the intento")
        if accion == "bloquear-envio":
            fila = self.detalle(fila_id, bloquear=True)
            if fila is None:
                return None
            motivo = motivo_de_no_envio(fila)
            if motivo and fila["estado"] in regla.desde:
                return {"cambiado": False, "estado_actual": fila["estado"], "motivo": motivo}
        nueva = self.transicion(fila_id, regla.desde, regla.a,
                                si_intento=intento if accion == "revertir-envio" else None)
        if nueva is None:
            actual = self.leer(fila_id)
            if actual is None:
                return None
            return {"cambiado": False, "estado_actual": actual["estado"],
                    "motivo": "intento" if actual["estado"] in regla.desde else "estado"}
        if accion == "bloquear-envio":
            self._anotar_envio(nueva["id"], nueva["intento_envio"])
        elif accion == "revertir-envio":
            self._borrar_envio(nueva["id"], _uuid(intento))
        return {"cambiado": True, "estado_actual": nueva["estado"], "intento": nueva["intento_envio"]}

    def _anotar_envio(self, fid: str, intento: str) -> None:
        """The day it reached the company, tagged with the attempt. A send already recorded
        that day is kept as it is, so reverting never removes it."""
        self._c.execute(text(
            "INSERT INTO eventos (usuario_id, candidatura_id, tipo, fecha, detalle) "
            "SELECT usuario_id, id, 'enviado_empresa', (now() AT TIME ZONE 'Europe/Madrid')::date, :d "
            "FROM candidaturas WHERE usuario_id = :u AND oferta_usuaria_id = :i "
            "ON CONFLICT (candidatura_id, tipo, fecha) DO NOTHING"), {"u": self._u, "i": fid, "d": intento})

    def _borrar_envio(self, fid: str, intento: str) -> None:
        self._c.execute(text(
            "DELETE FROM eventos e USING candidaturas ca WHERE e.usuario_id = :u AND ca.usuario_id = :u "
            "AND ca.id = e.candidatura_id AND ca.oferta_usuaria_id = :i "
            "AND e.tipo = 'enviado_empresa' AND e.detalle = :d"), {"u": self._u, "i": fid, "d": intento})

    def marcar_estado(self, fila: dict, a: str) -> dict:
        """Set a state BY HAND (F1-8c): it only records. Never a send attempt, so no machine
        action can revert it. Returns the dates it filled, so the undo can take them back."""
        fid, puso = fila["id"], {}
        self._poner_estado(fid, a)
        if a == "Entrevista" and fila["fecha_entrevista"] is None:
            puso["fecha_entrevista"] = self._c.execute(text(
                "UPDATE ofertas_usuaria SET fecha_entrevista = (now() AT TIME ZONE 'Europe/Madrid')::date "
                "WHERE usuario_id = :u AND id = :i RETURNING fecha_entrevista"),
                {"u": self._u, "i": fid}).scalar_one().isoformat()
        if a == "Enviado":
            candidatura = self.registrar_candidatura(fid)
            fecha = self._c.execute(text(
                "UPDATE candidaturas SET fecha_envio = (now() AT TIME ZONE 'Europe/Madrid')::date "
                "WHERE usuario_id = :u AND id = :c AND fecha_envio IS NULL RETURNING fecha_envio"),
                {"u": self._u, "c": candidatura}).scalar_one_or_none()
            if fecha:
                puso["fecha_envio"] = fecha.isoformat()
        if a == "Enviado a empresa" and fila["enviado_empresa"] is None:
            self.registrar_candidatura(fid)
            puso["enviado_empresa"] = str(uuid.uuid4())  # the tag of the event it adds
            self._anotar_envio(fid, puso["enviado_empresa"])
        return puso

    def devolver_estado(self, fila_id: str, a: str, puso: dict) -> None:
        """Undo: back to `a`, removing only the dates that change filled and she has not edited."""
        self._poner_estado(fila_id, a)
        if "fecha_entrevista" in puso:
            self._c.execute(text(
                "UPDATE ofertas_usuaria SET fecha_entrevista = NULL "
                "WHERE usuario_id = :u AND id = :i AND fecha_entrevista = CAST(:f AS date)"),
                {"u": self._u, "i": fila_id, "f": puso["fecha_entrevista"]})
        if "fecha_envio" in puso:
            self._c.execute(text(
                "UPDATE candidaturas SET fecha_envio = NULL WHERE usuario_id = :u AND oferta_usuaria_id = :i "
                "AND fecha_envio = CAST(:f AS date)"), {"u": self._u, "i": fila_id, "f": puso["fecha_envio"]})
        if "enviado_empresa" in puso:
            self._borrar_envio(fila_id, puso["enviado_empresa"])

    def enviada_salvo(self, fila_id: str, marca: str | None) -> bool:
        """Whether it reached the company, not counting the send tagged `marca`."""
        return self._c.execute(text(
            "SELECT 1 FROM eventos e JOIN candidaturas ca ON ca.id = e.candidatura_id AND ca.usuario_id = :u "
            "WHERE e.usuario_id = :u AND ca.oferta_usuaria_id = :i AND e.tipo = 'enviado_empresa' "
            "AND (CAST(:d AS text) IS NULL OR e.detalle IS DISTINCT FROM :d) LIMIT 1"),
            {"u": self._u, "i": fila_id, "d": marca}).first() is not None

    def _poner_estado(self, fid: str, a: str) -> None:
        self._c.execute(text(
            "UPDATE ofertas_usuaria SET estado = :a, intento_envio = NULL, actualizado_en = now() "
            "WHERE usuario_id = :u AND id = :i"), {"u": self._u, "i": fid, "a": a})

    def editar(self, fila_id, **campos) -> dict | None:
        fid = _uuid(fila_id)
        sets = self._sets(campos)
        if fid is None or not campos:
            return None if fid is None else self.leer(fid)
        registro = self._c.execute(text(
            "UPDATE ofertas_usuaria SET actualizado_en = now(){sets} "
            "WHERE usuario_id = :u AND id = :i RETURNING id".format(sets=sets)), {"u": self._u, "i": fid, **campos}).first()
        return None if registro is None else self.leer(fid)

    def corregir(self, fila_id, correcciones: dict) -> None:
        """Merge her catalogue corrections over the earlier ones (D6) and note that the row changed."""
        self._c.execute(text(
            "UPDATE ofertas_usuaria SET correcciones = correcciones || CAST(:c AS jsonb), actualizado_en = now() "
            "WHERE usuario_id = :u AND id = :i"),
            {"u": self._u, "i": _uuid(fila_id), "c": json.dumps(correcciones, ensure_ascii=False)})

    def editar_documento(self, candidatura: str, tipo: str, **campos) -> None:
        """Write ONLY the given columns of her CV or letter, creating it if missing."""
        intrusos = set(campos) - set(_DOCUMENTO)
        if intrusos:
            raise ValueError(f"unknown fields: {sorted(intrusos)}")
        columnas = "".join(f", {k}" for k in campos)
        valores = "".join(f", :{k}" for k in campos)
        cambios = ", ".join(f"{k} = EXCLUDED.{k}" for k in campos)
        self._c.execute(text(
            f"INSERT INTO documentos (usuario_id, candidatura_id, tipo{columnas}) VALUES (:u, :c, :t{valores}) "
            f"ON CONFLICT (candidatura_id, tipo) DO UPDATE SET {cambios} WHERE documentos.usuario_id = :u"),
            {"u": self._u, "c": candidatura, "t": tipo, **campos})

    @staticmethod
    def _sets(campos: dict) -> str:
        intrusos = set(campos) - set(EDITABLES)
        if intrusos:
            raise ValueError(f"not editable: {sorted(intrusos)}")
        return "".join(f", {k} = :{k}" for k in campos)

    def eliminar(self, fila_id) -> bool:
        """Borra la fila personal y deja la huella, con una copia para `restaurar` de la fila y de
        todo lo que el borrado arrastra: candidatura, documentos, eventos y paginas de Notion."""
        fid = _uuid(fila_id)
        if fid is None:
            return False
        # The subqueries read what was there BEFORE the statement: the cascade runs at its end.
        return self._c.execute(text(
            "WITH borrada AS (DELETE FROM ofertas_usuaria ou USING ofertas o "
            "WHERE ou.usuario_id = :u AND ou.id = :i AND o.id = ou.oferta_id "
            "RETURNING ou.usuario_id, o.url_normalizada, to_jsonb(ou) || jsonb_build_object("
            "'_candidaturas', (SELECT COALESCE(jsonb_agg(to_jsonb(ca)), '[]') FROM candidaturas ca "
            "WHERE ca.usuario_id = :u AND ca.oferta_usuaria_id = ou.id), "
            "'_documentos', (SELECT COALESCE(jsonb_agg(to_jsonb(d)), '[]') FROM documentos d "
            "JOIN candidaturas ca ON ca.id = d.candidatura_id AND ca.usuario_id = :u "
            "WHERE d.usuario_id = :u AND ca.oferta_usuaria_id = ou.id), "
            "'_eventos', (SELECT COALESCE(jsonb_agg(to_jsonb(e)), '[]') FROM eventos e "
            "JOIN candidaturas ca ON ca.id = e.candidatura_id AND ca.usuario_id = :u "
            "WHERE e.usuario_id = :u AND ca.oferta_usuaria_id = ou.id), "
            "'_paginas', (SELECT COALESCE(jsonb_agg(n.notion_page_id), '[]') FROM ofertas_notion n "
            "WHERE n.usuario_id = :u AND n.oferta_usuaria_id = ou.id)) AS copia) "
            "INSERT INTO huellas_eliminadas (usuario_id, url_normalizada, copia) "
            "SELECT usuario_id, url_normalizada, copia FROM borrada "
            "ON CONFLICT (usuario_id, url_normalizada) DO UPDATE SET copia = EXCLUDED.copia, eliminada_en = now() "
            "RETURNING 1"), {"u": self._u, "i": fid}).first() is not None

    def huella_de(self, fila_id) -> str | None:
        """The footprint that holds this deleted row, or None. Footprints imported from Notion hold
        no row (no `oferta_id`), so they cannot be restored."""
        fid = _uuid(fila_id)
        if fid is None:
            return None
        return self._c.execute(text(
            "SELECT url_normalizada FROM huellas_eliminadas "
            "WHERE usuario_id = :u AND copia->>'id' = :i AND copia->>'oferta_id' IS NOT NULL"),
            {"u": self._u, "i": fid}).scalar_one_or_none()

    def restaurar(self, url_normalizada: str) -> str | None:
        """Recrea la fila eliminada (mismo id) con lo que colgaba de ella y levanta la huella.
        `None` si no hay huella suya."""
        copia = self._c.execute(text(
            "DELETE FROM huellas_eliminadas WHERE usuario_id = :u AND url_normalizada = :l RETURNING copia"),
            {"u": self._u, "l": url_normalizada}).scalar_one_or_none()
        if copia is None:
            return None
        nueva = str(self._c.execute(text(
            "INSERT INTO ofertas_usuaria SELECT r.* FROM jsonb_populate_record(NULL::ofertas_usuaria, "
            "CAST(:c AS jsonb)) r WHERE r.usuario_id = :u RETURNING id"),
            {"u": self._u, "c": json.dumps(copia)}).scalar_one())
        for sentencia, clave in (  # parents before children
                ("INSERT INTO candidaturas SELECT r.* FROM jsonb_populate_recordset(NULL::candidaturas, "
                 "CAST(:c AS jsonb)) r WHERE r.usuario_id = :u", "_candidaturas"),
                ("INSERT INTO documentos SELECT r.* FROM jsonb_populate_recordset(NULL::documentos, "
                 "CAST(:c AS jsonb)) r WHERE r.usuario_id = :u", "_documentos"),
                ("INSERT INTO eventos SELECT r.* FROM jsonb_populate_recordset(NULL::eventos, "
                 "CAST(:c AS jsonb)) r WHERE r.usuario_id = :u", "_eventos")):
            self._c.execute(text(sentencia), {"u": self._u, "c": json.dumps(copia.get(clave, []))})
        self._c.execute(text(  # deleting left a tombstone (D21): point it back at her row
            "UPDATE ofertas_notion SET usuario_id = :u, oferta_usuaria_id = :i WHERE notion_page_id = ANY(:p) "
            "AND usuario_id IS NULL AND oferta_usuaria_id IS NULL AND NOT ambigua"),
            {"u": self._u, "i": nueva, "p": copia.get("_paginas", [])})
        return nueva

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

    def guardar_cv(self, fila_id, link_cv: str, nombre: str) -> bool:
        """Note the generated CV on her row, replacing an older one. False if the row is not hers."""
        candidatura = self.registrar_candidatura(fila_id)
        if candidatura is None:
            return False
        self._documento(candidatura, "cv", link=link_cv, nombre=nombre)
        return True

    def poner_documentos(self, fila_id, carta: str | None, link_cv: str | None, nombre: str | None) -> bool:
        """Upsert the letter and/or the CV; the application keeps the first date it was given.
        False if the row is not hers."""
        candidatura = self.registrar_candidatura(fila_id)
        if candidatura is None:
            return False
        self._c.execute(text(
            "UPDATE candidaturas SET fecha_envio = COALESCE(fecha_envio, (now() AT TIME ZONE 'Europe/Madrid')::date) "
            "WHERE usuario_id = :u AND id = :c"), {"u": self._u, "c": candidatura})
        self._c.execute(text(  # the rollback export (F1-9) reads `actualizado_en`
            "UPDATE ofertas_usuaria SET actualizado_en = now() WHERE usuario_id = :u AND id = :i"),
            {"u": self._u, "i": _uuid(fila_id)})
        if link_cv:
            self._documento(candidatura, "cv", link=link_cv, nombre=nombre)
        if carta:
            self._documento(candidatura, "carta", texto=carta)
        return True

    def _documento(self, candidatura: str, tipo: str, link=None, nombre=None, texto=None) -> None:
        self._c.execute(text(
            "INSERT INTO documentos (usuario_id, candidatura_id, tipo, link_drive, nombre, texto) "
            "VALUES (:u, :c, :t, :l, :n, :x) ON CONFLICT (candidatura_id, tipo) DO UPDATE SET "
            "link_drive = EXCLUDED.link_drive, nombre = COALESCE(EXCLUDED.nombre, documentos.nombre), "
            "texto = EXCLUDED.texto WHERE documentos.usuario_id = :u"),
            {"u": self._u, "c": candidatura, "t": tipo, "l": link, "n": nombre, "x": texto})

    def leer_varias(self, ids: list) -> list[dict]:
        """Her rows among `ids`, with the catalogue text the match reads."""
        validos = [i for i in map(_uuid, ids) if i]
        filas = self._c.execute(text(
            "SELECT ou.id, ou.correcciones, o.puesto, o.descripcion, o.idioma "
            "FROM ofertas_usuaria ou JOIN ofertas o ON o.id = ou.oferta_id "
            "WHERE ou.usuario_id = :u AND ou.id = ANY(CAST(:i AS uuid[]))"),
            {"u": self._u, "i": validos}).mappings().all()
        return [_fila(f) for f in filas]

    def por_puntuar(self, limite: int = 100) -> list[dict]:
        """Her `Pendiente` rows without a score, oldest first, with the catalogue text."""
        filas = self._c.execute(text(
            "SELECT ou.id, ou.oferta_id, ou.correcciones, o.empresa, o.puesto, o.descripcion, o.ubicacion, "
            "o.modalidad, o.salario_publicado FROM ofertas_usuaria ou JOIN ofertas o ON o.id = ou.oferta_id "
            "WHERE ou.usuario_id = :u AND ou.estado = 'Pendiente' AND ou.encaje IS NULL "
            "ORDER BY ou.creado_en, ou.id LIMIT :n"), {"u": self._u, "n": limite}).mappings().all()
        return [_fila(f) for f in filas]

    def escribir_encaje(self, fila_id, encaje: int, avisos: list[str]) -> bool:
        """Save her score and ADD the warnings (the search may have flagged the row already)."""
        fid = _uuid(fila_id)
        if fid is None:
            return False
        return self._c.execute(text(
            "UPDATE ofertas_usuaria SET encaje = :e, actualizado_en = now(), avisos = avisos || "
            "ARRAY(SELECT a FROM unnest(CAST(:a AS text[])) AS a WHERE a <> ALL(avisos)) "
            "WHERE usuario_id = :u AND id = :i RETURNING 1"),
            {"u": self._u, "i": fid, "e": encaje, "a": list(avisos)}).first() is not None

    def mas_parecida(self, oferta_id, modelo: str, solo_vistas: bool = False) -> tuple[str, float] | None:
        """La oferta de ESTA usuaria mas parecida a `oferta_id` (JOIN con su capa personal, R10).
        `solo_vistas`: solo las ya puntuadas o sobre las que ya actuo."""
        oid = _uuid(oferta_id)
        if oid is None:
            return None
        fila = self._c.execute(text(
            "SELECT e.oferta_id, 1 - (e.vector <=> mia.vector) AS similitud "
            "FROM ofertas_embeddings mia "
            "JOIN ofertas_embeddings e ON e.modelo = mia.modelo AND e.oferta_id <> mia.oferta_id "
            "JOIN ofertas_usuaria ou ON ou.oferta_id = e.oferta_id AND ou.usuario_id = :u "
            "WHERE mia.oferta_id = :o AND mia.modelo = :m "
            "AND (NOT :v OR ou.encaje IS NOT NULL OR ou.estado <> 'Pendiente') "
            "ORDER BY e.vector <=> mia.vector LIMIT 1"),
            {"u": self._u, "o": oid, "m": modelo, "v": solo_vistas}).first()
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
