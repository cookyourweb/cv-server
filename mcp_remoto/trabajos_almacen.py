"""Acceso a `trabajos_cv`: estados, una sola reserva y barrido (R22, R23, R24, R27).

Funciones sincronas que reciben una conexion de SQLAlchemy: quien llama decide la
transaccion. El reloj siempre llega de fuera. La descripcion de la oferta NO se guarda:
aqui solo viven la huella HMAC y el resultado (link, idioma, avisos).
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import text

ACTIVOS = ("en_cola", "generando")

RETENCION_LISTO = timedelta(days=7)
RETENCION_OTROS = timedelta(hours=24)

_COLUMNAS = ("id, usuario_id, client_id, huella, estado, empresa, puesto, idioma, reserva_id, "
             "resultado, error_codigo, instancia, latido, creado_en, terminado_en")


@dataclass(frozen=True)
class Trabajo:
    id: UUID
    usuario_id: UUID
    client_id: str
    huella: str
    estado: str
    empresa: str | None
    puesto: str | None
    idioma: str | None
    reserva_id: UUID | None
    resultado: dict | None
    error_codigo: str | None
    instancia: str | None
    latido: datetime | None
    creado_en: datetime
    terminado_en: datetime | None


def crear(c, *, usuario_id, client_id: str, huella: str, empresa: str, puesto: str, idioma: str,
          instancia: str, ahora: datetime) -> UUID | None:
    """Crea el trabajo `en_cola`. None si ya hay uno en vuelo con la misma huella.

    El indice unico parcial lo decide la base de datos, no una consulta previa: dos
    peticiones a la vez no pueden abrir dos trabajos (ni cobrar dos veces).
    """
    return c.execute(text("""
        INSERT INTO trabajos_cv (usuario_id, client_id, huella, empresa, puesto, idioma,
                                 instancia, latido, creado_en)
        VALUES (:u, :cl, :h, :e, :p, :i, :inst, :a, :a)
        ON CONFLICT (usuario_id, huella) WHERE estado IN ('en_cola', 'generando') DO NOTHING
        RETURNING id"""),
        {"u": usuario_id, "cl": client_id, "h": huella, "e": empresa, "p": puesto, "i": idioma,
         "inst": instancia, "a": ahora}).scalar_one_or_none()


def leer(c, trabajo_id, usuario_id=None) -> Trabajo | None:
    """Un trabajo por id. Con `usuario_id`, un id ajeno se comporta como inexistente (IDOR)."""
    if usuario_id is None:
        fila = c.execute(text(f"SELECT {_COLUMNAS} FROM trabajos_cv WHERE id=:i"),
                         {"i": trabajo_id}).first()
    else:
        fila = c.execute(text(f"SELECT {_COLUMNAS} FROM trabajos_cv WHERE id=:i AND usuario_id=:u"),
                         {"i": trabajo_id, "u": usuario_id}).first()
    return Trabajo(*fila) if fila else None


def recientes(c, usuario_id, desde: datetime, limite: int = 5) -> list[Trabajo]:
    """Los ultimos trabajos de ESTA usuaria desde `desde` (`consultar_cv` sin id, R19)."""
    filas = c.execute(text(f"""
        SELECT {_COLUMNAS} FROM trabajos_cv
        WHERE usuario_id=:u AND creado_en >= :d
        ORDER BY creado_en DESC LIMIT :n"""), {"u": usuario_id, "d": desde, "n": limite}).all()
    return [Trabajo(*f) for f in filas]


def en_vuelo(c, usuario_id, huella: str) -> Trabajo | None:
    fila = c.execute(text(f"""
        SELECT {_COLUMNAS} FROM trabajos_cv
        WHERE usuario_id=:u AND huella=:h AND estado IN ('en_cola', 'generando')
        ORDER BY creado_en DESC LIMIT 1"""), {"u": usuario_id, "h": huella}).first()
    return Trabajo(*fila) if fila else None


def listo_reciente(c, usuario_id, huella: str, desde: datetime) -> Trabajo | None:
    """Resultado guardado que se puede devolver sin volver a cobrar (ventana de 30 min)."""
    fila = c.execute(text(f"""
        SELECT {_COLUMNAS} FROM trabajos_cv
        WHERE usuario_id=:u AND huella=:h AND estado='listo' AND terminado_en >= :d
        ORDER BY terminado_en DESC LIMIT 1"""), {"u": usuario_id, "h": huella, "d": desde}).first()
    return Trabajo(*fila) if fila else None


def marcar_generando(c, trabajo_id, instancia: str, ahora: datetime) -> bool:
    filas = c.execute(text("""
        UPDATE trabajos_cv SET estado='generando', instancia=:inst, latido=:a
        WHERE id=:i AND estado='en_cola'"""), {"i": trabajo_id, "inst": instancia, "a": ahora})
    return filas.rowcount == 1


def latir_instancia(c, instancia: str, ahora: datetime) -> int:
    """Latido de los trabajos activos de ESTE proceso. Los de otra instancia no se tocan."""
    filas = c.execute(text("""
        UPDATE trabajos_cv SET latido=:a
        WHERE instancia=:inst AND estado IN ('en_cola', 'generando')"""),
        {"inst": instancia, "a": ahora})
    return filas.rowcount


def guardar_reserva(c, trabajo_id, reserva_id) -> bool:
    """Guarda el id de la reserva UNA vez (R24). False si el trabajo ya tenia otra."""
    filas = c.execute(text("""
        UPDATE trabajos_cv SET reserva_id=:r WHERE id=:i AND reserva_id IS NULL"""),
        {"i": trabajo_id, "r": reserva_id})
    return filas.rowcount == 1


def marcar_listo(c, trabajo_id, resultado: dict, ahora: datetime) -> bool:
    """Solo un trabajo aun activo pasa a `listo`: uno ya interrumpido no resucita."""
    filas = c.execute(text("""
        UPDATE trabajos_cv SET estado='listo', resultado=CAST(:r AS jsonb),
                              terminado_en=:a, latido=:a
        WHERE id=:i AND estado IN ('en_cola', 'generando')"""),
        {"i": trabajo_id, "r": _json(resultado), "a": ahora})
    return filas.rowcount == 1


def marcar_fallido(c, trabajo_id, error_codigo: str, ahora: datetime) -> bool:
    filas = c.execute(text("""
        UPDATE trabajos_cv SET estado='fallido', error_codigo=:e, terminado_en=:a
        WHERE id=:i AND estado IN ('en_cola', 'generando')"""),
        {"i": trabajo_id, "e": error_codigo, "a": ahora})
    return filas.rowcount == 1


def marcar_rechazado(c, trabajo_id, error_codigo: str, se_renueva: str | None, ahora: datetime) -> bool:
    """Rechazo de cuota (`cuota`) o de tope global (`tope`): no es un fallo, R32 lo distingue.

    La fecha de renovacion viaja en `resultado` para poder decirsela a la usuaria al consultar.
    """
    resultado = _json({"se_renueva": se_renueva}) if se_renueva else None
    filas = c.execute(text("""
        UPDATE trabajos_cv SET estado='rechazado', error_codigo=:e,
                               resultado=CAST(:r AS jsonb), terminado_en=:a
        WHERE id=:i AND estado IN ('en_cola', 'generando')"""),
        {"i": trabajo_id, "e": error_codigo, "r": resultado, "a": ahora})
    return filas.rowcount == 1


def interrumpir_instancia(c, instancia: str, ahora: datetime) -> list[tuple[UUID, UUID | None]]:
    """Apagado (SIGTERM o fin del lifespan): los activos de ESTE proceso se interrumpen.

    Devuelve (trabajo_id, reserva_id) para que quien llama cierre las reservas.
    """
    filas = c.execute(text("""
        UPDATE trabajos_cv SET estado='interrumpido', terminado_en=:a
        WHERE instancia=:inst AND estado IN ('en_cola', 'generando')
        RETURNING id, reserva_id"""), {"inst": instancia, "a": ahora}).all()
    return [(f.id, f.reserva_id) for f in filas]


def interrumpir_caducados(c, ahora: datetime, caducado_antes: datetime) -> list[tuple[UUID, UUID | None]]:
    """Barrido al arrancar: solo los que llevan mas de 3 min sin latido (R27).

    Un despliegue solapado deja la instancia vieja latiendo: sus trabajos no se tocan.
    """
    filas = c.execute(text("""
        UPDATE trabajos_cv SET estado='interrumpido', terminado_en=:a
        WHERE estado IN ('en_cola', 'generando') AND COALESCE(latido, creado_en) < :antes
        RETURNING id, reserva_id"""), {"a": ahora, "antes": caducado_antes}).all()
    return [(f.id, f.reserva_id) for f in filas]


def borrar_vencidos(c, ahora: datetime) -> int:
    """Retencion (R28): `listo` 7 dias; `fallido`, `rechazado` e `interrumpido` 24 h. Nunca borra un activo.

    Es la limpieza perezosa: corre dentro de `pedir`/`consultar`/`recientes`, sin tarea aparte.
    """
    return c.execute(text("""
        DELETE FROM trabajos_cv
        WHERE (estado = 'listo' AND terminado_en < :listo)
           OR (estado IN ('fallido', 'rechazado', 'interrumpido') AND terminado_en < :otros)"""),
        {"listo": ahora - RETENCION_LISTO, "otros": ahora - RETENCION_OTROS}).rowcount


def _json(datos: dict) -> str:
    import json
    return json.dumps(datos)
