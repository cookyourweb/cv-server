"""2.4: caducidad del codigo, rotacion del refresh y reuso (R8, R9). Reloj inyectado."""
from datetime import datetime, timedelta, timezone

import pytest

from mcp_remoto import oauth_puro as op
from mcp_remoto.oauth_puro import DecisionCodigo as C
from mcp_remoto.oauth_puro import DecisionRefresh as R

AHORA = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
MIN = timedelta(minutes=1)


# --- caducidad del codigo -------------------------------------------------
def test_caducidad_por_defecto_5_minutos():
    assert op.caducidad_codigo(AHORA) == AHORA + 5 * MIN


def test_caducidad_nunca_pasa_de_10_minutos():
    assert op.caducidad_codigo(AHORA, 600) == AHORA + 10 * MIN
    assert op.caducidad_codigo(AHORA, 601) == AHORA + 10 * MIN
    assert op.caducidad_codigo(AHORA, 86400) == AHORA + 10 * MIN


@pytest.mark.parametrize("ttl", [0, -1, -600])
def test_ttl_no_positivo_es_error(ttl):
    with pytest.raises(ValueError):
        op.caducidad_codigo(AHORA, ttl)


# --- canje del codigo -----------------------------------------------------
def test_codigo_emitido_y_vigente_se_canjea():
    assert op.decidir_canje_codigo("emitido", AHORA + MIN, AHORA) is C.CANJEAR


def test_codigo_caducado_o_justo_en_el_limite():
    assert op.decidir_canje_codigo("emitido", AHORA - MIN, AHORA) is C.CADUCADO
    assert op.decidir_canje_codigo("emitido", AHORA, AHORA) is C.CADUCADO
    assert op.decidir_canje_codigo("emitido", AHORA + timedelta(seconds=1), AHORA) is C.CANJEAR


def test_codigo_ya_canjeado_es_reuso_aunque_siga_vigente_o_caducado():
    assert op.decidir_canje_codigo("canjeado", AHORA + MIN, AHORA) is C.REUTILIZADO
    assert op.decidir_canje_codigo("canjeado", AHORA - MIN, AHORA) is C.REUTILIZADO


@pytest.mark.parametrize("estado", ["pendiente", "", "otro"])
def test_estado_que_no_es_emitido_no_se_canjea(estado):
    assert op.decidir_canje_codigo(estado, AHORA + MIN, AHORA) is C.INVALIDO


def test_fechas_sin_zona_horaria_se_rechazan():
    naive = datetime(2026, 12, 9, 12, 5)
    with pytest.raises(ValueError):
        op.decidir_canje_codigo("emitido", naive, AHORA)
    with pytest.raises(ValueError):
        op.decidir_canje_codigo("emitido", AHORA + MIN, naive)
    with pytest.raises(ValueError):
        op.caducidad_codigo(naive)


# --- refresh --------------------------------------------------------------
FUTURO = AHORA + 30 * 24 * 60 * MIN


def test_refresh_nuevo_y_vigente_rota():
    assert op.decidir_refresh(FUTURO, None, None, AHORA) is R.ROTAR


def test_refresh_ya_usado_revoca_la_familia():
    assert op.decidir_refresh(FUTURO, AHORA - MIN, None, AHORA) is R.REVOCAR_FAMILIA


def test_refresh_usado_y_ademas_caducado_tambien_revoca_la_familia():
    assert op.decidir_refresh(AHORA - MIN, AHORA - 2 * MIN, None, AHORA) is R.REVOCAR_FAMILIA


def test_refresh_revocado_se_rechaza_sin_rotar():
    assert op.decidir_refresh(FUTURO, None, AHORA - MIN, AHORA) is R.RECHAZAR
    assert op.decidir_refresh(FUTURO, AHORA - MIN, AHORA - MIN, AHORA) is R.RECHAZAR


def test_refresh_caducado_sin_usar():
    assert op.decidir_refresh(AHORA - MIN, None, None, AHORA) is R.CADUCADO
    assert op.decidir_refresh(AHORA, None, None, AHORA) is R.CADUCADO


def test_refresh_con_fechas_sin_zona_se_rechaza():
    with pytest.raises(ValueError):
        op.decidir_refresh(datetime(2027, 1, 1), None, None, AHORA)
    with pytest.raises(ValueError):
        op.decidir_refresh(FUTURO, datetime(2026, 1, 1), None, AHORA)
