"""TDD - find and revoke the public `anyone` links left on CVs uploaded before PR #17.

New uploads are private since PR #17; files uploaded earlier still carry an `anyone`
permission. These helpers list them (dry run) and revoke only that permission.
"""
from unittest.mock import MagicMock

import drive


class _DriveFalso:
    """Fake Drive v3 service: one page of files, permissions per file, records deletes."""

    def __init__(self, ficheros, permisos):
        self.borrados = []
        self.consultas = []
        self.service = MagicMock()

        def _listar(**kwargs):
            self.consultas.append(kwargs)
            pagina = MagicMock()
            pagina.execute.return_value = {"files": ficheros}
            return pagina

        def _permisos(fileId, **kwargs):
            pagina = MagicMock()
            pagina.execute.return_value = {"permissions": permisos.get(fileId, [])}
            return pagina

        def _borrar(fileId, permissionId):
            self.borrados.append((fileId, permissionId))
            return MagicMock()

        self.service.files().list.side_effect = _listar
        self.service.permissions().list.side_effect = _permisos
        self.service.permissions().delete.side_effect = _borrar


FICHEROS = [{"id": "A"}, {"id": "B"}, {"id": "C"}]
PERMISOS = {
    "A": [{"id": "p-any", "type": "anyone", "role": "reader"}, {"id": "p-own", "type": "user", "role": "owner"}],
    "B": [{"id": "p-own", "type": "user", "role": "owner"}],
    "C": [{"id": "p-any2", "type": "anyone", "role": "reader"}],
}


def test_lista_solo_los_ficheros_con_permiso_anyone():
    falso = _DriveFalso(FICHEROS, PERMISOS)
    publicos = drive.listar_cv_publicos(falso.service, "CARPETA")
    assert publicos == [("A", "p-any"), ("C", "p-any2")]


def test_busca_solo_dentro_de_la_carpeta_y_sin_papelera():
    falso = _DriveFalso(FICHEROS, PERMISOS)
    drive.listar_cv_publicos(falso.service, "CARPETA")
    q = falso.consultas[0]["q"]
    assert "'CARPETA' in parents" in q and "trashed = false" in q


def test_revocar_borra_solo_el_permiso_anyone_y_nada_mas():
    falso = _DriveFalso(FICHEROS, PERMISOS)
    publicos = drive.listar_cv_publicos(falso.service, "CARPETA")
    revocados = drive.revocar_cv_publicos(falso.service, publicos)
    assert falso.borrados == [("A", "p-any"), ("C", "p-any2")]
    assert revocados == 2


def test_un_fallo_al_revocar_no_para_el_resto():
    falso = _DriveFalso(FICHEROS, PERMISOS)
    original = falso.service.permissions().delete.side_effect

    def _falla_en_a(fileId, permissionId):
        if fileId == "A":
            raise RuntimeError("boom")
        return original(fileId=fileId, permissionId=permissionId)

    falso.service.permissions().delete.side_effect = _falla_en_a
    revocados = drive.revocar_cv_publicos(falso.service, [("A", "p-any"), ("C", "p-any2")])
    assert revocados == 1
    assert falso.borrados == [("C", "p-any2")]
