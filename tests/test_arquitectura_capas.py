"""The layers of `cvserver/` only import inwards. Checked on the syntax tree, deny by default, so
function-local and TYPE_CHECKING imports count too."""
import ast
import subprocess
import sys
from pathlib import Path

import pytest

import fuente_datos

RAIZ = Path(__file__).resolve().parent.parent
PAQUETE = RAIZ / "cvserver"

# Standard library that does no I/O and reaches no process or global state.
STDLIB_PURA = ("__future__", "abc", "collections", "dataclasses", "datetime", "decimal", "enum",
               "functools", "itertools", "math", "operator", "re", "string", "types", "typing",
               "unicodedata")
PERMITIDO = {
    "__init__": (),
    "dominio": (*STDLIB_PURA, "pydantic", "cvserver.dominio"),
    "puertos": ("__future__", "typing", "abc", "dataclasses", "cvserver.dominio", "cvserver.puertos"),
    "aplicacion": (*STDLIB_PURA, "cvserver.dominio", "cvserver.puertos", "cvserver.aplicacion"),
    # The composition root may name adapters, but only inside functions (see `violaciones`).
    "composicion": (*sys.stdlib_module_names, "cvserver"),
}


def _importados(nodo, modulo):
    """The dotted names one node brings in; relative imports are resolved against `modulo`."""
    if isinstance(nodo, ast.Import):
        return [alias.name for alias in nodo.names]
    if isinstance(nodo, ast.ImportFrom):
        base = modulo.split(".")[:-nodo.level] if nodo.level else []
        if nodo.level and not base:
            return ["<above cvserver>"]
        origen = ".".join(base + ([nodo.module] if nodo.module else []))
        return [origen if a.name == "*" else f"{origen}.{a.name}" for a in nodo.names]
    if isinstance(nodo, ast.Call):  # dynamic imports would walk around the rule
        llamada = getattr(nodo.func, "id", getattr(nodo.func, "attr", None))
        return [llamada] if llamada in ("__import__", "import_module") else []
    return []


def violaciones(codigo, modulo, capa):
    """What `modulo`, a module of layer `capa`, imports and may not."""
    if capa not in PERMITIDO:
        return [f"layer {capa!r} has no rules yet"]
    permitido, arbol = PERMITIDO[capa], ast.parse(codigo)
    nodos = set(ast.walk(arbol))
    if capa == "composicion":  # lazy imports are how the adapters are chosen
        nodos -= {n for f in ast.walk(arbol) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
                  for n in ast.walk(f)}
    return [nombre for nodo in nodos for nombre in _importados(nodo, modulo)
            if not any(nombre == e or nombre.startswith(e + ".") for e in permitido)]


def _modulo(ruta):
    return ".".join(ruta.relative_to(RAIZ).with_suffix("").parts)


def test_every_module_respects_its_layer():
    encontradas = {}
    for ruta in PAQUETE.rglob("*.py"):
        capa = ruta.relative_to(PAQUETE).parts[0].removesuffix(".py")
        if mal := violaciones(ruta.read_text(), _modulo(ruta), capa):
            encontradas[_modulo(ruta)] = mal
    assert not encontradas


@pytest.mark.parametrize("capa", ["dominio", "puertos"])
def test_the_layer_has_something_to_check(capa):
    modulos = [r for r in (PAQUETE / capa).rglob("*.py") if r.name != "__init__.py"]
    assert modulos
    assert any(isinstance(n, (ast.Import, ast.ImportFrom))
               for r in modulos for n in ast.walk(ast.parse(r.read_text())))


@pytest.mark.parametrize("capa, codigo", [
    ("dominio", "import requests"),
    ("dominio", "import os"),
    ("dominio", "from ..puertos import x"),
    ("dominio", 'importlib.import_module("x")'),
    ("puertos", "from cvserver import composicion"),
    ("puertos", "def f():\n    import fuente_postgres"),
    ("composicion", "import fuente_postgres"),
])
def test_the_checker_rejects(capa, codigo):
    assert violaciones(codigo, f"cvserver.{capa}.t", capa)


@pytest.mark.parametrize("codigo", ["import re", "from typing import NamedTuple"])
def test_the_checker_accepts(codigo):
    assert violaciones(codigo, "cvserver.dominio.t", "dominio") == []


def test_the_state_machine_has_left_the_root():
    assert not (RAIZ / "transiciones.py").exists()


@pytest.mark.parametrize("nombre, origen", [
    ("FUENTES", "composicion"), ("actual", "composicion"), ("fuente", "composicion"),
    ("AltaSinInvitacion", "puertos"), ("Fuente", "puertos"), ("FuenteOfertas", "puertos"),
    ("FuenteUsuarias", "puertos"),
])
def test_the_facade_hands_out_the_same_object(nombre, origen):
    modulo = __import__(f"cvserver.{origen}", fromlist=[nombre])
    assert getattr(fuente_datos, nombre) is getattr(modulo, nombre)


@pytest.mark.parametrize("codigo", [
    "import api",
    "import sys, fuente_postgres; assert 'fuente_datos' not in sys.modules",
    "import sys, cvserver.composicion; assert not {'fuente_postgres', 'fuente_notion'} & set(sys.modules)",
])
def test_a_clean_process_can(codigo):
    r = subprocess.run([sys.executable, "-c", codigo], cwd=RAIZ, capture_output=True, text=True,
                       env={"PYTHON_DOTENV_DISABLED": "1"})
    assert r.returncode == 0, r.stderr
