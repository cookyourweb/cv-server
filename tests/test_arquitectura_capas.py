"""The layers of `cvserver/` only import inwards. Checked on the syntax tree, deny by default, so
function-local and TYPE_CHECKING imports count too."""
import ast
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
PAQUETE = RAIZ / "cvserver"

# Standard library that does no I/O and reaches no process or global state.
STDLIB_PURA = ("__future__", "abc", "collections", "dataclasses", "datetime", "decimal", "enum",
               "functools", "itertools", "math", "operator", "re", "string", "types", "typing",
               "unicodedata")
PERMITIDO = {"dominio": (*STDLIB_PURA, "pydantic", "cvserver.dominio")}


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
    permitido = PERMITIDO[capa]
    return [nombre for nodo in ast.walk(ast.parse(codigo)) for nombre in _importados(nodo, modulo)
            if not any(nombre == e or nombre.startswith(e + ".") for e in permitido)]


def _modulo(ruta):
    return ".".join(ruta.relative_to(RAIZ).with_suffix("").parts)


def test_every_module_respects_its_layer():
    encontradas = {_modulo(r): v for r in (PAQUETE / "dominio").rglob("*.py")
                   if (v := violaciones(r.read_text(), _modulo(r), "dominio"))}
    assert not encontradas


@pytest.mark.parametrize("capa", ["dominio"])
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
])
def test_the_checker_rejects(capa, codigo):
    assert violaciones(codigo, f"cvserver.{capa}.t", capa)


@pytest.mark.parametrize("codigo", ["import re", "from typing import NamedTuple"])
def test_the_checker_accepts(codigo):
    assert violaciones(codigo, "cvserver.dominio.t", "dominio") == []


def test_the_state_machine_has_left_the_root():
    assert not (RAIZ / "transiciones.py").exists()
