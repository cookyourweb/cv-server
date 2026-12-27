"""The command line of scripts/exportar_a_notion.py (F1-9): arguments, environment, exit codes and
that no secret is ever printed or taken as an argument."""
import json

import pytest

import notion
from test_exportar_a_notion import VERO, VERO_NOTION, BASE, exportar, falso, neon  # noqa: F401

@pytest.fixture
def entorno(monkeypatch, neon, falso):
    for nombre, valor in {"DATABASE_URL": "postgresql://user:clave-bd@h.test/db", "NOTION_TOKEN": "secreto-de-prueba",
                          "NOTION_DB_OFERTAS": BASE, "NOTION_DB_USUARIOS": "d" * 32}.items():
        monkeypatch.setenv(nombre, valor)
    monkeypatch.setattr(exportar.base_de_datos, "crear_motor", lambda url: neon.motor)
    monkeypatch.setattr(exportar.usuarias, "id_por_emails", lambda emails, c: VERO)
    monkeypatch.setattr(notion, "buscar_usuario_por_email", lambda email: {"notion_id": VERO_NOTION})
    return monkeypatch


ARGUMENTOS = ["--corte", "2027-01-03T18:00:00+01:00", "--veronica-email", "me@example.com"]


def test_the_command_prints_the_report_and_keeps_secrets_out(entorno, neon, falso, capsys):
    neon.fila()
    neon.c.commit()

    assert exportar.main([*ARGUMENTOS, "--aplicar"]) == 0

    salida = capsys.readouterr()
    informe = json.loads(salida.out)
    assert informe["simulacro"] is False and informe["creadas"] == 1
    assert "secreto-de-prueba" not in salida.out + salida.err


def test_the_command_fails_with_code_1_when_a_row_fails(entorno, neon, falso, capsys):
    rota = falso.nueva()
    falso.rotas.add(rota)
    neon.fila(paginas=[rota])
    neon.c.commit()
    assert exportar.main([*ARGUMENTOS, "--aplicar"]) == 1


@pytest.mark.parametrize("falta", ["DATABASE_URL", "NOTION_TOKEN", "NOTION_DB_OFERTAS", "NOTION_DB_USUARIOS"])
def test_a_missing_variable_stops_before_anything(entorno, falso, capsys, falta):
    entorno.delenv(falta)
    assert exportar.main([*ARGUMENTOS, "--aplicar"]) == 1
    assert falta in capsys.readouterr().err and falso.escrituras == []


@pytest.mark.parametrize("donde, funcion, motivo", [
    ("usuarias", lambda emails, c: None, "no account"),
    ("notion", lambda email: None, "Users database")])
def test_an_unknown_owner_stops_before_anything(entorno, neon, falso, capsys, donde, funcion, motivo):
    if donde == "usuarias":
        entorno.setattr(exportar.usuarias, "id_por_emails", funcion)
    else:
        entorno.setattr(notion, "buscar_usuario_por_email", funcion)
    neon.fila()
    assert exportar.main([*ARGUMENTOS, "--aplicar"]) == 1
    assert motivo in capsys.readouterr().err and falso.escrituras == []


def test_an_unexpected_error_never_prints_the_connection_string(entorno, capsys):
    def explotar(url):
        raise RuntimeError(f"cannot connect to {url} with secreto-de-prueba")
    entorno.setattr(exportar.base_de_datos, "crear_motor", explotar)
    assert exportar.main([*ARGUMENTOS, "--aplicar"]) == 1
    error = capsys.readouterr().err
    assert "clave-bd" not in error and "secreto-de-prueba" not in error


@pytest.mark.parametrize("argumentos", [
    ["--veronica-email", "me@example.com", "--aplicar"],                          # no --corte
    ["--corte", "2027-01-03T18:00:00", "--veronica-email", "a@b.c", "--aplicar"],  # no offset: whose time?
    ["--corte", "yesterday", "--veronica-email", "a@b.c", "--aplicar"],
    ARGUMENTOS,                                                                    # neither mode
    [*ARGUMENTOS, "--aplicar", "--token", "x"],                                    # never from args
])
def test_the_command_refuses_ambiguous_arguments(argumentos):
    with pytest.raises(SystemExit) as salida:
        exportar.main(argumentos)
    assert salida.value.code == 2
