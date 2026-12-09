"""Logica OAuth pura: sin red, sin base de datos, sin framework (R37)."""
import hashlib
import secrets
from dataclasses import dataclass

PREFIJO_ACCESO = "cvmcp_at_"
PREFIJO_REFRESCO = "cvmcp_rt_"


@dataclass(frozen=True)
class TokenEmitido:
    token: str
    hash: str


def hash_token(token: str) -> str:
    """SHA-256 en hex. Es lo unico que se guarda: la base de datos nunca ve el token."""
    if not token:
        raise ValueError("token vacio")
    return hashlib.sha256(token.encode()).hexdigest()


def emitir_token(tipo: str) -> TokenEmitido:
    """Token opaco de 256 bits (`secrets`, no `random`) con prefijo para detectar fugas."""
    prefijos = {"acceso": PREFIJO_ACCESO, "refresco": PREFIJO_REFRESCO}
    if tipo not in prefijos:
        raise ValueError("tipo de token desconocido")
    token = prefijos[tipo] + secrets.token_urlsafe(32)
    return TokenEmitido(token, hash_token(token))
