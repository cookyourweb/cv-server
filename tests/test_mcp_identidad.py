"""Identidad de la llamada: la usuaria sale SOLO del token (R12, D15)."""
import uuid

import pytest
from sqlalchemy import text

from mcp_remoto.identidad import email_principal, usuario_id_de
from test_migracion_0001 import _usuario, c, motor  # noqa: F401


def test_el_subject_del_token_es_el_uuid_de_la_usuaria():
    uid = uuid.uuid4()
    assert usuario_id_de(str(uid)) == uid


@pytest.mark.parametrize("malo", ["", "abc", "1", None, "../../x"])
def test_un_subject_que_no_es_uuid_se_rechaza(malo):
    with pytest.raises(ValueError):
        usuario_id_de(malo)


@pytest.mark.bd
def test_el_email_es_el_principal_de_esa_usuaria_aunque_haya_varios_buzones(c):  # noqa: F811
    uid, otra = _usuario(c), _usuario(c)
    for email, usuario, principal in [("alias@x.com", uid, False), ("vero@x.com", uid, True),
                                      ("otra@x.com", otra, True)]:
        c.execute(text("INSERT INTO usuario_emails (email, usuario_id, principal) VALUES (:e,:u,:p)"),
                  {"e": email, "u": usuario, "p": principal})
    assert email_principal(c, uid) == "vero@x.com"
    assert email_principal(c, otra) == "otra@x.com"


@pytest.mark.bd
def test_sin_buzones_no_hay_email(c):  # noqa: F811
    assert email_principal(c, _usuario(c)) is None
