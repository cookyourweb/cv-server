"""mcp_remoto.trabajos_almacen contra el PostgreSQL local.

R22/R23/R24/R27: estados, un solo trabajo en vuelo por (usuaria, huella), a lo sumo
una reserva, latido, barrido por latido caducado y solo la instancia que se apaga.
"""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from mcp_remoto import trabajos_almacen as almacen
from test_migracion_0001 import _usuario, c, motor  # noqa: F401

pytestmark = pytest.mark.bd

AHORA = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
INSTANCIA = "inst-1"


def _crear(c, uid, huella="h1", instancia=INSTANCIA, ahora=AHORA):  # noqa: F811
    return almacen.crear(c, usuario_id=uid, client_id="cli", huella=huella, empresa="NIQ",
                         puesto="Backend", idioma="es", instancia=instancia, ahora=ahora)


def _reserva(c, uid):  # noqa: F811
    return c.execute(text(
        "INSERT INTO gastos_generacion (usuario_id, tipo, modelo, unidades, estado, coste_estimado) "
        "VALUES (:u, 'cv', 'm', 0.7, 'reservada', 0.01) RETURNING id"), {"u": uid}).scalar_one()


def _estado_reserva(c, rid):  # noqa: F811
    return c.execute(text("SELECT estado FROM gastos_generacion WHERE id=:i"), {"i": rid}).scalar_one()


def test_crear_guarda_el_estado_inicial_con_latido_y_su_id(c):
    uid = _usuario(c)
    trabajo_id = _crear(c, uid)
    t = almacen.leer(c, trabajo_id, usuario_id=uid)
    assert (t.estado, t.empresa, t.puesto, t.idioma) == ("en_cola", "NIQ", "Backend", "es")
    assert t.instancia == INSTANCIA and t.latido == AHORA and t.creado_en == AHORA
    assert t.usuario_id == uid and t.reserva_id is None and t.resultado is None


def test_una_segunda_peticion_en_vuelo_no_crea_otra_fila(c):
    uid = _usuario(c)
    primero = _crear(c, uid, huella="misma")
    assert _crear(c, uid, huella="misma") is None
    otra = _crear(c, uid, huella="otra")
    assert otra is not None and otra != primero
    assert c.execute(text("SELECT count(*) FROM trabajos_cv")).scalar_one() == 2


def test_un_trabajo_ajeno_no_se_lee(c):
    duena, otra = _usuario(c), _usuario(c)
    trabajo_id = _crear(c, duena)
    assert almacen.leer(c, trabajo_id, usuario_id=otra) is None
    assert almacen.leer(c, trabajo_id, usuario_id=duena).id == trabajo_id


def test_leer_exige_la_usuaria_y_solo_por_nombre(c):
    """`leer` saltaba el filtro de duena si no se pasaba `usuario_id` (IDOR a un argumento olvidado)."""
    duena = _usuario(c)
    trabajo_id = _crear(c, duena)
    with pytest.raises(TypeError):
        almacen.leer(c, trabajo_id)
    with pytest.raises(TypeError):
        almacen.leer(c, trabajo_id, duena)
    assert almacen.leer(c, trabajo_id, usuario_id=duena).id == trabajo_id


def test_la_reserva_se_guarda_una_sola_vez(c):
    uid = _usuario(c)
    trabajo_id = _crear(c, uid)
    primera, segunda = _reserva(c, uid), _reserva(c, uid)
    assert almacen.guardar_reserva(c, trabajo_id, primera) is True
    assert almacen.guardar_reserva(c, trabajo_id, segunda) is False
    assert almacen.leer(c, trabajo_id, usuario_id=uid).reserva_id == primera


def test_pasar_a_generando_y_a_listo_con_su_resultado(c):
    uid = _usuario(c)
    trabajo_id = _crear(c, uid)
    resultado = {"link": "https://drive/1", "idioma": "es", "avisos": []}
    assert almacen.marcar_generando(c, trabajo_id, INSTANCIA, AHORA) is True
    assert almacen.marcar_listo(c, trabajo_id, resultado, AHORA) is True
    t = almacen.leer(c, trabajo_id, usuario_id=uid)
    assert t.estado == "listo" and t.resultado == resultado and t.terminado_en == AHORA
    assert almacen.marcar_listo(c, trabajo_id, resultado, AHORA) is False


def test_un_trabajo_en_vuelo_no_pasa_a_listo_tras_ser_interrumpido(c):
    uid = _usuario(c)
    trabajo_id = _crear(c, uid)
    almacen.marcar_generando(c, trabajo_id, INSTANCIA, AHORA)
    almacen.interrumpir_instancia(c, INSTANCIA, AHORA)
    assert almacen.marcar_listo(c, trabajo_id, {"link": "x"}, AHORA) is False
    assert almacen.leer(c, trabajo_id, usuario_id=uid).estado == "interrumpido"


def test_listo_reciente_solo_dentro_de_la_ventana(c):
    uid = _usuario(c)
    viejo = _crear(c, uid, huella="viejo")
    almacen.marcar_generando(c, viejo, INSTANCIA, AHORA - timedelta(minutes=31))
    almacen.marcar_listo(c, viejo, {"link": "v"}, AHORA - timedelta(minutes=31))
    reciente = _crear(c, uid, huella="reciente")
    almacen.marcar_generando(c, reciente, INSTANCIA, AHORA - timedelta(minutes=5))
    almacen.marcar_listo(c, reciente, {"link": "r"}, AHORA - timedelta(minutes=5))
    desde = AHORA - timedelta(minutes=30)
    assert almacen.listo_reciente(c, uid, "viejo", desde) is None
    assert almacen.listo_reciente(c, uid, "reciente", desde).resultado == {"link": "r"}


def test_latir_solo_toca_los_trabajos_activos_de_su_instancia(c):
    uid = _usuario(c)
    propio = _crear(c, uid, huella="propio")
    ajeno = _crear(c, uid, huella="ajeno", instancia="inst-2")
    listo = _crear(c, uid, huella="listo")
    almacen.marcar_generando(c, listo, INSTANCIA, AHORA)
    almacen.marcar_listo(c, listo, {"link": "x"}, AHORA)
    assert almacen.latir_instancia(c, INSTANCIA, AHORA + timedelta(seconds=30)) == 1
    assert almacen.leer(c, propio, usuario_id=uid).latido == AHORA + timedelta(seconds=30)
    assert almacen.leer(c, ajeno, usuario_id=uid).latido == AHORA
    assert almacen.leer(c, listo, usuario_id=uid).latido == AHORA


def test_el_barrido_interrumpe_solo_el_latido_caducado(c):
    uid = _usuario(c)
    caduco = _crear(c, uid, huella="caduco", ahora=AHORA - timedelta(minutes=4))
    fresco = _crear(c, uid, huella="fresco", ahora=AHORA - timedelta(minutes=1))
    rid = _reserva(c, uid)
    almacen.guardar_reserva(c, caduco, rid)
    tocados = almacen.interrumpir_caducados(c, AHORA, AHORA - timedelta(minutes=3))
    assert tocados == [(caduco, rid)]
    assert almacen.leer(c, caduco, usuario_id=uid).estado == "interrumpido"
    assert almacen.leer(c, fresco, usuario_id=uid).estado == "en_cola"


def test_la_parada_interrumpe_solo_sus_trabajos_y_devuelve_sus_reservas(c):
    uid = _usuario(c)
    suyo = _crear(c, uid, huella="suyo")
    ajeno = _crear(c, uid, huella="ajeno", instancia="inst-2")
    rid = _reserva(c, uid)
    almacen.guardar_reserva(c, suyo, rid)
    assert almacen.interrumpir_instancia(c, INSTANCIA, AHORA) == [(suyo, rid)]
    assert almacen.leer(c, suyo, usuario_id=uid).estado == "interrumpido"
    assert almacen.leer(c, ajeno, usuario_id=uid).estado == "en_cola"
    assert _estado_reserva(c, rid) == "reservada"


def test_marcar_fallido_guarda_el_codigo_sin_tocar_la_reserva(c):
    uid = _usuario(c)
    trabajo_id = _crear(c, uid)
    rid = _reserva(c, uid)
    almacen.guardar_reserva(c, trabajo_id, rid)
    assert almacen.marcar_fallido(c, trabajo_id, "drive", AHORA) is True
    t = almacen.leer(c, trabajo_id, usuario_id=uid)
    assert (t.estado, t.error_codigo, t.terminado_en) == ("fallido", "drive", AHORA)
    assert _estado_reserva(c, rid) == "reservada"


# --- recientes: `consultar_cv` sin id (R19) -------------------------------------------------------
def test_recientes_devuelve_solo_los_de_la_usuaria_dentro_de_la_ventana_y_los_mas_nuevos_primero(c):
    uid, otra = _usuario(c), _usuario(c)
    viejo = _crear(c, uid, "viejo", ahora=AHORA - timedelta(hours=49))
    a = _crear(c, uid, "a", ahora=AHORA - timedelta(hours=3))
    b = _crear(c, uid, "b", ahora=AHORA - timedelta(hours=1))
    ajeno = _crear(c, otra, "x", ahora=AHORA - timedelta(hours=1))
    ids = [t.id for t in almacen.recientes(c, uid, AHORA - timedelta(hours=48))]
    assert ids == [b, a] and viejo not in ids and ajeno not in ids


def test_recientes_respeta_el_limite(c):
    uid = _usuario(c)
    for i in range(7):
        _crear(c, uid, f"h{i}", ahora=AHORA - timedelta(minutes=i))
    assert len(almacen.recientes(c, uid, AHORA - timedelta(hours=48))) == 5
    assert len(almacen.recientes(c, uid, AHORA - timedelta(hours=48), limite=2)) == 2
