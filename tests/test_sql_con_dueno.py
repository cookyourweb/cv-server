"""Static guard (no database): SQL that touches an owner-scoped table must name `usuario_id`.

Isolation is app-level, so the cheapest tripwire is textual: every SQL string in the
data-access modules that mentions a table with a `usuario_id` column must also mention
`usuario_id`. A statement that legitimately does not (admin, capability by id, global
aggregate) goes in `EXCEPCIONES` with the reason; an exception nobody can justify is a bug.
"""
import ast
import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
MODULOS = ("repositorio.py", "cuota.py", "vectores.py", "usuarias.py", "extraccion.py",
           "mcp_remoto/trabajos_almacen.py", "mcp_remoto/almacen.py", "mcp_remoto/identidad.py",
           "repositorio_candidaturas.py", "catalogo_ofertas.py", "rutas_maquina.py",
           "fuente_postgres.py", "scripts/exportar_a_notion.py")
SQL = re.compile(r"^\s*(SELECT|INSERT|UPDATE|DELETE|WITH)\b", re.IGNORECASE)

# (file, unique fragment of the statement) -> why it does not filter by owner.
EXCEPCIONES = {
    ("fuente_postgres.py", "FROM ofertas_notion"): "machine key: an old link's page id is resolved to its owner",
    ("fuente_postgres.py", "FROM ofertas_usuaria WHERE id"): "same, by row id: this IS the lookup of the owner",
    # Temporary, Phase A only: removed in F1-11b with the 15-minute cron (D20).
    ("fuente_postgres.py", "FROM ofertas_usuaria WHERE estado"): "F1-11b removes it: the cron lists approved offers of every user, ids only (R21)",
    ("cuota.py", "FROM gastos_generacion WHERE creado_en"): "global monthly spend: the cap is about everybody",
    ("cuota.py", "UPDATE gastos_generacion SET estado = 'completada'"): "closes a reservation by its random id (capability held by the caller)",
    ("cuota.py", "UPDATE gastos_generacion SET estado = 'fallida' WHERE id = :i AND estado = 'reservada'"): "same: by reservation id",
    ("cuota.py", "UPDATE gastos_generacion SET estado = 'fallida' WHERE id = :i AND estado = 'completada'"): "same: refund by reservation id",
    ("extraccion.py", "FROM extracciones WHERE creada_en"): "global extraction spend (anonymised ledger, cap about everybody)",
    ("extraccion.py", "UPDATE extracciones SET estado = 'completada'"): "closes an extraction by its own id, held by the caller",
    ("extraccion.py", "UPDATE extracciones SET estado = 'fallida'"): "same: by extraction id",
    ("usuarias.py", "SELECT usuario_id FROM usuario_emails WHERE email"): "resolves an email to its owner: this IS the lookup of the id",
    ("usuarias.py", "INSERT INTO usuario_emails"): "sign-up links a new email to the owner it just resolved",
    ("mcp_remoto/almacen.py", "mcp_tokens"): "tokens and codes are keyed by hashes of bearer secrets (capability)",
    ("mcp_remoto/almacen.py", "mcp_codigos"): "same: single-use code hashes",
    ("mcp_remoto/trabajos_almacen.py", "UPDATE trabajos_cv SET estado='generando'"): "executor transition by the job id it created",
    ("mcp_remoto/trabajos_almacen.py", "SET latido=:a WHERE instancia"): "heartbeat of THIS process's jobs, by instance",
    ("mcp_remoto/trabajos_almacen.py", "SET reserva_id=:r"): "executor transition by job id",
    ("mcp_remoto/trabajos_almacen.py", "estado='listo'"): "executor transition by job id (also the retention sweep)",
    ("mcp_remoto/trabajos_almacen.py", "estado='fallido'"): "executor transition by job id",
    ("mcp_remoto/trabajos_almacen.py", "estado='rechazado'"): "executor transition by job id",
    ("mcp_remoto/trabajos_almacen.py", "estado='interrumpido'"): "shutdown / startup sweep over every owner's stale jobs",
    ("mcp_remoto/trabajos_almacen.py", "DELETE FROM trabajos_cv WHERE (estado"): "retention sweep over every owner",
}


def _tablas_con_dueno() -> set[str]:
    tablas = set()
    for ruta in sorted((RAIZ / "migraciones" / "versions").glob("*.py")):
        for bloque in re.split(r"CREATE TABLE (?:IF NOT EXISTS )?", ruta.read_text())[1:]:
            nombre = re.match(r"\w+", bloque).group()
            if "usuario_id" in bloque.split(")\n")[0] or re.search(r"usuario_id\s+uuid", bloque[:900]):
                tablas.add(nombre)
    return tablas


def _sentencias(modulo: str):
    arbol = ast.parse((RAIZ / modulo).read_text())
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.JoinedStr):
            texto = "".join(p.value for p in nodo.values if isinstance(p, ast.Constant))
        elif isinstance(nodo, ast.Constant) and isinstance(nodo.value, str):
            texto = nodo.value
        else:
            continue
        texto = " ".join(texto.split())
        if SQL.match(texto):
            yield nodo.lineno, texto


def _tabla_mencionada(texto: str, tablas: set[str]):
    return next((t for t in tablas if re.search(rf"\b{t}\b", texto)), None)


def _justificada(modulo: str, texto: str) -> bool:
    return any(m == modulo and fragmento in texto for (m, fragmento) in EXCEPCIONES)


def test_the_scanner_finds_the_owner_scoped_tables():
    assert {"perfil", "cv_master", "claves_api", "trabajos_cv", "embeddings_oferta"} <= _tablas_con_dueno()


@pytest.mark.parametrize("modulo", MODULOS)
def test_every_statement_on_an_owned_table_names_usuario_id(modulo):
    tablas = _tablas_con_dueno()
    sin_dueno = [f"{modulo}:{linea}: {texto[:90]}" for linea, texto in _sentencias(modulo)
                 if _tabla_mencionada(texto, tablas) and "usuario_id" not in texto
                 and not _justificada(modulo, texto)]
    assert not sin_dueno, "SQL on an owner-scoped table without usuario_id (filter it or justify it in EXCEPCIONES):\n" + "\n".join(sin_dueno)


def test_every_exception_still_matches_a_statement():
    """A stale exception would silently excuse a future statement: it must match something real."""
    vistas = {(m, f) for m in MODULOS for _, t in _sentencias(m) for (mm, f) in EXCEPCIONES if mm == m and f in t}
    huerfanas = set(EXCEPCIONES) - vistas
    assert not huerfanas, f"exceptions that match no statement: {sorted(huerfanas)}"


def test_the_scanner_knows_the_personal_layer_and_reads_the_new_repository():
    """F1-3: the new personal tables are owner-scoped, and the repository really holds SQL on them."""
    assert {"ofertas_usuaria", "candidaturas", "documentos", "eventos", "huellas_eliminadas"} <= _tablas_con_dueno()
    sobre_personales = [t for _, t in _sentencias("repositorio_candidaturas.py")
                        if _tabla_mencionada(t, _tablas_con_dueno())]
    assert len(sobre_personales) >= 8


def test_the_catalogue_is_the_only_module_allowed_to_touch_ofertas_without_an_owner():
    """`ofertas` has no owner column: the catalogue must not mention any personal table."""
    personales = _tablas_con_dueno()
    assert not [t for _, t in _sentencias("catalogo_ofertas.py") if _tabla_mencionada(t, personales)]


def test_the_cross_user_listing_is_declared_temporary():
    """6b.2: the one listing across users must say when it goes away (D20)."""
    assert "F1-11b" in EXCEPCIONES[("fuente_postgres.py", "FROM ofertas_usuaria WHERE estado")]
