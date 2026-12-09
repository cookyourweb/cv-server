"""Almacen Postgres del MCP remoto: solicitudes, codigos de un solo uso y tokens (solo hashes).

Funciones sincronas que reciben una conexion de SQLAlchemy: quien llama decide la transaccion
(el proveedor async las ejecuta con `anyio.to_thread`, D14). El reloj siempre llega de fuera.
"""
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import text

from mcp_remoto.oauth_puro import (
    DecisionCodigo,
    DecisionRefresh,
    TokenEmitido,
    decidir_canje_codigo,
    decidir_refresh,
    emitir_token,
)

TTL_ACCESO = timedelta(hours=1)
TTL_REFRESCO = timedelta(days=30)


@dataclass(frozen=True)
class Codigo:
    client_id: str
    redirect_uri: str
    redirect_explicito: bool
    code_challenge: str
    state_cliente: str | None
    alcances: list[str]
    recurso: str
    usuario_id: UUID
    familia_id: UUID | None
    caduca_en: datetime


@dataclass(frozen=True)
class FilaToken:
    hash: str
    familia_id: UUID
    usuario_id: UUID
    client_id: str
    alcances: list[str]
    recurso: str
    caduca_en: datetime


_COLUMNAS_TOKEN = "hash, familia_id, usuario_id, client_id, alcances, recurso, caduca_en"
_COLUMNAS_CODIGO = ("client_id, redirect_uri, redirect_explicito, code_challenge, state_cliente, "
                    "alcances, recurso, usuario_id, familia_id, caduca_en")


def guardar_solicitud(c, *, solicitud_hash: str, client_id: str, redirect_uri: str, redirect_explicito: bool,
                      code_challenge: str, state_cliente: str | None, alcances: list[str], recurso: str,
                      caduca_en: datetime) -> None:
    c.execute(text("""
        INSERT INTO mcp_codigos (solicitud_hash, client_id, redirect_uri, redirect_explicito, code_challenge,
                                 state_cliente, alcances, recurso, caduca_en)
        VALUES (:s, :cl, :ru, :re, :ch, :st, :al, :rec, :ca)"""),
        {"s": solicitud_hash, "cl": client_id, "ru": redirect_uri, "re": redirect_explicito, "ch": code_challenge,
         "st": state_cliente, "al": list(alcances), "rec": recurso, "ca": caduca_en})


@dataclass(frozen=True)
class Solicitud:
    client_id: str
    redirect_uri: str
    state_cliente: str | None


def leer_solicitud(c, solicitud_hash: str, ahora: datetime) -> Solicitud | None:
    """Una solicitud de /authorize que sigue pendiente y vigente (sin gastarla)."""
    fila = c.execute(text("""
        SELECT client_id, redirect_uri, state_cliente FROM mcp_codigos
        WHERE solicitud_hash=:s AND estado='pendiente' AND caduca_en > :a"""), {"s": solicitud_hash, "a": ahora}).first()
    return Solicitud(*fila) if fila else None


def emitir_codigo(c, solicitud_hash: str, usuario_id: UUID, codigo_hash: str, caduca_en: datetime) -> bool:
    """Pasa una solicitud pendiente a `emitido` con su codigo (hash). False si no estaba pendiente."""
    filas = c.execute(text("""
        UPDATE mcp_codigos SET estado='emitido', usuario_id=:u, codigo_hash=:h, caduca_en=:ca
        WHERE solicitud_hash=:s AND estado='pendiente'"""),
        {"s": solicitud_hash, "u": usuario_id, "h": codigo_hash, "ca": caduca_en})
    return filas.rowcount == 1


def revocar_familia(c, familia_id: UUID, ahora: datetime) -> None:
    c.execute(text("UPDATE mcp_tokens SET revocado_en=:a WHERE familia_id=:f AND revocado_en IS NULL"),
              {"a": ahora, "f": familia_id})


def canjear_codigo(c, codigo_hash: str, ahora: datetime) -> Codigo | None:
    """Canje atomico (R8): UN solo UPDATE decide quien gana; el resto recibe None.

    Si el codigo ya estaba canjeado, alguien lo reutiliza: se revocan los tokens de su familia.
    """
    fila = c.execute(text(f"""
        UPDATE mcp_codigos SET estado='canjeado', familia_id=:f
        WHERE codigo_hash=:h AND estado='emitido' AND caduca_en > :a
        RETURNING {_COLUMNAS_CODIGO}"""), {"f": uuid4(), "h": codigo_hash, "a": ahora}).first()
    if fila is not None:
        return Codigo(*fila)
    _revocar_si_reutilizado(c, codigo_hash, ahora)
    return None


def cargar_codigo(c, codigo_hash: str, ahora: datetime) -> Codigo | None:
    """Lee un codigo vigente sin gastarlo. Uno ya canjeado se oculta y revoca su familia."""
    fila = c.execute(text(f"""
        SELECT {_COLUMNAS_CODIGO} FROM mcp_codigos
        WHERE codigo_hash=:h AND estado='emitido' AND caduca_en > :a"""), {"h": codigo_hash, "a": ahora}).first()
    if fila is not None:
        return Codigo(*fila)
    _revocar_si_reutilizado(c, codigo_hash, ahora)
    return None


def _revocar_si_reutilizado(c, codigo_hash: str, ahora: datetime) -> None:
    fila = c.execute(text("SELECT estado, caduca_en, familia_id FROM mcp_codigos WHERE codigo_hash=:h"),
                     {"h": codigo_hash}).first()
    if fila and decidir_canje_codigo(fila.estado, fila.caduca_en, ahora) is DecisionCodigo.REUTILIZADO:
        revocar_familia(c, fila.familia_id, ahora)


def crear_tokens(c, *, usuario_id: UUID, client_id: str, alcances: list[str], recurso: str, familia_id: UUID,
                 ahora: datetime) -> tuple[TokenEmitido, TokenEmitido]:
    """Emite acceso (1 h) y refresco (30 d) de una familia; en la base solo queda el hash."""
    acceso, refresco = emitir_token("acceso"), emitir_token("refresco")
    for emitido, tipo, vida in ((acceso, "acceso", TTL_ACCESO), (refresco, "refresco", TTL_REFRESCO)):
        c.execute(text("""
            INSERT INTO mcp_tokens (hash, tipo, familia_id, usuario_id, client_id, alcances, recurso, caduca_en)
            VALUES (:h, :t, :f, :u, :cl, :al, :r, :ca)"""),
            {"h": emitido.hash, "t": tipo, "f": familia_id, "u": usuario_id, "cl": client_id,
             "al": list(alcances), "r": recurso, "ca": ahora + vida})
    return acceso, refresco


def rotar_refresh(c, hash_: str, ahora: datetime) -> FilaToken | None:
    """Gasta un refresh vigente (R9): un solo UPDATE decide. Uno ya usado delata robo: se revoca la familia."""
    fila = c.execute(text(f"""
        UPDATE mcp_tokens SET usado_en=:a
        WHERE hash=:h AND tipo='refresco' AND usado_en IS NULL AND revocado_en IS NULL AND caduca_en > :a
        RETURNING {_COLUMNAS_TOKEN}"""),
        {"h": hash_, "a": ahora}).first()
    if fila is not None:
        return FilaToken(*fila)
    previa = c.execute(text("SELECT caduca_en, usado_en, revocado_en, familia_id FROM mcp_tokens "
                            "WHERE hash=:h AND tipo='refresco'"), {"h": hash_}).first()
    if previa and decidir_refresh(previa.caduca_en, previa.usado_en, previa.revocado_en,
                                  ahora) is DecisionRefresh.REVOCAR_FAMILIA:
        revocar_familia(c, previa.familia_id, ahora)
    return None


def leer_refresh(c, hash_: str) -> FilaToken | None:
    """Fila de un refresh sea cual sea su estado: gastarlo y detectar su reuso lo decide `rotar_refresh`."""
    fila = c.execute(text(f"SELECT {_COLUMNAS_TOKEN} FROM mcp_tokens WHERE hash=:h AND tipo='refresco'"),
                     {"h": hash_}).first()
    return FilaToken(*fila) if fila else None


def leer_acceso(c, hash_: str, ahora: datetime) -> FilaToken | None:
    """Un access token solo existe si es de acceso, no esta revocado y no ha caducado (R6)."""
    fila = c.execute(text(f"""
        SELECT {_COLUMNAS_TOKEN} FROM mcp_tokens
        WHERE hash=:h AND tipo='acceso' AND revocado_en IS NULL AND caduca_en > :a"""),
        {"h": hash_, "a": ahora}).first()
    return FilaToken(*fila) if fila else None


def revocar_por_token(c, hash_: str, ahora: datetime) -> None:
    """RFC 7009: revocar cualquiera de los dos tokens revoca toda su familia."""
    c.execute(text("""
        UPDATE mcp_tokens SET revocado_en=:a WHERE revocado_en IS NULL
        AND familia_id = (SELECT familia_id FROM mcp_tokens WHERE hash=:h)"""), {"a": ahora, "h": hash_})


def guardar_cliente_dcr(c, metadatos: dict) -> None:
    """Guarda un cliente registrado dinamicamente (publico: no hay secreto que guardar)."""
    c.execute(text("INSERT INTO mcp_clientes (client_id, origen, metadatos) VALUES (:id, 'dcr', CAST(:m AS jsonb))"),
              {"id": metadatos["client_id"], "m": json.dumps(metadatos)})


def leer_cliente_dcr(c, client_id: str) -> dict | None:
    return c.execute(text("SELECT metadatos FROM mcp_clientes WHERE client_id = :id AND origen = 'dcr'"),
                     {"id": client_id}).scalar()
