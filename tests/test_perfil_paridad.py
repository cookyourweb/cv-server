"""F1-10 blocker (D35): after the copy, the Postgres users adapter answers what the Notion one does."""
import uuid

import pytest
from sqlalchemy import text

import fuente_notion
import fuente_postgres
import notion
from repositorio import PerfilEntrada, RepositorioDeUsuaria
from test_fuente_datos import bd, sin_notion  # noqa: F401
from test_migracion_0001 import _usuario, c, motor  # noqa: F401
from test_migrar_notion import migrar

pytestmark = pytest.mark.bd


def _rico(valor):
    return {"type": "rich_text", "rich_text": [{"plain_text": valor}] if valor else []}


def _pagina(email, *, activo=True, editada="2026-12-20T10:00:00.000Z", **campos):
    v = {"nombre": "Ana Ruiz", "email_cv": "cv@ejemplo.es", "perfil": "Frontend lead. Accessibility.",
         "rol": "Frontend Lead", "stack": ["React", "TypeScript"], "salario_min": 55000,
         "modalidad": ["Remoto", "Hibrido"], "ciudad": "Madrid", "telefono": "+34 600 000 000",
         "linkedin": "https://linkedin.com/in/ana", "cv_master_url": "https://docs.google.com/d/ABC/edit",
         "cv_master_url_es": "https://docs.google.com/d/DEF/edit", "cv_master_file_id": "ABC",
         "evitar": "consultoras, PHP", **campos}
    return {"id": uuid.uuid4().hex, "last_edited_time": editada, "properties": {
        "Name": {"type": "title", "title": [{"plain_text": v["nombre"]}]},
        "Email": {"type": "email", "email": email},
        "Email CV": {"type": "email", "email": v["email_cv"] or None},
        "Activo": {"type": "checkbox", "checkbox": activo},
        "Perfil": _rico(v["perfil"]), "Rol objetivo": _rico(v["rol"]),
        "Stack": {"type": "multi_select", "multi_select": [{"name": s} for s in v["stack"]]},
        "Salario min": {"type": "number", "number": v["salario_min"]},
        "Modalidad": {"type": "multi_select", "multi_select": [{"name": s} for s in v["modalidad"]]},
        "Ciudad": _rico(v["ciudad"]), "Teléfono": _rico(v["telefono"]),
        "LinkedIn": {"type": "url", "url": v["linkedin"] or None},
        "CV Master URL": {"type": "url", "url": v["cv_master_url"] or None},
        "CV Master URL ES": {"type": "url", "url": v["cv_master_url_es"] or None},
        "cv_master_file_id": _rico(v["cv_master_file_id"]), "Evitar": _rico(v["evitar"])}}


def _cuenta(c, *, nombre="Google Name"):  # noqa: F811
    uid = _usuario(c)
    email = f"{uuid.uuid4().hex[:10]}@ejemplo.es"
    c.execute(text("UPDATE usuarios SET nombre = :n WHERE id = :u"), {"n": nombre, "u": uid})
    c.execute(text("INSERT INTO usuario_emails (email, usuario_id, principal) VALUES (:e, :u, true)"),
              {"e": email, "u": uid})
    return str(uid), email


def _sin_ids(perfil):
    return {k: v for k, v in perfil.items() if k not in ("user_id", "notion_id")}


def _neon(email):
    return fuente_postgres.UsuariasPostgres().perfil_por_email(email)


def _de_notion(pagina):
    return fuente_notion.UsuariasNotion(buscar=lambda _: notion._perfil_de_pagina(pagina)).perfil_por_email("x")


def test_both_adapters_answer_the_same_profile(bd):  # noqa: F811
    uid, email = _cuenta(bd)
    pagina = _pagina(email)
    migrar.copiar_perfiles(bd, [pagina])
    assert _sin_ids(_neon(email)) == _sin_ids(_de_notion(pagina))
    assert _neon(email)["user_id"] == uid


def test_both_adapters_split_the_city_out_of_the_modality(bd):  # noqa: F811
    uid, email = _cuenta(bd)
    pagina = _pagina(email, modalidad=["Remoto", "Híbrido Madrid", "Híbrido BCN"])
    primero = migrar.copiar_perfiles(bd, [_pagina(email, modalidad=["Remoto"])])
    reparado = migrar.copiar_perfiles(bd, [pagina])
    perfil = RepositorioDeUsuaria(bd, uid).obtener_perfil()
    assert (perfil["modalidad"], perfil["ciudades_hibrido"]) == (["remoto", "hibrido"], ["Madrid", "Barcelona"])
    assert _sin_ids(_neon(email)) == _sin_ids(_de_notion(pagina))
    assert uid in primero["cambios"] and reparado["cambios"] == {uid: ["ciudades_hibrido", "modalidad"]}
    assert migrar.copiar_perfiles(bd, [pagina])["cambios"] == {}


def test_both_adapters_answer_the_same_for_scoring(bd, monkeypatch):  # noqa: F811
    uid, email = _cuenta(bd)
    pagina = _pagina(email)
    migrar.copiar_perfiles(bd, [pagina])
    monkeypatch.setattr(notion, "NOTION_DB_USUARIOS", "db")
    monkeypatch.setattr(notion, "paginas_usuarios_activos", lambda: [pagina])
    [de_notion] = fuente_notion.UsuariasNotion().para_puntuar()
    [de_neon] = [u for u in fuente_postgres.UsuariasPostgres().para_puntuar() if u["user_id"] == uid]
    assert _sin_ids(de_neon) == _sin_ids(de_notion)


def test_an_empty_profile_is_the_same_in_both(bd):  # noqa: F811
    _, email = _cuenta(bd, nombre="Ana")
    pagina = _pagina(email, nombre="Ana", email_cv="", perfil="", rol="", stack=[], salario_min=None,
                     modalidad=[], ciudad="", telefono="", linkedin="", cv_master_url="",
                     cv_master_url_es="", cv_master_file_id="", evitar="")
    migrar.copiar_perfiles(bd, [pagina])
    assert _sin_ids(_neon(email)) == _sin_ids(_de_notion(pagina))
    assert bd.execute(text("SELECT count(*) FROM perfil WHERE usuario_id = :u"),
                      {"u": _neon(email)["user_id"]}).scalar_one() == 0


def test_an_inactive_user_is_not_a_user(bd):  # noqa: F811
    uid, email = _cuenta(bd)
    migrar.copiar_perfiles(bd, [_pagina(email, activo=False)])
    usuarias = fuente_postgres.UsuariasPostgres()
    assert usuarias.perfil_por_email(email) is None
    assert uid not in [u["id"] for u in usuarias.activas()]
    assert uid not in [u["user_id"] for u in usuarias.para_puntuar()]


def _volcado(c, uid):  # noqa: F811
    return [c.execute(text(f"SELECT to_jsonb(x)::text FROM {t} x WHERE usuario_id = :u"), {"u": uid}).scalars().all()
            for t in ("ficha_usuaria", "perfil")]


def test_a_second_run_changes_nothing(bd):  # noqa: F811
    uid, email = _cuenta(bd)
    pagina = _pagina(email)
    primero = migrar.copiar_perfiles(bd, [pagina])
    bd.execute(text("UPDATE ficha_usuaria SET actualizado_en = '2000-01-01' WHERE usuario_id = :u"), {"u": uid})
    bd.execute(text("UPDATE perfil SET actualizado_en = '2000-01-01' WHERE usuario_id = :u"), {"u": uid})
    antes = _volcado(bd, uid)
    segundo = migrar.copiar_perfiles(bd, [pagina])
    assert _volcado(bd, uid) == antes and [len(t) for t in antes] == [1, 1]
    assert uid in primero["cambios"] and segundo["cambios"] == {}


def test_a_later_run_takes_what_notion_says_now(bd):  # noqa: F811
    uid, email = _cuenta(bd)
    migrar.copiar_perfiles(bd, [_pagina(email)])
    informe = migrar.copiar_perfiles(bd, [_pagina(email, telefono="", rol="Staff", evitar="Java")])
    perfil = _neon(email)
    assert (perfil["telefono"], perfil["rol"]) == ("", "Staff")
    assert informe["cambios"] == {uid: ["evitar", "rol", "telefono"]}


def test_an_empty_notion_value_never_erases_the_search_profile(bd):  # noqa: F811
    """`perfil` may hold what she typed in the panel's sign-up: nothing in Notion is not "delete"."""
    uid, email = _cuenta(bd)
    RepositorioDeUsuaria(bd, uid).guardar_perfil(PerfilEntrada(
        rol="Backend", anios_experiencia=7, stack=["go"], idiomas=["es"], ubicacion="Lugo",
        modalidad=["presencial"], salario_min=30000, salario_moneda="EUR", evitar="banca"))
    migrar.copiar_perfiles(bd, [_pagina(email, rol="", stack=[], ciudad="", salario_min=None, modalidad=[],
                                        evitar="")])
    perfil = RepositorioDeUsuaria(bd, uid).obtener_perfil()
    assert (perfil["rol"], perfil["stack"], perfil["ubicacion"], perfil["modalidad"], perfil["salario_min"],
            perfil["evitar"], perfil["anios_experiencia"]) == (
        "Backend", ["go"], "Lugo", ["presencial"], 30000, "banca", 7)


def test_values_the_schema_cannot_take_are_left_out(bd):  # noqa: F811
    _, email = _cuenta(bd)
    migrar.copiar_perfiles(bd, [_pagina(email, modalidad=["Híbrido", "Freelance"], salario_min=-1,
                                        telefono="6" * 300)])
    perfil = _neon(email)
    assert (perfil["modalidad"], perfil["salario_min"], perfil["telefono"]) == (["Hibrido"], 0, "6" * 100)


def test_two_pages_of_one_account_make_one_profile(bd):  # noqa: F811
    _, email = _cuenta(bd)
    vieja = _pagina(email, editada="2026-01-01T00:00:00.000Z", telefono="111", linkedin="https://vieja.test")
    nueva = _pagina(email, editada="2026-02-01T00:00:00.000Z", telefono="222", linkedin="")
    baja = _pagina(email, activo=False, editada="2026-03-01T00:00:00.000Z", telefono="333")
    migrar.copiar_perfiles(bd, [nueva, baja, vieja])
    perfil = _neon(email)
    assert (perfil["telefono"], perfil["linkedin"], perfil["activo"]) == ("222", "https://vieja.test", True)


def test_pages_without_an_account_are_reported_and_write_nothing(bd):  # noqa: F811
    antes = bd.execute(text("SELECT count(*) FROM ficha_usuaria")).scalar_one()
    informe = migrar.copiar_perfiles(bd, [_pagina(f"{uuid.uuid4().hex}@ejemplo.es", nombre="Nadia")])
    assert informe["sin_cuenta"] == ["Nadia"] and informe["cambios"] == {}
    assert bd.execute(text("SELECT count(*) FROM ficha_usuaria")).scalar_one() == antes


def test_the_full_copy_brings_the_profiles_too(bd):  # noqa: F811
    _, email = _cuenta(bd)
    informe = migrar.migrar(bd, [], [_pagina(email)], veronica_email=email)
    assert len(informe["perfiles"]["cambios"]) == 1 and _neon(email)["telefono"] == "+34 600 000 000"


def test_deleting_the_account_removes_the_profile_data(bd):  # noqa: F811
    uid, email = _cuenta(bd)
    migrar.copiar_perfiles(bd, [_pagina(email)])
    sentencias = []

    class Grabadora:
        def execute(self, sentencia, *a):
            sentencias.append(str(sentencia))
            return bd.execute(sentencia, *a)

    assert RepositorioDeUsuaria(Grabadora(), uid).borrar_cuenta() is True
    assert "DELETE FROM ficha_usuaria WHERE usuario_id = :u" in sentencias
