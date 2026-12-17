"""TDD - error responses must not leak exception text, and inputs are size-capped.

1. Several Flask routes returned `str(e)` to the client (provider messages, Notion
   errors...). The client gets a generic message; the type is logged via `privacidad`.
2. The offer description had no size limit: a huge text costs tokens and is a prompt-
   injection vector. It is capped in the shared cores (Flask and FastAPI).
"""
import ast
import pathlib

import pytest

import server
from errores import CVError

RAIZ = pathlib.Path(server.__file__).parent


def _str_e_en_respuestas(fichero: str) -> list[int]:
    """Lines where `str(<exception>)` reaches a client: jsonify(...), CVError(...) or HTTPException(...)."""
    arbol = ast.parse((RAIZ / fichero).read_text(encoding="utf-8"))
    lineas = []
    for nodo in ast.walk(arbol):
        if not isinstance(nodo, ast.Call):
            continue
        nombre = getattr(nodo.func, "id", None) or getattr(nodo.func, "attr", None)
        if nombre not in {"jsonify", "CVError", "HTTPException"}:
            continue
        for hijo in ast.walk(nodo):
            if (isinstance(hijo, ast.Call) and getattr(hijo.func, "id", None) == "str"
                    and hijo.args and isinstance(hijo.args[0], ast.Name) and hijo.args[0].id == "e"):
                lineas.append(nodo.lineno)
    return lineas


@pytest.mark.parametrize("fichero", ["server.py", "api.py"])
def test_ninguna_respuesta_devuelve_str_de_la_excepcion(fichero):
    assert _str_e_en_respuestas(fichero) == []


def test_la_descripcion_demasiado_larga_se_rechaza_antes_de_gastar(monkeypatch):
    llamado = []
    monkeypatch.setattr(server, "buscar_oferta_en_notion", lambda *a, **k: llamado.append(1))
    with pytest.raises(CVError) as exc:
        server.generar_cv_core("a@example.com", "Empresa", "Puesto",
                               descripcion="x" * (server.MAX_DESCRIPCION + 1), idioma_in="es")
    assert exc.value.status == 400
    assert llamado == []


def test_la_carta_tambien_rechaza_la_descripcion_demasiado_larga(monkeypatch):
    monkeypatch.setattr(server, "buscar_oferta_en_notion", lambda *a, **k: None)
    with pytest.raises(CVError) as exc:
        server.generar_carta_core("a@example.com", "Empresa", "Puesto",
                                  descripcion="x" * (server.MAX_DESCRIPCION + 1), idioma_in="es")
    assert exc.value.status == 400


def test_empresa_y_puesto_tambien_tienen_tope():
    with pytest.raises(CVError) as exc:
        server.generar_cv_core("a@example.com", "E" * (server.MAX_EMPRESA + 1), "Puesto",
                               descripcion="d", idioma_in="es")
    assert exc.value.status == 400


def test_el_fallo_de_clave_propia_se_explica_sin_detalles_del_proveedor():
    error = RuntimeError("La clave propia no es válida o la llamada falló: 401 invalid_api_key sk-...")
    assert server._mensaje_de_fallo_llm(error) == "La clave propia no es válida o la llamada falló"
    assert server._mensaje_de_fallo_llm(RuntimeError("upstream 500 body...")) .startswith("Todos los LLMs fallaron")
