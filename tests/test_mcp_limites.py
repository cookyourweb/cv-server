"""Limite de ritmo por usuaria en memoria (R21, D17). Sin base de datos ni modelo."""
import pytest

from mcp_remoto.limites import LimiteExcedido, Limites


class Reloj:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def reloj():
    return Reloj()


def _limites(reloj, **kw):
    return Limites(ahora=reloj, **kw)


def test_por_defecto_son_6_generaciones_y_60_consultas_por_hora(reloj):
    limites = _limites(reloj)
    for _ in range(6):
        limites.comprobar("generar_cv", "u1")
    with pytest.raises(LimiteExcedido):
        limites.comprobar("generar_cv", "u1")
    for _ in range(60):
        limites.comprobar("consultar_cv", "u1")
    with pytest.raises(LimiteExcedido):
        limites.comprobar("consultar_cv", "u1")


def test_el_exceso_dice_cuantos_segundos_faltan_para_que_caiga_la_mas_antigua(reloj):
    limites = _limites(reloj, generaciones=2)
    limites.comprobar("generar_cv", "u1")
    reloj.t += 100
    limites.comprobar("generar_cv", "u1")
    reloj.t += 50
    with pytest.raises(LimiteExcedido) as exc:
        limites.comprobar("generar_cv", "u1")
    assert exc.value.espera == 3450  # 3600 - 150: cuando caduque la primera


def test_pasada_la_ventana_se_puede_volver_a_pedir(reloj):
    limites = _limites(reloj, generaciones=1)
    limites.comprobar("generar_cv", "u1")
    reloj.t += 3599
    with pytest.raises(LimiteExcedido):
        limites.comprobar("generar_cv", "u1")
    reloj.t += 1
    limites.comprobar("generar_cv", "u1")


def test_cada_usuaria_tiene_su_propio_contador(reloj):
    limites = _limites(reloj, generaciones=1)
    limites.comprobar("generar_cv", "u1")
    limites.comprobar("generar_cv", "u2")
    with pytest.raises(LimiteExcedido):
        limites.comprobar("generar_cv", "u1")


def test_generar_y_consultar_no_comparten_contador(reloj):
    limites = _limites(reloj, generaciones=1)
    limites.comprobar("generar_cv", "u1")
    limites.comprobar("consultar_cv", "u1")


def test_un_rechazo_no_cuenta_como_peticion(reloj):
    limites = _limites(reloj, generaciones=1)
    limites.comprobar("generar_cv", "u1")
    reloj.t += 10
    for _ in range(5):
        with pytest.raises(LimiteExcedido):
            limites.comprobar("generar_cv", "u1")
    reloj.t += 3590  # la primera caduca; los rechazos no alargan el castigo
    limites.comprobar("generar_cv", "u1")


def test_el_limite_de_generaciones_se_configura_por_entorno():
    limites = Limites.desde_entorno({"MCP_LIMITE_GENERACIONES_HORA": "2"})
    limites.comprobar("generar_cv", "u")
    limites.comprobar("generar_cv", "u")
    with pytest.raises(LimiteExcedido):
        limites.comprobar("generar_cv", "u")


@pytest.mark.parametrize("valor", ["", "abc", "0", "-3", "1.5"])
def test_un_valor_de_entorno_invalido_vuelve_al_defecto(valor):
    limites = Limites.desde_entorno({"MCP_LIMITE_GENERACIONES_HORA": valor})
    for _ in range(6):
        limites.comprobar("generar_cv", "u")
    with pytest.raises(LimiteExcedido):
        limites.comprobar("generar_cv", "u")


def test_herramienta_desconocida_es_un_error_de_programacion(reloj):
    with pytest.raises(KeyError):
        _limites(reloj).comprobar("otra", "u1")


def test_no_guarda_memoria_de_usuarias_inactivas(reloj):
    limites = _limites(reloj)
    for i in range(50):
        limites.comprobar("consultar_cv", f"u{i}")
    reloj.t += 3601
    limites.comprobar("consultar_cv", "nueva")
    assert limites.usuarias_en_memoria() == 1
