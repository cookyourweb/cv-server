"""scripts/exportar_a_notion.py: the way back to Notion after the cut (F1-9, R27, R28).

The database is an in-memory SQLite with the columns the export reads (its SQL is portable on
purpose) and Notion is a fake behind `requests`, so no test needs PostgreSQL or the network.
One `bd` test in test_exportar_a_notion_bd.py runs the same SQL on the real schema.
"""
import copy
import importlib.util
import json
import sqlite3
import sys
import uuid
from datetime import datetime
from pathlib import Path

import pytest
import requests
from sqlalchemy import create_engine, text

import notion
from test_exportacion_notion import TIPOS

RAIZ = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("exportar_a_notion", RAIZ / "scripts" / "exportar_a_notion.py")
exportar = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = exportar
_spec.loader.exec_module(exportar)

# SQLite has no timestamp type: instants are compared as "YYYY-MM-DD HH:MM:SS+00:00" text.
sqlite3.register_adapter(datetime, lambda instante: instante.isoformat(sep=" "))

VERO, ANA = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
VERO_NOTION, ANA_NOTION = "a" * 32, "b" * 32
BASE = "c" * 32
CORTE = datetime.fromisoformat("2027-01-03T18:00:00+01:00")  # 17:00 UTC
ANTES, DESPUES = "2027-01-03 16:59:00+00:00", "2027-01-03 17:01:00+00:00"

ESQUEMA = """
CREATE TABLE ofertas (id TEXT PRIMARY KEY, url TEXT, empresa TEXT, puesto TEXT, descripcion TEXT DEFAULT '',
  ubicacion TEXT, modalidad TEXT, salario_publicado TEXT, tipo_contrato TEXT, idioma TEXT,
  fecha_publicacion TEXT, contacto_nombre TEXT, contacto_email TEXT, contacto_telefono TEXT,
  url_normalizada TEXT);
CREATE TABLE ofertas_usuaria (id TEXT PRIMARY KEY, usuario_id TEXT, oferta_id TEXT, estado TEXT, notas TEXT,
  encaje INTEGER, avisos TEXT DEFAULT '[]', correcciones TEXT DEFAULT '{}', fase TEXT, seguimiento TEXT,
  fecha_entrevista TEXT, formato_tecnico TEXT, palabras_clave TEXT, verificada BOOLEAN DEFAULT false,
  link_prep TEXT, creado_en TEXT, actualizado_en TEXT);
CREATE TABLE candidaturas (id TEXT PRIMARY KEY, usuario_id TEXT, oferta_usuaria_id TEXT, via_envio TEXT,
  modo_contratacion TEXT, fecha_envio TEXT, email_enviado TEXT, actualizado_en TEXT);
CREATE TABLE documentos (usuario_id TEXT, candidatura_id TEXT, tipo TEXT, link_drive TEXT, nombre TEXT,
  texto TEXT, aviso_autonoma BOOLEAN DEFAULT false);
CREATE TABLE eventos (usuario_id TEXT, candidatura_id TEXT, tipo TEXT, fecha TEXT);
CREATE TABLE ofertas_notion (notion_page_id TEXT PRIMARY KEY, usuario_id TEXT, oferta_usuaria_id TEXT,
  ambigua BOOLEAN DEFAULT false);
CREATE TABLE huellas_eliminadas (usuario_id TEXT, url_normalizada TEXT, eliminada_en TEXT)
"""


def _respuesta(codigo, cuerpo, cabeceras=None):
    r = requests.Response()
    r.status_code = codigo
    r.headers.update(cabeceras or {})
    foto = copy.deepcopy(cuerpo)
    r.json = lambda: foto
    return r


class NotionFalso:
    """The offers database: schema, query by filter, create and patch. Like Notion, it rejects a
    property the database does not have or a value of another type."""

    def __init__(self, monkeypatch, tipos=TIPOS):
        self.tipos, self.paginas, self.escrituras, self.limitar, self.rotas = dict(tipos), {}, [], 0, set()
        monkeypatch.setattr(notion, "NOTION_TOKEN", "secreto-de-prueba")
        monkeypatch.setattr(notion, "NOTION_DB_OFERTAS", BASE)
        monkeypatch.setattr(notion.requests, "get", self._get)
        monkeypatch.setattr(notion.requests, "post", self._post)
        monkeypatch.setattr(notion.requests, "patch", self._patch)
        monkeypatch.setattr(exportar.time, "sleep", lambda s: None)

    def nueva(self, duenas=(VERO_NOTION,), **props) -> str:
        pagina_id = uuid.uuid4().hex
        self.paginas[pagina_id] = {**props, "Usuario": {"relation": [{"id": d} for d in duenas]}}
        return pagina_id

    def valor(self, pagina_id, nombre):
        """The plain value of a stored property."""
        prop = self.paginas[pagina_id][nombre]
        tipo = self.tipos[nombre]
        dato = prop[tipo]
        if tipo in ("title", "rich_text"):
            return "".join(t["text"]["content"] for t in dato)
        if tipo in ("select", "date"):
            return dato and dato["name" if tipo == "select" else "start"]
        if tipo == "multi_select":
            return [o["name"] for o in dato]
        return dato

    def _get(self, url, **kw):
        return _respuesta(200, {"properties": {n: {"type": t} for n, t in self.tipos.items()}})

    def _valida(self, props):
        return all(nombre in self.tipos and list(valor) == [self.tipos[nombre]] for nombre, valor in props.items())

    def _post(self, url, json, **kw):
        if url.endswith("/query"):
            return _respuesta(200, {"results": [
                {"id": str(uuid.UUID(i)), "properties": p} for i, p in self.paginas.items()
                if all(self._cumple(p, f) for f in json["filter"]["and"])], "has_more": False})
        if not self._valida(json["properties"]):
            return _respuesta(400, {})
        assert json["parent"] == {"database_id": BASE}
        pagina_id = uuid.uuid4().hex
        self.paginas[pagina_id] = copy.deepcopy(json["properties"])
        self.escrituras.append(("crear", pagina_id, json["properties"]))
        return _respuesta(200, {"id": str(uuid.UUID(pagina_id))})

    def _cumple(self, props, filtro):
        prop = props.get(filtro["property"]) or {}
        if "relation" in filtro:
            return filtro["relation"]["contains"] in [r["id"] for r in prop.get("relation") or []]
        if "url" in filtro:
            return prop.get("url") == filtro["url"]["equals"]
        tipo = "title" if "title" in filtro else "rich_text"
        return "".join(t["text"]["content"] for t in prop.get(tipo) or []) == filtro[tipo]["equals"]

    def _patch(self, url, json, **kw):
        pagina_id = url.rsplit("/", 1)[-1]
        if self.limitar:
            self.limitar -= 1
            return _respuesta(429, {}, {"Retry-After": "1"})
        if pagina_id in self.rotas or pagina_id not in self.paginas:
            return _respuesta(404, {})
        if not self._valida(json["properties"]):
            return _respuesta(400, {})
        self.paginas[pagina_id].update(copy.deepcopy(json["properties"]))
        self.escrituras.append(("actualizar", pagina_id, json["properties"]))
        return _respuesta(200, {"id": pagina_id})


class Neon:
    """Rows of the personal layer, written the way the columns hold them."""

    def __init__(self):
        self.motor = create_engine("sqlite://")
        self.c = self.motor.connect()
        for sentencia in ESQUEMA.split(";"):
            self.c.execute(text(sentencia))

    def meter(self, tabla, **valores):
        self.c.execute(text(f"INSERT INTO {tabla} ({', '.join(valores)}) "
                            f"VALUES ({', '.join(':' + k for k in valores)})"), valores)

    def fila(self, usuaria=VERO, empresa="Acme", puesto="Dev", url="https://acme.test/1", cambiada=DESPUES,
             oferta=None, paginas=(), **personal) -> str:
        oferta_id, fila_id = str(uuid.uuid4()), str(uuid.uuid4())
        self.meter("ofertas", id=oferta_id, url=url, empresa=empresa, puesto=puesto,
                   url_normalizada=url or f"sin-url:{empresa}", **(oferta or {}))
        for columna in ("avisos", "correcciones"):
            if columna in personal:
                personal[columna] = json.dumps(personal[columna])
        self.meter("ofertas_usuaria", id=fila_id, usuario_id=usuaria, oferta_id=oferta_id,
                   creado_en=ANTES, actualizado_en=cambiada, **{"estado": "Pendiente", **personal})
        for pagina_id in paginas:
            self.meter("ofertas_notion", notion_page_id=pagina_id, usuario_id=usuaria, oferta_usuaria_id=fila_id)
        return fila_id

    def candidatura(self, fila_id, usuaria=VERO, cambiada=DESPUES, cv=None, carta=None, enviada=None, **campos):
        cand = str(uuid.uuid4())
        self.meter("candidaturas", id=cand, usuario_id=usuaria, oferta_usuaria_id=fila_id,
                   actualizado_en=cambiada, **campos)
        if cv:
            self.meter("documentos", usuario_id=usuaria, candidatura_id=cand, tipo="cv", link_drive=cv, nombre="cv.docx")
        if carta:
            self.meter("documentos", usuario_id=usuaria, candidatura_id=cand, tipo="carta", texto=carta,
                       aviso_autonoma=True)
        if enviada:
            self.meter("eventos", usuario_id=usuaria, candidatura_id=cand, tipo="enviado_empresa", fecha=enviada)
        return cand

    def mapeo(self, fila_id) -> list:
        return list(self.c.execute(text("SELECT notion_page_id FROM ofertas_notion WHERE oferta_usuaria_id = :i "
                                        "AND usuario_id = :u ORDER BY 1"), {"i": fila_id, "u": VERO}).scalars())


@pytest.fixture
def neon():
    base = Neon()
    yield base
    base.motor.dispose()


@pytest.fixture
def falso(monkeypatch):
    return NotionFalso(monkeypatch)


def correr(neon, simulacro=False, corte=CORTE):
    return exportar.exportar(neon.c, VERO, VERO_NOTION, corte, simulacro=simulacro, confirmar=neon.c.commit)


# --- What goes out ------------------------------------------------------------------------------

def test_only_her_rows_changed_after_the_cut_are_exported(neon, falso):
    nueva, vieja = falso.nueva(), falso.nueva()
    neon.fila(empresa="Acme", url="https://acme.test/1", paginas=[nueva], estado="Enviado")
    neon.fila(empresa="Old", url="https://old.test/1", paginas=[vieja], estado="Rechazado", cambiada=ANTES)

    informe = correr(neon)

    assert [e[1] for e in falso.escrituras] == [nueva]
    assert falso.valor(nueva, "Estado") == "Enviado"
    assert informe["filas"] == 1 and informe["actualizadas"] == 1 and informe["creadas"] == 0


def test_another_users_rows_are_never_exported(neon, falso):
    """R27: not by patching her page, not by creating one, not by mixing her documents in."""
    hers, suya = falso.nueva(duenas=(ANA_NOTION,)), falso.nueva()
    fila_ana = neon.fila(usuaria=ANA, empresa="Ana Co", url="https://ana.test/1", paginas=[hers], estado="Entrevista")
    neon.candidatura(fila_ana, usuaria=ANA, carta="private letter of Ana")
    neon.fila(usuaria=ANA, empresa="Ana New", url="https://ana.test/2")  # no mapping: would be created
    neon.fila(paginas=[suya])

    informe = correr(neon)

    assert [e[1] for e in falso.escrituras] == [suya] and informe["filas"] == 1
    assert "Ana" not in json.dumps(falso.escrituras)


@pytest.mark.parametrize("corte, exportadas", [
    ("2027-01-03T17:00:00+00:00", 1), ("2027-01-03T18:00:00+01:00", 1), ("2027-01-03T18:02:00+01:00", 0)])
def test_the_cut_is_compared_as_an_instant_whatever_the_offset(neon, falso, corte, exportadas):
    neon.fila()
    assert correr(neon, corte=datetime.fromisoformat(corte))["filas"] == exportadas


def test_a_row_whose_application_changed_after_the_cut_goes_too(neon, falso):
    """A CV generated after the cut touches `candidaturas`, not the personal row."""
    pagina_id = falso.nueva()
    fila = neon.fila(paginas=[pagina_id], cambiada=ANTES)
    neon.candidatura(fila, cv="https://drive.test/cv")

    correr(neon)

    assert falso.valor(pagina_id, "Link CV Drive") == "https://drive.test/cv"
    assert falso.valor(pagina_id, "CV usado") == "cv.docx"


def test_every_mapped_page_of_a_merged_row_is_patched(neon, falso):
    paginas = sorted([falso.nueva(), falso.nueva()])
    neon.fila(paginas=paginas, estado="Entrevista")
    correr(neon)
    assert [falso.valor(p, "Estado") for p in paginas] == ["Entrevista", "Entrevista"]


# --- Create, and never twice ---------------------------------------------------------------------

def test_a_row_without_a_page_is_created_for_her_and_mapped(neon, falso):
    fila = neon.fila(estado="Aprobado")

    informe = correr(neon)

    (_, pagina_id, enviado), = falso.escrituras
    assert informe["creadas"] == 1 and neon.mapeo(fila) == [pagina_id]
    assert falso.valor(pagina_id, "Empresa") == "Acme" and falso.valor(pagina_id, "Estado") == "Aprobado"
    assert enviado["Usuario"] == {"relation": [{"id": VERO_NOTION}]}
    assert "Notas" not in enviado  # nothing to clear on a new page


def test_running_it_twice_does_not_duplicate_anything(neon, falso):
    neon.fila()
    neon.fila(empresa="Beta", url=None)
    correr(neon)

    informe = correr(neon)

    assert len(falso.paginas) == 2 and informe["creadas"] == 0 and informe["actualizadas"] == 2


@pytest.mark.parametrize("url", ["https://acme.test/1", None])
def test_a_page_already_in_notion_is_adopted_instead_of_duplicated(neon, falso, url):
    """The mapping can be missing: the run died after creating, or the row was deleted and restored."""
    existente = falso.nueva(**{"Link oferta": {"url": url},
                               "Empresa": {"title": [{"text": {"content": "Acme"}}]},
                               "Puesto": {"rich_text": [{"text": {"content": "Dev"}}]}})
    fila = neon.fila(url=url)

    informe = correr(neon)

    assert informe["creadas"] == 0 and neon.mapeo(fila) == [existente] and len(falso.paginas) == 1


def test_a_page_left_without_a_row_is_pointed_at_the_adopted_one(neon, falso):
    """A tombstone or an ambiguous page (D21/D9) already holds that page id in `ofertas_notion`."""
    existente = falso.nueva(**{"Link oferta": {"url": "https://acme.test/1"}})
    neon.meter("ofertas_notion", notion_page_id=existente, ambigua=True)
    fila = neon.fila()

    correr(neon)

    assert neon.mapeo(fila) == [existente]


@pytest.mark.parametrize("duenas", [(ANA_NOTION,), (VERO_NOTION, ANA_NOTION)])
def test_a_page_of_somebody_else_or_shared_is_never_adopted(neon, falso, duenas):
    ajena = falso.nueva(duenas=duenas, **{"Link oferta": {"url": "https://acme.test/1"}})
    fila = neon.fila()

    informe = correr(neon)

    assert informe["creadas"] == 1 and ajena not in neon.mapeo(fila)
    assert ajena not in [e[1] for e in falso.escrituras]


# --- Dry run, failures, deletions ----------------------------------------------------------------

def test_the_dry_run_writes_nothing_and_says_what_it_would_do(neon, falso):
    pagina_id = falso.nueva()
    neon.fila(paginas=[pagina_id])
    fila = neon.fila(empresa="Beta", url="https://beta.test/1")

    informe = correr(neon, simulacro=True)

    assert falso.escrituras == [] and neon.mapeo(fila) == []
    assert (informe["actualizadas"], informe["creadas"]) == (1, 1)


def test_one_page_that_fails_does_not_stop_the_rest_and_is_reported(neon, falso):
    rota, sana = falso.nueva(), falso.nueva()
    falso.rotas.add(rota)
    neon.fila(empresa="Rota", url="https://rota.test/1", paginas=[rota])
    neon.fila(empresa="Sana", url="https://sana.test/1", paginas=[sana])

    informe = correr(neon)

    assert [e[1] for e in falso.escrituras] == [sana]
    assert informe["fallidas"] == [{"empresa": "Rota", "puesto": "Dev", "error": "HTTPError (HTTP 404)"}]
    assert informe["actualizadas"] == 1


def test_a_rate_limit_is_waited_out(neon, falso):
    pagina_id = falso.nueva()
    neon.fila(paginas=[pagina_id])
    falso.limitar = 2
    assert correr(neon)["fallidas"] == [] and falso.escrituras[0][1] == pagina_id


def test_what_she_deleted_after_the_cut_is_listed_not_exported(neon, falso):
    for usuaria, url, cuando in ((VERO, "https://gone.test", DESPUES), (VERO, "https://older.test", ANTES),
                                 (ANA, "https://ana.test", DESPUES)):
        neon.meter("huellas_eliminadas", usuario_id=usuaria, url_normalizada=url, eliminada_en=cuando)

    informe = correr(neon)

    assert informe["eliminadas_tras_el_corte"] == ["https://gone.test"] and falso.escrituras == []


def test_a_source_she_corrected_is_reported_because_notion_has_no_property_for_it(neon, falso):
    pagina_id = falso.nueva()
    neon.fila(paginas=[pagina_id], correcciones={"fuente": "A friend"})
    neon.fila(empresa="Beta", url="https://beta.test/1")
    neon.fila(usuaria=ANA, empresa="Ana Co", url="https://ana.test/1", correcciones={"fuente": "Ana source"})

    informe = correr(neon)

    assert informe["fuente_no_exportada"] == [{"empresa": "Acme", "puesto": "Dev", "fuente": "A friend"}]
    assert informe["fallidas"] == [] and "A friend" not in json.dumps(falso.escrituras)
