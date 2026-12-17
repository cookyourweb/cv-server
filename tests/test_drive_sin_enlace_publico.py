"""TDD - generated CVs must never get a public link.

Bug: `subir_cv_a_drive` gave every CV the permission `anyone` / `reader`, so anyone
with the link could read personal data (invited users' CVs included).
"""
from unittest.mock import MagicMock, patch

import drive


class _DriveFalso:
    """Fake Drive service that records every `permissions().create` call."""

    def __init__(self):
        self.permisos = []
        self.service = MagicMock()
        self.service.files().create().execute.return_value = {"id": "F1", "webViewLink": "https://drive/f1"}

        def _crear(**kwargs):
            self.permisos.append(kwargs)
            return MagicMock()

        self.service.permissions().create.side_effect = _crear


def _subir(**kwargs):
    falso = _DriveFalso()
    with patch.object(drive, "get_drive_service", return_value=falso.service):
        link = drive.subir_cv_a_drive(b"docx", "cv.docx", **kwargs)
    return falso.permisos, link


def test_sin_email_no_se_crea_ningun_permiso():
    permisos, _ = _subir()
    assert permisos == []


def test_con_email_se_crea_permiso_de_usuario_lector_sin_notificar():
    permisos, _ = _subir(email_lectora="lectora@example.com")
    assert len(permisos) == 1
    assert permisos[0]["fileId"] == "F1"
    assert permisos[0]["body"] == {"type": "user", "role": "reader", "emailAddress": "lectora@example.com"}
    assert permisos[0]["sendNotificationEmail"] is False


def test_nunca_se_crea_un_permiso_anyone():
    for kwargs in ({}, {"email_lectora": "lectora@example.com"}):
        permisos, _ = _subir(**kwargs)
        assert all(p["body"].get("type") != "anyone" for p in permisos)


def test_el_enlace_devuelto_no_cambia():
    _, link = _subir(email_lectora="lectora@example.com")
    assert link == "https://drive/f1"


def test_si_falla_el_permiso_el_cv_no_se_pierde():
    """Drive can refuse a named permission (e.g. an address with no Google account).
    The CV is already uploaded and paid for: return the link, don't fail the generation."""
    falso = _DriveFalso()
    falso.service.permissions().create.side_effect = RuntimeError("no Google account")
    with patch.object(drive, "get_drive_service", return_value=falso.service):
        link = drive.subir_cv_a_drive(b"docx", "cv.docx", email_lectora="lectora@example.com")
    assert link == "https://drive/f1"
