"""2.1: tokens opacos de 256 bits; en la base solo se guarda el SHA-256 (R9, R37)."""
import hashlib

import pytest

from mcp_remoto import oauth_puro as op


def _bytes_de(token: str, prefijo: str) -> int:
    import base64
    cuerpo = token[len(prefijo):]
    return len(base64.urlsafe_b64decode(cuerpo + "=" * (-len(cuerpo) % 4)))


@pytest.mark.parametrize("tipo,prefijo", [("acceso", "cvmcp_at_"), ("refresco", "cvmcp_rt_")])
def test_prefijo_y_256_bits(tipo, prefijo):
    t = op.emitir_token(tipo)
    assert t.token.startswith(prefijo)
    assert _bytes_de(t.token, prefijo) == 32


def test_el_hash_es_sha256_hex_del_token():
    t = op.emitir_token("acceso")
    assert t.hash == hashlib.sha256(t.token.encode()).hexdigest()
    assert op.hash_token(t.token) == t.hash
    assert t.token not in t.hash


def test_no_se_repiten():
    assert len({op.emitir_token("acceso").token for _ in range(200)}) == 200


def test_tipo_desconocido_falla():
    with pytest.raises(ValueError):
        op.emitir_token("otro")


def test_hash_token_rechaza_vacio():
    with pytest.raises(ValueError):
        op.hash_token("")
