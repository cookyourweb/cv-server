"""Catalogo global de ofertas (F1-3, D3/D5): una fila por URL normalizada, sin dueno.

El catalogo NO tiene listados: se llega a una oferta por su clave (URL) o por su id, nunca
enumerando (R7). Lo personal (estado, notas, encaje) vive en `ofertas_usuaria` y se lee con
`RepositorioCandidaturas`. Nada aqui hace commit: la conexion es del llamador.
"""
import hashlib
import json
import uuid
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import text

import vectores

_RASTREO = {"fbclid", "gclid", "msclkid", "ref", "refid", "trk", "trackingid", "mc_cid", "mc_eid"}
# Parameters that only track the visit on one job site. Adzuna's `se` is a session code that
# changes on every API call, so the same offer came back as new every day (1-2 Jan 2027).
_RASTREO_POR_SITIO = {"adzuna.": {"se"}}
_COLUMNAS = ("url", "descripcion", "ubicacion", "modalidad", "salario_publicado", "tipo_contrato",
             "idioma", "fuente", "fecha_publicacion", "contacto_nombre", "contacto_email",
             "contacto_telefono")


def normalizar_url(url, identidad: str = "") -> str:
    """Clave estable de una oferta: minusculas (esquema, host y ruta), sin `www.`, fragmento ni
    rastreo, query ordenada, sin barra final. Sin URL: `sin-url:` + sha256 de la identidad."""
    limpia = (url or "").strip()
    if not limpia:
        return "sin-url:" + hashlib.sha256(identidad.encode()).hexdigest()
    partes = urlsplit(limpia)
    host = (partes.hostname or "").lower().removeprefix("www.")
    if partes.port:
        host = f"{host}:{partes.port}"
    del_sitio = {p for sitio, ps in _RASTREO_POR_SITIO.items() if host.startswith(sitio) for p in ps}
    query = sorted((k, v) for k, v in parse_qsl(partes.query, keep_blank_values=True)
                   if not k.lower().startswith("utm_") and k.lower() not in _RASTREO | del_sitio)
    return urlunsplit((partes.scheme.lower(), host, partes.path.lower().rstrip("/"), urlencode(query), ""))


def _como_uuid(valor):
    try:
        return str(uuid.UUID(str(valor)))
    except ValueError:
        return None


class CatalogoOfertas:
    def __init__(self, conexion):
        self._c = conexion

    def obtener_o_crear(self, url, empresa: str, puesto: str, **campos) -> tuple[str, bool]:
        """(id, nueva). Idempotente: la misma URL normalizada devuelve siempre la misma fila y
        gana la primera que escribio (los datos de otra usuaria no la reescriben)."""
        clave = normalizar_url(url, f"{empresa}|{puesto}")
        extra = {k: v for k, v in campos.items() if k in _COLUMNAS and k != "url"}
        columnas = ", ".join(["url_normalizada", "url", "empresa", "puesto", *extra])
        valores = ", ".join(f":{n}" for n in ["clave", "url", "empresa", "puesto", *extra])
        nuevo = self._c.execute(
            text(f"INSERT INTO ofertas ({columnas}) VALUES ({valores}) "
                 "ON CONFLICT (url_normalizada) DO NOTHING RETURNING id"),
            {"clave": clave, "url": (url or "").strip() or None, "empresa": empresa,
             "puesto": puesto, **extra}).scalar_one_or_none()
        if nuevo is not None:
            return str(nuevo), True
        existente = self._c.execute(text("SELECT id FROM ofertas WHERE url_normalizada = :k"),
                                    {"k": clave}).scalar_one()
        return str(existente), False

    def huella_de_vector(self, oferta_id, modelo: str) -> str | None:
        """Fingerprint of the text embedded for this offer and model (D7), or None."""
        return self._c.execute(text("SELECT huella FROM ofertas_embeddings WHERE oferta_id = :o AND modelo = :m"),
                               {"o": str(oferta_id), "m": modelo}).scalar_one_or_none()

    def vector(self, oferta_id, modelo: str) -> tuple[str, list[float]] | None:
        """(fingerprint, vector) stored for this offer and model, or None."""
        fila = self._c.execute(text("SELECT huella, CAST(vector AS text) AS v FROM ofertas_embeddings "
                                    "WHERE oferta_id = :o AND modelo = :m"),
                               {"o": str(oferta_id), "m": modelo}).first()
        return None if fila is None else (fila.huella, json.loads(fila.v))

    def guardar_vector(self, oferta_id, modelo: str, huella: str, vector: list[float]) -> None:
        """One vector per offer and model, shared by everybody who has the offer (R19)."""
        self._c.execute(text(
            "INSERT INTO ofertas_embeddings (oferta_id, modelo, huella, vector) "
            "VALUES (:o, :m, :h, CAST(:v AS vector)) ON CONFLICT (oferta_id, modelo) DO UPDATE SET "
            "huella = EXCLUDED.huella, vector = EXCLUDED.vector, creado_en = now()"),
            {"o": str(oferta_id), "m": modelo, "h": huella, "v": vectores.literal(vector)})

    def leer(self, oferta_id) -> dict | None:
        """La fila del catalogo por id; un id mal formado cuenta como inexistente."""
        id_ok = _como_uuid(oferta_id)
        if id_ok is None:
            return None
        fila = self._c.execute(text("SELECT * FROM ofertas WHERE id = :i"), {"i": id_ok}).mappings().first()
        return None if fila is None else dict(fila)
