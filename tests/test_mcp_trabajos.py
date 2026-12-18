"""Servicio de trabajos (R23, R24, R27): mismo id sin doble cobro, una reserva, barrido.

Hermetico: la conexion de la prueba no se cierra (nullcontext) y `cerrar` es un registrador
en memoria; la devolucion real de unidades ya la prueba `test_mcp_cuota_trabajo.py` (J2a).
"""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from mcp_remoto import trabajos_almacen as almacen
from mcp_remoto.ejecutor import Ocupado
from mcp_remoto.trabajos import Trabajos, _codigo_de_error
from test_migracion_0001 import _usuario, c, motor  # noqa: F401

pytestmark = pytest.mark.bd

AHORA = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
INSTANCIA = "inst-1"
ENTRADA = dict(email="vero@example.com", empresa="NIQ", puesto="Backend",
               descripcion="Backend Python con FastAPI", idioma="es")


class EnLinea:
    """Ejecutor falso: corre el trabajo en el mismo hilo, o solo lo apunta."""

    def __init__(self, correr=None, lleno=False):
        self.ids, self.correr, self.lleno = [], correr, lleno

    def encolar(self, trabajo_id):
        if self.lleno:
            raise Ocupado("cola llena")
        self.ids.append(trabajo_id)
        if self.correr is not None:
            self.correr(trabajo_id)

    def parar(self, **_):
        pass


class Registro:
    def __init__(self):
        self.llamadas = []

    def __call__(self, reserva_id):
        self.llamadas.append(reserva_id)
        return True


@pytest.fixture(autouse=True)
def _clave(monkeypatch):
    monkeypatch.setenv("MCP_HUELLA_SECRETO", "clave-de-pruebas")


def _reserva(c, uid):  # noqa: F811
    return c.execute(text(
        "INSERT INTO gastos_generacion (usuario_id, tipo, modelo, unidades, estado, coste_estimado) "
        "VALUES (:u, 'cv', 'm', 0.7, 'reservada', 0.01) RETURNING id"), {"u": uid}).scalar_one()


def _servicio(c, generar, ejecutor, cerrar=None, **extra):  # noqa: F811
    servicio = Trabajos(lambda: nullcontext(c), ejecutor, generar=generar, cerrar=cerrar or Registro(),
                        ahora=lambda: AHORA, instancia=INSTANCIA, **extra)
    if isinstance(ejecutor, EnLinea) and ejecutor.correr is None:
        ejecutor.correr = servicio._ejecutar
    return servicio


def _quedan_en_cola():
    return EnLinea(correr=lambda _id: None)


def _ok(rid, resultado=None):
    def generar(_entrada, al_reservar):
        al_reservar(rid)
        return resultado or {"link": "https://drive/1", "idioma": "es", "avisos": []}
    return generar


def _no_debe_generarse():
    vistos = []

    def generar(entrada, _al_reservar):
        vistos.append(entrada)
        return {}
    return generar, vistos


def _pedir(servicio, uid, **extra):
    return servicio.pedir(**{**ENTRADA, **extra}, usuario_id=uid, client_id="cli")


def _crear_listo(c, uid, huella, terminado_en, link):
    trabajo_id = almacen.crear(c, usuario_id=uid, client_id="cli", huella=huella, empresa="NIQ",
                               puesto="Backend", idioma="es", instancia=INSTANCIA, ahora=terminado_en)
    almacen.marcar_generando(c, trabajo_id, INSTANCIA, terminado_en)
    almacen.marcar_listo(c, trabajo_id, {"link": link}, terminado_en)
    return trabajo_id


def test_misma_entrada_en_vuelo_da_el_mismo_id_y_una_sola_fila(c):
    uid = _usuario(c)
    ejecutor = _quedan_en_cola()
    servicio = _servicio(c, lambda _e, _a: None, ejecutor)

    primero = _pedir(servicio, uid)
    segundo = _pedir(servicio, uid)

    assert primero.nuevo is True and primero.repetido is False
    assert segundo.trabajo.id == primero.trabajo.id
    assert segundo.nuevo is False and segundo.repetido is False
    assert ejecutor.ids == [primero.trabajo.id]
    assert c.execute(text("SELECT count(*) FROM trabajos_cv")).scalar_one() == 1


def test_otro_puesto_es_un_trabajo_nuevo(c):
    uid = _usuario(c)
    ejecutor = _quedan_en_cola()
    servicio = _servicio(c, lambda _e, _a: None, ejecutor)
    primero = _pedir(servicio, uid)
    segundo = _pedir(servicio, uid, puesto="Frontend")
    assert primero.trabajo.id != segundo.trabajo.id
    assert len(ejecutor.ids) == 2


def test_un_resultado_guardado_se_devuelve_sin_cobrar_ni_encolar(c):
    uid = _usuario(c)
    generar, vistos = _no_debe_generarse()
    viejo = _crear_listo(c, uid, _huella(uid), AHORA - timedelta(minutes=5), "https://drive/viejo")
    ejecutor = EnLinea()
    servicio = _servicio(c, generar, ejecutor)

    pedido = _pedir(servicio, uid)

    assert pedido.repetido is True and pedido.trabajo.id == viejo
    assert pedido.trabajo.resultado == {"link": "https://drive/viejo"}
    assert ejecutor.ids == [] and vistos == []
    assert c.execute(text("SELECT count(*) FROM trabajos_cv")).scalar_one() == 1


def test_un_resultado_de_hace_mas_de_30_minutos_es_un_trabajo_nuevo(c):
    uid = _usuario(c)
    generar, vistos = _no_debe_generarse()
    viejo = _crear_listo(c, uid, _huella(uid), AHORA - timedelta(minutes=31), "https://drive/viejo")
    ejecutor = _quedan_en_cola()
    servicio = _servicio(c, generar, ejecutor)

    pedido = _pedir(servicio, uid)

    assert pedido.trabajo.id != viejo and pedido.nuevo is True
    assert len(ejecutor.ids) == 1 and vistos == []


def test_el_trabajo_guarda_su_unica_reserva_y_el_resultado(c):
    uid = _usuario(c)
    rid = _reserva(c, uid)
    servicio = _servicio(c, _ok(rid, {"link": "https://drive/ok"}), EnLinea())

    pedido = _pedir(servicio, uid)

    assert pedido.trabajo.estado == "listo"
    assert pedido.trabajo.reserva_id == rid
    assert pedido.trabajo.resultado == {"link": "https://drive/ok"}


def test_un_fallo_tras_el_modelo_cierra_la_reserva_una_sola_vez(c):
    uid = _usuario(c)
    rid = _reserva(c, uid)
    registro = Registro()

    def falla(_entrada, al_reservar):
        al_reservar(rid)
        raise _Fallo(500)

    servicio = _servicio(c, falla, EnLinea(), cerrar=registro)
    pedido = _pedir(servicio, uid)

    assert (pedido.trabajo.estado, pedido.trabajo.error_codigo) == ("fallido", "drive")
    assert pedido.trabajo.reserva_id == rid
    assert registro.llamadas == [rid]


def test_un_fallo_antes_del_modelo_no_tiene_reserva_que_cerrar(c):
    # Fallo que NO es de cuota (Drive, 500): sigue siendo `fallido`.
    uid = _usuario(c)
    registro = Registro()
    servicio = _servicio(c, lambda _e, _a: (_ for _ in ()).throw(_Fallo(500)), EnLinea(), cerrar=registro)
    pedido = _pedir(servicio, uid)
    assert (pedido.trabajo.estado, pedido.trabajo.error_codigo) == ("fallido", "drive")
    assert pedido.trabajo.reserva_id is None and registro.llamadas == []


def test_un_rechazo_de_cuota_queda_rechazado_con_su_fecha_de_renovacion(c):
    uid = _usuario(c)
    registro = Registro()
    fallo = _Fallo(429, {"motivo": "cuota", "se_renueva": "2030-02-01"})
    servicio = _servicio(c, lambda _e, _a: (_ for _ in ()).throw(fallo), EnLinea(), cerrar=registro)
    t = _pedir(servicio, uid).trabajo
    assert (t.estado, t.error_codigo, t.resultado) == ("rechazado", "cuota", {"se_renueva": "2030-02-01"})
    assert t.reserva_id is None and registro.llamadas == []


def test_un_rechazo_por_tope_global_queda_rechazado_con_codigo_tope(c):
    uid = _usuario(c)
    fallo = _Fallo(429, {"motivo": "tope", "se_renueva": "2030-02-01"})
    servicio = _servicio(c, lambda _e, _a: (_ for _ in ()).throw(fallo), EnLinea())
    t = _pedir(servicio, uid).trabajo
    assert (t.estado, t.error_codigo) == ("rechazado", "tope")


def test_un_rechazo_ya_cerrado_no_se_pisa_con_fallido(c):
    uid = _usuario(c)
    tid = almacen.crear(c, usuario_id=uid, client_id="cli", huella="h", empresa="X", puesto="Y",
                        idioma="es", instancia=INSTANCIA, ahora=AHORA)
    assert almacen.marcar_rechazado(c, tid, "cuota", None, AHORA) is True
    assert almacen.marcar_fallido(c, tid, "interno", AHORA) is False
    assert almacen.marcar_rechazado(c, tid, "tope", None, AHORA) is False


def test_si_la_cola_esta_llena_el_trabajo_queda_fallido_y_no_se_encola(c):
    uid = _usuario(c)
    generar, vistos = _no_debe_generarse()
    ejecutor = EnLinea(lleno=True)
    servicio = _servicio(c, generar, ejecutor)
    with pytest.raises(Ocupado):
        _pedir(servicio, uid)
    assert c.execute(text("SELECT estado, error_codigo FROM trabajos_cv")).first() == ("fallido", "ocupado")
    assert ejecutor.ids == [] and vistos == []


def test_parar_interrumpe_sus_trabajos_devuelve_unidades_y_no_toca_los_ajenos(c):
    uid = _usuario(c)
    rid = _reserva(c, uid)
    registro = Registro()
    servicio = _servicio(c, lambda _e, _a: None, _quedan_en_cola(), cerrar=registro)
    suyo = _pedir(servicio, uid).trabajo.id
    almacen.guardar_reserva(c, suyo, rid)
    ajeno = almacen.crear(c, usuario_id=uid, client_id="cli", huella="ajena", empresa="X", puesto="Y",
                          idioma="es", instancia="inst-2", ahora=AHORA)

    servicio.parar()

    assert almacen.leer(c, suyo, usuario_id=uid).estado == "interrumpido"
    assert almacen.leer(c, ajeno, usuario_id=uid).estado == "en_cola"
    assert registro.llamadas == [rid]


def test_el_barrido_al_arrancar_interrumpe_el_latido_caducado_y_devuelve_sus_unidades(c):
    uid = _usuario(c)
    rid = _reserva(c, uid)
    caduco = almacen.crear(c, usuario_id=uid, client_id="cli", huella="caduco", empresa="X", puesto="Y",
                           idioma="es", instancia=INSTANCIA, ahora=AHORA - timedelta(minutes=4))
    almacen.guardar_reserva(c, caduco, rid)
    fresco = almacen.crear(c, usuario_id=uid, client_id="cli", huella="fresco", empresa="X", puesto="Z",
                           idioma="es", instancia=INSTANCIA, ahora=AHORA - timedelta(minutes=1))
    registro = Registro()
    servicio = _servicio(c, lambda _e, _a: None, _quedan_en_cola(), cerrar=registro)

    servicio.barrer()

    assert almacen.leer(c, caduco, usuario_id=uid).estado == "interrumpido"
    assert almacen.leer(c, fresco, usuario_id=uid).estado == "en_cola"
    assert registro.llamadas == [rid]


def test_consultar_un_trabajo_ajeno_no_lo_encuentra(c):
    duena, otra = _usuario(c), _usuario(c)
    trabajo_id = almacen.crear(c, usuario_id=duena, client_id="cli", huella="h", empresa="X", puesto="Y",
                               idioma="es", instancia=INSTANCIA, ahora=AHORA)
    servicio = _servicio(c, lambda _e, _a: None, _quedan_en_cola())
    assert servicio.consultar(otra, trabajo_id) is None
    assert servicio.consultar(duena, trabajo_id).id == trabajo_id


def _huella(uid):
    from mcp_remoto.huella import huella
    return huella(uid, "NIQ", "Backend", "Backend Python con FastAPI", "es")


class _Fallo(Exception):
    def __init__(self, status, extra=None):
        super().__init__("fallo")
        self.status = status
        self.extra = extra or {}


@pytest.mark.parametrize("status,codigo", [(429, "cuota"), (500, "drive"), (502, "master_ilegible"),
                                           (503, "modelo_no_disponible"), (403, "byok_denegado"),
                                           (404, "sin_perfil_notion"), (418, "interno"), (None, "interno")])
def test_los_errores_del_catalogo_se_traducen_a_su_codigo(status, codigo):
    assert _codigo_de_error(_Fallo(status)) == codigo


def test_el_generador_por_defecto_guarda_solo_el_resumen_del_nucleo(monkeypatch):
    import server
    from mcp_remoto.trabajos import Entrada, _generar_por_defecto

    def nucleo(**_):
        return {"link": "L", "idioma": "es", "email": "vero@example.com", "cv_master_url": "u"}
    monkeypatch.setattr(server, "generar_cv_core", nucleo)
    entrada = Entrada(1, "cli", "vero@example.com", "NIQ", "Backend", "d", "es")
    assert _generar_por_defecto(entrada, lambda _r: None) == {"link": "L", "idioma": "es", "avisos": [],
                                                         "prompt_version": "", "modelo_usado": ""}


def test_recientes_son_los_de_la_usuaria_de_las_ultimas_48_horas(c):
    uid, otra = _usuario(c), _usuario(c)
    servicio = _servicio(c, lambda _e, _a: None, _quedan_en_cola())
    nuevo = almacen.crear(c, usuario_id=uid, client_id="cli", huella="n", empresa="X", puesto="Y",
                          idioma="es", instancia=INSTANCIA, ahora=AHORA - timedelta(hours=47))
    almacen.crear(c, usuario_id=uid, client_id="cli", huella="v", empresa="X", puesto="Y",
                  idioma="es", instancia=INSTANCIA, ahora=AHORA - timedelta(hours=49))
    almacen.crear(c, usuario_id=otra, client_id="cli", huella="o", empresa="X", puesto="Y",
                  idioma="es", instancia=INSTANCIA, ahora=AHORA)
    assert [t.id for t in servicio.recientes(uid)] == [nuevo]


def test_recientes_son_como_mucho_cinco_y_los_mas_nuevos_primero(c):
    uid = _usuario(c)
    servicio = _servicio(c, lambda _e, _a: None, _quedan_en_cola())
    ids = [almacen.crear(c, usuario_id=uid, client_id="cli", huella=f"h{i}", empresa="X", puesto="Y",
                         idioma="es", instancia=INSTANCIA, ahora=AHORA - timedelta(hours=i))
           for i in range(7)]
    assert [t.id for t in servicio.recientes(uid)] == ids[:5]


def test_si_no_se_puede_cerrar_la_reserva_se_registra_solo_el_tipo_de_la_excepcion(caplog):
    """R29b: sin traceback (podria traer parametros SQL); `_devolver` sigue devolviendo False."""
    secreto = "sk-secreto-w3-123456"

    def cerrar(_reserva_id):
        raise RuntimeError(f"UPDATE ... parameters: {secreto}")

    trabajos = Trabajos(lambda: nullcontext(None), EnLinea(), cerrar=cerrar, ahora=lambda: AHORA)
    caplog.set_level("WARNING")
    assert trabajos._devolver(7) is False
    registros = [r for r in caplog.records if "reserva" in r.getMessage()]
    assert registros, "el fallo tiene que quedar registrado"
    assert secreto not in caplog.text
    assert all(r.exc_info is None for r in registros)
    assert any("RuntimeError" in r.getMessage() for r in registros)
