"""Cross-user isolation contract, against a real PostgreSQL (marker `bd`).

Isolation is app-level only (no row-level security): every data-access entry point must
filter by the owner's id. These tests prove it from the outside. User B owns a row in every
owner-scoped table; user A, who owns nothing, calls every read/update/delete entry point
with B's natural keys (same language, provider, ids...). Nothing of B may come back, and B's
rows must be byte-for-byte the same afterwards.

To cover a new table: seed it in `_sembrar_a_b` and add it to `TABLAS_SEMBRADAS`. To cover a
new method: add one line to `LECTURAS` or `ESCRITURAS`.
"""
import base64
import os
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

import cuota
import vectores
from embeddings import DIMENSIONES
from mcp_remoto import trabajos_almacen as almacen
from repositorio import VERSION_DE_CONSENTIMIENTO, PerfilEntrada, RepositorioDeUsuaria
from test_migracion_0001 import _usuario, c, motor  # noqa: F401

pytestmark = pytest.mark.bd

AHORA = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
PAGINA_DE_B = "notion-page-de-b"

# Tables with a `usuario_id` column that the contract seeds and checks row by row.
TABLAS_SEMBRADAS = ("perfil", "cv_master", "consentimientos", "intereses", "claves_api",
                    "embeddings_oferta", "trabajos_cv", "gastos_generacion", "usuario_emails",
                    "ofertas_usuaria", "candidaturas", "documentos", "eventos", "huellas_eliminadas", "ficha_usuaria")
# Tables with `usuario_id` that are NOT covered here, each with the reason.
FUERA_DE_ALCANCE = {
    "extracciones": "anonymised ledger written only by the extraction flow; no owner-scoped reader",
    "mcp_codigos": "keyed by hashes of single-use secrets (capability), covered in test_mcp_almacen",
    "mcp_tokens": "keyed by hashes of bearer tokens (capability), covered in test_mcp_almacen",
    "invitaciones": "admin-managed; has no usuario_id column, only `usada_por`",
    "ofertas_notion": "migration bridge (Notion page id -> row); only the owner-scoped repository "
                      "resolves it, covered by test_ofertas_notion_is_a_bridge_not_a_reader",
}


@pytest.fixture(autouse=True)
def _llavero(monkeypatch):
    monkeypatch.setenv("BYOK_CLAVES", "1:" + base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("BYOK_CLAVE_ACTIVA", "1")


def _sembrar_a_b(c, b):  # noqa: F811
    """Give B one row in every seeded table, through the real entry points when there is one."""
    repo = RepositorioDeUsuaria(c, b)
    repo.guardar_perfil(PerfilEntrada(
        rol="Backend", anios_experiencia=5, stack=["python"], idiomas=["es"], ubicacion="Madrid",
        modalidad=["remoto"], salario_min=50000, salario_moneda="EUR"))
    repo.guardar_cv("es", "pdf", 1, b"n" * 12, b"cifrado-de-b", 12)
    repo.registrar_consentimiento("almacenar_cv", VERSION_DE_CONSENTIMIENTO)
    repo.registrar_interes("academia", "Escuela B")
    repo.guardar_ficha({"telefono": "600", "cv_master_url": "https://drive.test/d/B"})
    repo.guardar_clave_api("groq", "gsk_clave-de-b")
    vectores.guardar(c, PAGINA_DE_B, b, "modelo", "huella-b", [0.1] * DIMENSIONES)
    almacen.crear(c, usuario_id=b, client_id="cli", huella="h-b", empresa="Acme", puesto="Dev",
                  idioma="es", instancia="inst", ahora=AHORA)
    c.execute(text("INSERT INTO gastos_generacion (usuario_id, tipo, modelo, unidades, estado, coste_estimado) "
                   "VALUES (:u, 'cv', 'm', 0.7, 'reservada', 0.01)"), {"u": b})
    oferta = c.execute(text("INSERT INTO ofertas (url_normalizada, empresa, puesto) "
                            "VALUES (:u, 'Acme', 'Dev') RETURNING id"), {"u": f"https://acme.test/{uuid.uuid4().hex}"}).scalar_one()
    fila = c.execute(text("INSERT INTO ofertas_usuaria (usuario_id, oferta_id) VALUES (:u, :o) RETURNING id"),
                     {"u": b, "o": oferta}).scalar_one()
    cand = c.execute(text("INSERT INTO candidaturas (usuario_id, oferta_usuaria_id) VALUES (:u, :f) RETURNING id"),
                     {"u": b, "f": fila}).scalar_one()
    c.execute(text("INSERT INTO documentos (usuario_id, candidatura_id, tipo) VALUES (:u, :k, 'cv')"), {"u": b, "k": cand})
    c.execute(text("INSERT INTO eventos (usuario_id, candidatura_id, tipo, fecha) VALUES (:u, :k, 'x', now()::date)"),
              {"u": b, "k": cand})
    c.execute(text("INSERT INTO huellas_eliminadas (usuario_id, url_normalizada, copia) VALUES (:u, 'https://x.test', '{}')"),
              {"u": b})
    c.execute(text("INSERT INTO usuario_emails (email, usuario_id, principal) VALUES (:e, :u, true)"),
              {"e": f"{uuid.uuid4().hex}@example.com", "u": b})


def test_ofertas_notion_is_a_bridge_not_a_reader(c):  # noqa: F811
    """The bridge table keeps its owner only through the composite FK: it cannot name a foreign row."""
    a, b = _usuario(c), _usuario(c)
    _sembrar_a_b(c, b)
    fila_b = c.execute(text("SELECT id FROM ofertas_usuaria WHERE usuario_id = :u"), {"u": b}).scalar_one()
    with pytest.raises(Exception):
        with c.begin_nested():
            c.execute(text("INSERT INTO ofertas_notion (notion_page_id, usuario_id, oferta_usuaria_id) "
                           "VALUES (:p, :a, :f)"), {"p": uuid.uuid4().hex, "a": a, "f": fila_b})


def _foto(c, usuario):  # noqa: F811
    """Everything `usuario` owns, table by table, in a comparable form."""
    foto = {t: sorted(repr(tuple(f)) for f in c.execute(
        text(f"SELECT * FROM {t} WHERE usuario_id = :u"), {"u": usuario}).all()) for t in TABLAS_SEMBRADAS}
    foto["usuarios"] = repr(tuple(c.execute(text("SELECT * FROM usuarios WHERE id = :u"), {"u": usuario}).one()))
    return foto


@pytest.fixture
def dos(c):  # noqa: F811
    """(A, B): A owns nothing, B owns a row everywhere."""
    a, b = _usuario(c), _usuario(c)
    _sembrar_a_b(c, b)
    return a, b


# --- the seeding really covers every owner-scoped table ----------------------------------------

def test_every_table_with_usuario_id_is_covered_or_justified(c):  # noqa: F811
    con_columna = set(c.execute(text(
        "SELECT table_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND column_name = 'usuario_id'")).scalars())
    sin_clasificar = con_columna - set(TABLAS_SEMBRADAS) - set(FUERA_DE_ALCANCE)
    assert not sin_clasificar, f"new table(s) with usuario_id, seed them or justify them: {sorted(sin_clasificar)}"


def test_b_really_owns_a_row_in_every_seeded_table(c, dos):  # noqa: F811
    _, b = dos
    vacias = [t for t, filas in _foto(c, b).items() if not filas]
    assert not vacias, f"the seeding left these empty, so the contract proves nothing there: {vacias}"


# --- reads: acting as A never returns B's data ---------------------------------------------------

LECTURAS = {
    "obtener_perfil": lambda r: r.obtener_perfil(),
    "obtener_ficha": lambda r: r.obtener_ficha(),
    "listar_cvs": lambda r: r.listar_cvs(),
    "cv_mas_reciente": lambda r: r.cv_mas_reciente(),
    "obtener_cv": lambda r: r.obtener_cv("es"),
    "tiene_consentimiento": lambda r: r.tiene_consentimiento("almacenar_cv"),
    "listar_intereses": lambda r: r.listar_intereses(),
    "obtener_clave_api": lambda r: r.obtener_clave_api("groq"),
    "tiene_clave_api": lambda r: r.tiene_clave_api("groq"),
    "proveedor_de_clave_reciente": lambda r: r.proveedor_de_clave_reciente(),
}


@pytest.mark.parametrize("nombre", LECTURAS)
def test_a_reads_nothing_of_b(c, dos, nombre):  # noqa: F811
    a, _ = dos
    assert not LECTURAS[nombre](RepositorioDeUsuaria(c, a))


def test_a_cannot_read_b_job_by_id(c, dos):  # noqa: F811
    a, b = dos
    trabajo_b = c.execute(text("SELECT id FROM trabajos_cv WHERE usuario_id = :u"), {"u": b}).scalar_one()
    assert almacen.leer(c, trabajo_b, usuario_id=a) is None
    assert almacen.recientes(c, a, AHORA.replace(year=2000)) == []
    assert almacen.en_vuelo(c, a, "h-b") is None
    assert almacen.listo_reciente(c, a, "h-b", AHORA.replace(year=2000)) is None


def test_a_quota_and_vectors_do_not_see_b(c, dos):  # noqa: F811
    a, b = dos
    assert cuota.unidades_usadas(c, a) == 0 and cuota.unidades_usadas(c, b) > 0
    assert vectores.mas_parecida(c, a, [0.1] * DIMENSIONES, "otra-pagina") is None


def test_the_trial_counter_is_per_user(c, dos):  # noqa: F811
    a, b = dos
    antes = RepositorioDeUsuaria(c, b).trial_restante()
    RepositorioDeUsuaria(c, a).consumir_trial()
    assert RepositorioDeUsuaria(c, b).trial_restante() == antes


# --- writes: acting as A with B's natural keys never touches B -----------------------------------

ESCRITURAS = {
    "borrar_cv": lambda r: r.borrar_cv("es"),
    "guardar_ficha": lambda r: r.guardar_ficha({"telefono": "1"}),
    "guardar_evitar": lambda r: r.guardar_evitar("de A"),
    "borrar_todos_los_cvs": lambda r: r.borrar_todos_los_cvs(),
    "revocar_consentimiento": lambda r: r.revocar_consentimiento("almacenar_cv"),
    "borrar_clave_api": lambda r: r.borrar_clave_api("groq"),
    "borrar_cuenta": lambda r: r.borrar_cuenta(),
    "consumir_trial": lambda r: r.consumir_trial(),
    "guardar_cv_misma_clave": lambda r: r.guardar_cv("es", "pdf", 1, b"x" * 12, b"pisado", 6),
    "guardar_perfil_mismo_rol": lambda r: r.guardar_perfil(PerfilEntrada(
        rol="Backend", anios_experiencia=1, stack=["go"], idiomas=["en"], ubicacion="Lugo",
        modalidad=["remoto"], salario_min=1, salario_moneda="EUR")),
    "registrar_consentimiento_igual": lambda r: r.registrar_consentimiento("almacenar_cv", VERSION_DE_CONSENTIMIENTO),
    "registrar_interes_igual": lambda r: r.registrar_interes("academia", "Escuela A"),
    "guardar_clave_api_mismo_proveedor": lambda r: r.guardar_clave_api("groq", "gsk_clave-de-a"),
}


@pytest.mark.parametrize("nombre", ESCRITURAS)
def test_a_writes_never_change_b(c, dos, nombre):  # noqa: F811
    a, b = dos
    antes = _foto(c, b)
    ESCRITURAS[nombre](RepositorioDeUsuaria(c, a))
    assert _foto(c, b) == antes


def test_vectors_guardar_cannot_reassign_a_page_to_another_user(c, dos):  # noqa: F811
    """A saving the same page id must not overwrite or take B's embedding (key is (usuario_id, page))."""
    a, b = dos
    vectores.guardar(c, PAGINA_DE_B, a, "modelo", "huella-a", [0.2] * DIMENSIONES)
    fila_de_b = c.execute(text("SELECT huella FROM embeddings_oferta "
                               "WHERE notion_page_id = :p AND usuario_id = :u"),
                          {"p": PAGINA_DE_B, "u": b}).scalar_one()
    assert fila_de_b == "huella-b"


def test_two_users_can_each_keep_an_embedding_for_the_same_page(c, dos):  # noqa: F811
    a, b = dos
    vectores.guardar(c, PAGINA_DE_B, a, "modelo", "huella-a", [0.2] * DIMENSIONES)
    assert vectores.huella_guardada(c, PAGINA_DE_B, usuario_id=a) == "huella-a"
    assert vectores.huella_guardada(c, PAGINA_DE_B, usuario_id=b) == "huella-b"
