"""scripts/migrar_notion.py against a real PostgreSQL: writes, idempotency, recount, dry run.

Notion is a fake that only answers reads and blows up on anything else (R11).
"""
import json
import re
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text

import base_de_datos
import embeddings
import notion
from repositorio_candidaturas import RepositorioCandidaturas
from test_migracion_0001 import c, motor  # noqa: F401
from test_migrar_notion import ANA_NOTION, VERO_NOTION, migrar, paginas

pytestmark = pytest.mark.bd

TABLAS = ("ofertas", "ofertas_usuaria", "ofertas_notion", "candidaturas", "documentos", "eventos",
          "huellas_eliminadas", "ofertas_embeddings")


class Cuentas:
    """Two accounts and the Notion Users pages that point at them."""

    def __init__(self, c):  # noqa: F811
        sufijo = uuid.uuid4().hex[:8]
        self.usuarias, self.ids = paginas("usuarios"), {}  # the third one has no account
        for pagina, nombre in zip(self.usuarias, ("vero", "ana")):
            email = f"{nombre}-{sufijo}@example.com"
            pagina["properties"]["Email"]["email"] = email
            uid = c.execute(text("INSERT INTO usuarios (emisor, sub) VALUES ('google', :s) RETURNING id"),
                            {"s": uuid.uuid4().hex}).scalar_one()
            c.execute(text("INSERT INTO usuario_emails (email, usuario_id, principal) VALUES (:e, :u, true)"),
                      {"e": email, "u": uid})
            self.ids[nombre] = str(uid)
        self.email_vero = f"vero-{sufijo}@example.com"


@pytest.fixture
def cuentas(c):  # noqa: F811
    return Cuentas(c)


TODAS = ("ficha_normal", "sin_relacion", "dos_usuarias", "url_repetida", "enviado_empresa")


def copiar(c, cuentas, *nombres, **extra):  # noqa: F811
    return migrar.migrar(c, paginas(*(nombres or TODAS)), cuentas.usuarias,
                         veronica_email=cuentas.email_vero, **extra)


def filas(c, sql, **params):  # noqa: F811
    return [tuple(f) for f in c.execute(text(sql), params).all()]


def volcado(c):  # noqa: F811
    return {t: sorted(c.execute(text(f"SELECT to_jsonb(x)::text FROM {t} x")).scalars()) for t in TABLAS}


def test_the_copy_writes_every_table(c, cuentas):  # noqa: F811
    vero, ana = cuentas.ids["vero"], cuentas.ids["ana"]
    informe = copiar(c, cuentas)

    assert informe["ofertas"] == 5 and informe["filas"] == 7
    assert filas(c, "SELECT usuario_id::text, count(*) FROM ofertas_usuaria WHERE usuario_id IN (:v, :a) "
                    "GROUP BY 1 ORDER BY 2", v=vero, a=ana) == [(ana, 2), (vero, 5)]
    assert filas(c, "SELECT count(*), count(oferta_usuaria_id), count(*) FILTER (WHERE ambigua) "
                    "FROM ofertas_notion") == [(7, 6, 1)]
    assert informe["ambiguas"] == ["00000003000040008000000000000003"]
    assert informe["sin_relacion"] == ["00000002000040008000000000000002"]
    assert filas(c, "SELECT estado, intento_envio, ou.creado_en::date::text FROM ofertas_usuaria ou "
                    "JOIN ofertas o ON o.id = ou.oferta_id WHERE url_normalizada = 'https://acme.test/jobs/7'"
                 ) == [("Enviado a empresa", None, "2026-11-01")]
    assert filas(c, "SELECT tipo, link_drive, nombre, texto, aviso_autonoma FROM documentos ORDER BY tipo") == [
        ("carta", None, None, "Dear Acme", True), ("cv", "https://drive.test/cv", "cv-acme.docx", None, False)]
    assert filas(c, "SELECT tipo, fecha::text FROM eventos WHERE tipo <> 'entrevista' ORDER BY fecha") == [
        ("envio", "2026-11-03"), ("envio", "2026-11-04"), ("enviado_empresa", "2026-11-06")]
    assert filas(c, "SELECT via_envio, email_enviado FROM candidaturas ORDER BY via_envio") == [
        ("Email", "vero@example.com"), ("LinkedIn", None)]
    assert filas(c, "SELECT correcciones FROM ofertas_usuaria WHERE usuario_id = :a "
                    "AND correcciones <> '{}'", a=ana) == [({"puesto": "Backend Dev"},)]


def test_running_it_twice_changes_nothing(c, cuentas):  # noqa: F811
    borrada = [{"cuando": "2026-10-06T08:00:00", "registro": {"id": "x", "enlace": "https://acme.test/old"}}]
    copiar(c, cuentas, eliminadas=borrada)
    antes = volcado(c)
    copiar(c, cuentas, eliminadas=borrada)
    assert volcado(c) == antes


def test_a_row_that_does_not_add_up_stops_the_copy_naming_state_and_user(c, cuentas):  # noqa: F811
    copiar(c, cuentas, "ficha_normal")
    c.execute(text("UPDATE ofertas_usuaria SET estado = 'Descartado' WHERE usuario_id = :u"),
              {"u": cuentas.ids["vero"]})
    with pytest.raises(migrar.ParadaDeCopia) as parada:
        copiar(c, cuentas, "ficha_normal")
    mensaje = str(parada.value)
    assert cuentas.ids["vero"] in mensaje and "Pendiente" in mensaje and "Descartado" in mensaje


def test_vectors_are_copied_and_no_model_is_called(c, cuentas, monkeypatch):  # noqa: F811
    def explota(*a, **k):
        raise AssertionError("the copy must not call the embedding service")

    monkeypatch.setattr(embeddings, "embeddings", explota)
    # embeddings_oferta keeps the dashed page id; page 5 is the newer duplicate of page 4
    for n, valor in ((4, 0.25), (5, 0.5)):
        c.execute(text("INSERT INTO embeddings_oferta (notion_page_id, usuario_id, modelo, huella, vector) "
                       "VALUES (:p, :u, 'modelo', :h, CAST(:v AS vector))"),
                  {"p": paginas("url_repetida")[n - 4]["id"], "u": cuentas.ids["vero"], "h": f"h{n}",
                   "v": json.dumps([valor] * 768)})
    informe = copiar(c, cuentas)
    assert informe["vectores"] == 1
    assert filas(c, "SELECT modelo, huella, vector = CAST(:v AS vector) FROM ofertas_embeddings",
                 v=json.dumps([0.5] * 768)) == [("modelo", "h5", True)]


def test_deleted_offers_leave_a_footprint_only_when_no_live_page_holds_them(c, cuentas):  # noqa: F811
    eliminadas = [
        {"cuando": "2026-10-06T08:00:00", "registro": {"id": "1", "enlace": "https://acme.test/old/"}},
        {"cuando": "2026-10-06T08:00:00", "registro": {"id": "2", "enlace": "https://acme.test/jobs/1"}},
        {"cuando": "2026-10-06T08:00:00", "registro": {"id": "3"}},
    ]
    informe = copiar(c, cuentas, eliminadas=eliminadas)
    assert filas(c, "SELECT usuario_id::text, url_normalizada FROM huellas_eliminadas") == [
        (cuentas.ids["vero"], "https://acme.test/old")]
    assert informe["huellas"] == 1 and informe["huellas_omitidas"] == ["2", "3"]


# --- D21: a re-run never brings back what she deleted in the panel --------------------------------

JOBS_7 = "https://acme.test/jobs/7"  # the fixture row with application and events
JOBS_1 = "https://acme.test/jobs/1"


def eliminar(c, usuario, url):  # noqa: F811
    """The panel delete: the real repository path."""
    repo = RepositorioCandidaturas(c, usuario)
    fila = next(f["id"] for f in repo.listar() if f["url_normalizada"] == url)
    assert repo.eliminar(fila)
    return repo


def de(c, usuario, url):  # noqa: F811
    return len([f for f in RepositorioCandidaturas(c, usuario).listar() if f["url_normalizada"] == url])


def puente(c, page_id):  # noqa: F811
    return filas(c, "SELECT usuario_id, oferta_usuaria_id, ambigua FROM ofertas_notion "
                    "WHERE notion_page_id = :p", p=page_id)


def test_a_deleted_offer_does_not_come_back_on_a_second_run(c, cuentas):  # noqa: F811
    vero = cuentas.ids["vero"]
    primero = copiar(c, cuentas)
    assert primero["omitidas"] == {"skipped: deleted by the user": 0}
    eliminar(c, vero, JOBS_7)
    antes = volcado(c)  # includes the tombstone and no application, documents or events of that row

    informe = copiar(c, cuentas)

    assert de(c, vero, JOBS_7) == 0
    assert volcado(c) == antes
    assert informe["omitidas"] == {"skipped: deleted by the user": 1}
    assert informe["filas"] == primero["filas"] - 1
    assert sum(n for _, _, n in informe["por_usuaria_y_estado"]) == informe["filas"]


def test_the_tombstone_holds_when_the_page_changes_url(c, cuentas):  # noqa: F811
    vero = cuentas.ids["vero"]
    copiar(c, cuentas, "ficha_normal")
    eliminar(c, vero, JOBS_1)
    cambiada = paginas("ficha_normal")
    cambiada[0]["properties"]["Link oferta"]["url"] = "https://acme.test/jobs/1-moved"

    informe = migrar.migrar(c, cambiada, cuentas.usuarias, veronica_email=cuentas.email_vero)

    assert RepositorioCandidaturas(c, vero).listar() == []
    assert informe["filas"] == 0 and informe["omitidas"] == {"skipped: deleted by the user": 1}
    assert puente(c, "00000001000040008000000000000001") == [(None, None, False)]


def test_a_new_page_of_a_deleted_offer_is_linked_to_nothing(c, cuentas):  # noqa: F811
    vero = cuentas.ids["vero"]
    copiar(c, cuentas, "ficha_normal")
    eliminar(c, vero, JOBS_1)
    repetida = paginas("ficha_normal")
    repetida[0]["id"] = "00000099-0000-4000-8000-000000000099"

    informe = migrar.migrar(c, repetida, cuentas.usuarias, veronica_email=cuentas.email_vero)

    assert de(c, vero, JOBS_1) == 0
    assert informe["omitidas"] == {"skipped: deleted by the user": 1}
    assert puente(c, "00000099000040008000000000000099") == [(None, None, False)]


def test_one_user_deleting_a_shared_page_keeps_the_other_row(c, cuentas):  # noqa: F811
    vero, ana = cuentas.ids["vero"], cuentas.ids["ana"]
    copiar(c, cuentas, "dos_usuarias")  # ambiguous page: no tombstone, only her footprint
    url = RepositorioCandidaturas(c, vero).listar()[0]["url_normalizada"]
    eliminar(c, vero, url)

    informe = copiar(c, cuentas, "dos_usuarias")

    assert (de(c, vero, url), de(c, ana, url)) == (0, 1)
    assert informe["filas"] == 1 and informe["omitidas"] == {"skipped: deleted by the user": 1}


def test_a_restored_row_is_counted_again(c, cuentas):  # noqa: F811
    vero = cuentas.ids["vero"]
    copiar(c, cuentas, "ficha_normal")
    assert eliminar(c, vero, JOBS_1).restaurar(JOBS_1)  # the footprint is lifted

    informe = copiar(c, cuentas, "ficha_normal")

    assert de(c, vero, JOBS_1) == 1
    assert informe["filas"] == 1 and informe["omitidas"] == {"skipped: deleted by the user": 0}


# --- the command: a fake Notion that only reads ---------------------------------------------------

class NotionDeSoloLectura:
    """Stands in for `requests`: two-result pages for the queries, any write is an error."""

    def __init__(self, ofertas, usuarias):
        self.ofertas, self.usuarias = ofertas, usuarias

    def post(self, url, json=None, **_):
        assert url.endswith("/query"), f"write to Notion: POST {url}"
        datos = self.usuarias if "data_sources" in url else self.ofertas
        desde = int(json.get("start_cursor", 0))
        hay = desde + 2 < len(datos)
        return _Respuesta({"results": datos[desde:desde + 2], "has_more": hay,
                           "next_cursor": str(desde + 2) if hay else None})

    def __getattr__(self, nombre):
        raise AssertionError(f"unexpected call to Notion: {nombre}")


class _Respuesta:
    def __init__(self, datos):
        self.datos = datos

    def raise_for_status(self):
        pass

    def json(self):
        return self.datos


@pytest.fixture
def mandato(motor, url_de_pruebas, monkeypatch, tmp_path):  # noqa: F811
    """Runs `main` against the test database; accounts are committed and removed afterwards."""
    with motor.begin() as conexion:
        cuentas = Cuentas(conexion)
    monkeypatch.setenv("DATABASE_URL", url_de_pruebas)
    monkeypatch.setenv("DATABASE_URL_PRODUCCION", "postgresql://u:p@prod.neon.test/neondb")
    monkeypatch.setenv("NOTION_TOKEN_LECTURA", "secret-token")
    monkeypatch.setenv("NOTION_DB_OFERTAS", "db-ofertas")
    monkeypatch.setattr(notion, "NOTION_DS_USUARIOS", "ds-usuarios")
    monkeypatch.setattr(notion, "NOTION_TOKEN", "")

    def ejecutar(modo, *nombres):
        monkeypatch.setattr(notion, "requests", NotionDeSoloLectura(paginas(*nombres), cuentas.usuarias))
        informe = tmp_path / "informe.json"
        informe.unlink(missing_ok=True)
        codigo = migrar.main([modo, "--veronica-email", cuentas.email_vero, "--informe", str(informe)])
        return codigo, json.loads(informe.read_text()) if informe.exists() else None

    def mias():
        with motor.connect() as conexion:
            return conexion.execute(text("SELECT count(*) FROM ofertas_usuaria WHERE usuario_id IN (:v, :a)"),
                                    {"v": cuentas.ids["vero"], "a": cuentas.ids["ana"]}).scalar_one()

    yield ejecutar, mias
    with motor.begin() as conexion:
        # the links go first: 0011 rejects its own ON DELETE SET NULL on ofertas_notion
        conexion.execute(text("DELETE FROM ofertas_notion WHERE notion_page_id = ANY(:p)"),
                         {"p": [notion.normalizar_id(p["id"]) for p in paginas(*TODAS)]})
        conexion.execute(text("DELETE FROM usuarios WHERE id IN (:v, :a)"),
                         {"v": cuentas.ids["vero"], "a": cuentas.ids["ana"]})
        conexion.execute(text("DELETE FROM ofertas WHERE url_normalizada LIKE 'https://acme.test/jobs/%'"))


def test_the_dry_run_reports_the_counts_and_leaves_no_rows(mandato):
    ejecutar, mias = mandato
    codigo, informe = ejecutar("--simulacro", *TODAS)
    assert codigo == 0 and informe["filas"] == 7 and informe["simulacro"] is True
    assert mias() == 0


def test_the_real_run_commits_and_only_reads_notion(mandato):
    ejecutar, mias = mandato
    codigo, informe = ejecutar("--aplicar", *TODAS)  # the fake fails on any write
    assert codigo == 0 and informe["paginas"] == 7  # every query page was followed
    assert mias() == 7


def test_a_user_without_account_exits_with_error_and_writes_nothing(mandato, capsys):
    ejecutar, mias = mandato
    codigo, _ = ejecutar("--aplicar", "ficha_normal", "usuaria_sin_cuenta")
    assert codigo != 0 and mias() == 0
    assert "Nadia Sin Cuenta" in capsys.readouterr().err


def test_the_final_copy_needs_the_truncate_of_the_runbook(c, cuentas):  # noqa: F811
    """The copy never rewrites a row, so over an earlier copy a state that moved in Notion stops the
    recount. Emptying the tables with the statement of the cut runbook (F1-9) lets it through."""
    runbook = Path(__file__).resolve().parent.parent / "docs" / "RUNBOOK-corte-notion.md"
    vaciar = re.search(r"^TRUNCATE [^;]+;", runbook.read_text(), re.MULTILINE).group()
    movidas = paginas("ficha_normal")
    movidas[0]["properties"]["Estado"]["select"]["name"] = "Entrevista"
    copiar(c, cuentas, "ficha_normal")

    with pytest.raises(migrar.ParadaDeCopia, match="recount"):
        with c.begin_nested():
            migrar.migrar(c, movidas, cuentas.usuarias, veronica_email=cuentas.email_vero)

    c.execute(text(vaciar))
    migrar.migrar(c, movidas, cuentas.usuarias, veronica_email=cuentas.email_vero)
    assert filas(c, "SELECT estado FROM ofertas_usuaria") == [("Entrevista",)]
