"""F1-6b (6b.4, R38): every secret is in `docs/SECRETOS.md` with who consumes it, and n8n never
holds the database URL. No values, only names."""
import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
INVENTARIO = RAIZ / "docs" / "SECRETOS.md"
# Variables of `.env.example` that are configuration, not secrets. A new variable is a secret until
# someone says otherwise here.
NO_SECRETAS = set("""GEMINI_MODEL CLAUDE_MODEL GROQ_MODEL LLM_BACKEND CV_MODEL CARTA_MODEL DESCRIPCION_MINIMA
FOLDER_CV_MASTERS FOLDER_CV_GENERADOS FUENTE_DATOS NOTION_DB_USUARIOS NOTION_DS_USUARIOS NOTION_DB_OFERTAS
BYOK_PROPIETARIAS OIDC_AUDIENCIA OIDC_EMISORES OIDC_JWKS_URL INVITADAS INVITADAS_COMO_RESPALDO CORS_ORIGENES
CV_CLAVE_ACTIVA EXTRACCION_ACTIVA TOPE_EXTRACCION_EUR PRECIO_PRIMARIO_ENTRADA_EUR_POR_MTOK
PRECIO_PRIMARIO_SALIDA_EUR_POR_MTOK PRECIO_RESPALDO_ENTRADA_EUR_POR_MTOK PRECIO_RESPALDO_SALIDA_EUR_POR_MTOK
MARGEN_EXTRACCION CUOTA_SOLICITUDES_MES CUOTA_UNIDADES_CV CUOTA_UNIDADES_CARTA TOPE_GENERACION_EUR
AVISO_GASTO_UMBRAL MARGEN_GENERACION CUOTA_EXENTAS AVISO_GASTO_EMAIL BREVO_REMITENTE N8N_HOST""".split())
# Secrets that `.env.example` does not list: read by the code or by GitHub workflows.
FUERA_DEL_EJEMPLO = ("SERPAPI_KEY", "BYOK_CLAVES", "NOTION_TOKEN_LECTURA", "DATABASE_URL_PRODUCCION",
                     "NEON_BACKUP_URL")


def _del_ejemplo():
    return re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", (RAIZ / ".env.example").read_text(), re.MULTILINE)


def _filas() -> dict[str, list[str]]:
    """secret -> cells of its row in the inventory table."""
    filas = {}
    for linea in INVENTARIO.read_text().splitlines():
        celdas = [c.strip() for c in linea.strip().strip("|").split("|")]
        nombre = re.fullmatch(r"`([A-Z][A-Z0-9_]+)`", celdas[0])
        if linea.startswith("|") and nombre:
            filas[nombre.group(1)] = celdas
    return filas


@pytest.mark.parametrize("secreto", sorted({*_del_ejemplo(), *FUERA_DEL_EJEMPLO} - NO_SECRETAS))
def test_every_secret_has_a_row_with_its_consumers(secreto):
    fila = _filas().get(secreto)
    assert fila, f"{secreto} is missing from docs/SECRETOS.md"
    assert len(fila) == 3 and all(fila), "a row is: secret | consumers | how to check it"


def test_n8n_never_holds_a_database_url():
    for nombre, fila in _filas().items():
        if "DATABASE" in nombre or nombre == "NEON_BACKUP_URL":
            assert "n8n" not in fila[1].lower(), nombre


def test_the_rotation_checklist_has_its_five_steps_in_order():
    lista = INVENTARIO.read_text().split("## Rotation checklist", 1)[1]
    pasos = re.findall(r"^(\d)\. (.+)$", lista, re.MULTILINE)
    assert [n for n, _ in pasos] == list("12345")
    for (_, paso), clave in zip(pasos, ("consumers", "ALL", "/maquina/salud", "revoke", "date")):
        assert clave in paso


def test_the_inventory_holds_names_and_never_values():
    assert not re.search(r"(postgres(ql)?://|secret_[A-Za-z0-9]|ntn_[A-Za-z0-9]|sk-[A-Za-z0-9]|xkeysib-|gsk_)",
                         INVENTARIO.read_text())
