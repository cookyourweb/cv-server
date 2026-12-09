"""`generar_cv` y `consultar_cv` como logica pura (R12, R18-R21, R29). Sin MCP, sin base, sin red.

Las dependencias (limites, Notion, trabajos, identidad) son dobles en memoria que apuntan
lo que reciben: asi se prueba el ORDEN de las comprobaciones, que es lo que protege la cuota.
"""
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_remoto import errores
from mcp_remoto.ejecutor import Ocupado
from mcp_remoto.herramientas import (ANOTACIONES_CONSULTAR, ANOTACIONES_GENERAR, DESCRIPCION_GENERAR,
                                     Herramientas, Quien)
from mcp_remoto.limites import LimiteExcedido
from mcp_remoto.trabajos import Pedido
from mcp_remoto.trabajos_almacen import Trabajo

USUARIA = uuid4()
OTRA = uuid4()
CREADO = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)


def _trabajo(estado="listo", *, usuaria=USUARIA, codigo=None, resultado=None, tid=None, empresa="NIQ"):
    return Trabajo(tid or uuid4(), usuaria, "cli", "h", estado, empresa, "Backend", "es", None,
                   resultado, codigo, "i", None, CREADO, None)


class Registro:
    """Apunta el orden de las llamadas entre todos los dobles."""

    def __init__(self):
        self.eventos = []


class LimitesFalso:
    def __init__(self, reg, espera=None):
        self.reg, self.espera = reg, espera

    def comprobar(self, herramienta, usuario_id):
        self.reg.eventos.append(("limite", herramienta, usuario_id))
        if self.espera:
            raise LimiteExcedido(self.espera)


class TrabajosFalso:
    def __init__(self, reg, pedido=None, propios=(), error=None):
        self.reg, self.pedido, self.error = reg, pedido, error
        self.propios = {t.id: t for t in propios}
        self.pedidos, self.consultas, self.recientes_pedidos = [], [], []

    def pedir(self, **datos):
        self.reg.eventos.append(("pedir",))
        self.pedidos.append(datos)
        if self.error:
            raise self.error
        return self.pedido or Pedido(_trabajo("en_cola"), True, False)

    def consultar(self, usuario_id, trabajo_id):
        self.consultas.append((usuario_id, trabajo_id))
        t = self.propios.get(trabajo_id)
        return t if t and t.usuario_id == usuario_id else None

    def recientes(self, usuario_id, limite=5):
        self.recientes_pedidos.append((usuario_id, limite))
        return [t for t in self.propios.values() if t.usuario_id == usuario_id][:limite]


class Montaje:
    def __init__(self, *, espera=None, perfil=True, email="vero@example.com", pedido=None, propios=(),
                 error=None, error_notion=None):
        self.reg = Registro()
        self.notion_busquedas = []

        def notion(email_):
            self.reg.eventos.append(("notion",))
            self.notion_busquedas.append(email_)
            if error_notion:
                raise error_notion
            return {"id": "p"} if perfil else None

        self.trabajos = TrabajosFalso(self.reg, pedido, propios, error)
        self.herramientas = Herramientas(
            quien=lambda: Quien(USUARIA, "cli-1"), email_de=lambda _u: email, buscar_en_notion=notion,
            trabajos=self.trabajos, limites=LimitesFalso(self.reg, espera))


def _generar(m, **extra):
    return m.herramientas.generar_cv(**{"empresa": "NIQ", "puesto": "Backend",
                                        "descripcion": "Backend Python", **extra})


# --- generar_cv: salidas ---------------------------------------------------------------------------

def test_generar_termina_y_devuelve_link_idioma_y_avisos():
    listo = _trabajo("listo", resultado={"link": "https://drive/1", "idioma": "es", "avisos": ["Revisa"]})
    r = _generar(Montaje(pedido=Pedido(listo, True, False)))
    assert r["estado"] == "hecho" and r["link"] == "https://drive/1" and r["idioma"] == "es"
    assert r["avisos"] == ["Revisa"] and r["trabajo_id"] == str(listo.id)
    assert r["mensaje"] == "Tu CV está listo: https://drive/1\nAviso: Revisa"


def test_generar_repetido_avisa_de_que_no_se_cobro_otra_vez():
    listo = _trabajo("listo", resultado={"link": "https://drive/1", "idioma": "es", "avisos": []})
    r = _generar(Montaje(pedido=Pedido(listo, False, True)))
    assert r["estado"] == "hecho"
    assert r["mensaje"] == "Ya tenías este CV hecho, no se te ha cobrado de nuevo: https://drive/1"


@pytest.mark.parametrize("estado", ["en_cola", "generando"])
def test_generar_que_no_termina_es_en_curso_con_su_id(estado):
    t = _trabajo(estado)
    r = _generar(Montaje(pedido=Pedido(t, True, False)))
    assert r["estado"] == "en_curso" and r["link"] is None and r["trabajo_id"] == str(t.id)
    assert r["mensaje"] == errores.mensaje_de_estado(estado, trabajo_id=t.id)


def test_generar_rechazado_por_cuota_dice_cuando_se_renueva_y_no_es_un_fallo_mudo():
    t = _trabajo("rechazado", codigo="cuota", resultado={"se_renueva": "2030-02-01"})
    r = _generar(Montaje(pedido=Pedido(t, True, False)))
    assert r["estado"] == "fallido"
    assert r["mensaje"] == "Has llegado al límite de tu cuota de este mes. Se renueva el 01/02/2030. Si quieres seguir ahora sin pagar, crea una clave gratuita de Groq y añádela en tu panel, en Cuenta → Tu clave de IA: esas generaciones usan tu clave y no cuentan en esta cuota."


@pytest.mark.parametrize("estado,codigo,esperado", [
    ("fallido", "drive", errores.mensaje("drive")),
    ("fallido", "ocupado", errores.mensaje("ocupado")),
    ("fallido", None, errores.mensaje_de_estado("fallido")),
    ("interrumpido", None, errores.mensaje("interrumpido")),
])
def test_generar_fallido_o_interrumpido_usa_el_catalogo(estado, codigo, esperado):
    r = _generar(Montaje(pedido=Pedido(_trabajo(estado, codigo=codigo), True, False)))
    assert r["estado"] == "fallido" and r["mensaje"] == esperado


def test_si_el_servidor_esta_ocupado_es_un_error_claro():
    with pytest.raises(ToolError) as exc:
        _generar(Montaje(error=Ocupado("cola llena")))
    assert str(exc.value) == errores.mensaje("ocupado")


def test_un_fallo_inesperado_al_pedir_no_filtra_su_texto():
    with pytest.raises(ToolError) as exc:
        _generar(Montaje(error=RuntimeError("postgres://u:clave@h/db")))
    assert str(exc.value) == errores.mensaje("interno") and "clave" not in str(exc.value)


# --- generar_cv: identidad (R12, D15) -------------------------------------------------------------

def test_el_pedido_lleva_la_usuaria_del_token_y_su_email_principal():
    m = Montaje(email="principal@example.com")
    _generar(m)
    assert m.trabajos.pedidos == [dict(usuario_id=USUARIA, client_id="cli-1", email="principal@example.com",
                                       empresa="NIQ", puesto="Backend", descripcion="Backend Python",
                                       idioma="es")]
    assert m.notion_busquedas == ["principal@example.com"]


def test_un_email_ajeno_en_los_argumentos_se_ignora():
    m = Montaje(email="vero@example.com")
    _generar(m, email="victima@example.com")
    assert m.trabajos.pedidos[0]["email"] == "vero@example.com"
    assert m.notion_busquedas == ["vero@example.com"]


def test_una_usuaria_sin_email_no_tiene_perfil_y_no_se_reserva_nada():
    m = Montaje(email=None)
    with pytest.raises(ToolError) as exc:
        _generar(m)
    assert str(exc.value) == errores.mensaje("sin_perfil_notion") and m.trabajos.pedidos == []


# --- generar_cv: validacion antes de tocar nada (R18) ----------------------------------------------

@pytest.mark.parametrize("campo,valor", [("idioma", "fr"), ("idioma", "ES"), ("empresa", ""),
                                         ("puesto", "   "), ("descripcion", ""),
                                         ("empresa", "x" * 201), ("puesto", "x" * 201),
                                         ("descripcion", "x" * 20001)])
def test_una_entrada_invalida_no_gasta_ni_limite_ni_cuota_ni_notion(campo, valor):
    m = Montaje()
    with pytest.raises(ToolError):
        _generar(m, **{campo: valor})
    assert m.reg.eventos == [] and m.trabajos.pedidos == []


def test_el_idioma_por_defecto_es_espanol_y_en_se_respeta():
    m = Montaje()
    _generar(m)
    _generar(m, idioma="en")
    assert [p["idioma"] for p in m.trabajos.pedidos] == ["es", "en"]


def test_el_mensaje_de_validacion_dice_que_campo_falla_sin_jerga():
    with pytest.raises(ToolError) as exc:
        _generar(Montaje(), idioma="fr")
    assert "idioma" in str(exc.value) and "es" in str(exc.value) and "en" in str(exc.value)


def test_los_campos_se_limpian_de_espacios_antes_de_pedir():
    m = Montaje()
    _generar(m, empresa="  NIQ  ", puesto=" Backend ")
    assert (m.trabajos.pedidos[0]["empresa"], m.trabajos.pedidos[0]["puesto"]) == ("NIQ", "Backend")


# --- generar_cv: orden limite -> Notion -> reservar (R21, Opcion A) --------------------------------

def test_el_orden_es_limite_luego_notion_luego_pedir():
    m = Montaje()
    _generar(m)
    assert [e[0] for e in m.reg.eventos] == ["limite", "notion", "pedir"]
    assert m.reg.eventos[0] == ("limite", "generar_cv", USUARIA)


def test_pasado_el_limite_se_rechaza_con_espera_antes_de_notion_y_de_reservar():
    m = Montaje(espera=45)
    with pytest.raises(ToolError) as exc:
        _generar(m)
    assert str(exc.value) == errores.mensaje("limite", espera=45)
    assert [e[0] for e in m.reg.eventos] == ["limite"] and m.trabajos.pedidos == []


def test_sin_perfil_en_notion_no_se_reserva_cuota():
    m = Montaje(perfil=False)
    with pytest.raises(ToolError) as exc:
        _generar(m)
    assert str(exc.value) == errores.mensaje("sin_perfil_notion")
    assert m.trabajos.pedidos == []


def test_si_notion_falla_es_un_error_interno_sin_reservar_ni_filtrar():
    m = Montaje(error_notion=RuntimeError("token=secret_ntn"))
    with pytest.raises(ToolError) as exc:
        _generar(m)
    assert str(exc.value) == errores.mensaje("interno") and m.trabajos.pedidos == []


# --- consultar_cv (R19, R29) ----------------------------------------------------------------------

def test_consultar_con_id_propio_devuelve_su_estado():
    t = _trabajo("listo", resultado={"link": "https://drive/9", "idioma": "en", "avisos": []})
    r = Montaje(propios=[t]).herramientas.consultar_cv(str(t.id))
    assert (r["estado"], r["link"], r["idioma"], r["trabajo_id"]) == ("hecho", "https://drive/9", "en", str(t.id))
    assert (r["empresa"], r["puesto"]) == ("NIQ", "Backend")


def test_consultar_un_id_ajeno_inexistente_o_mal_escrito_da_el_mismo_mensaje():
    ajeno = _trabajo("listo", usuaria=OTRA, resultado={"link": "L"})
    m = Montaje(propios=[ajeno])
    mensajes = set()
    for id_ in [str(ajeno.id), str(uuid4()), "no-es-un-id", "../../x", ""]:
        with pytest.raises(ToolError) as exc:
            m.herramientas.consultar_cv(id_)
        mensajes.add(str(exc.value))
    assert mensajes == {"No encuentro ese trabajo."}


def test_consultar_busca_siempre_con_la_usuaria_del_token():
    t = _trabajo()
    m = Montaje(propios=[t])
    m.herramientas.consultar_cv(str(t.id))
    assert m.trabajos.consultas == [(USUARIA, t.id)]


def test_consultar_sin_id_lista_solo_los_recientes_de_la_usuaria():
    mia, ajena = _trabajo(empresa="Mia"), _trabajo(usuaria=OTRA, empresa="Ajena")
    m = Montaje(propios=[mia, ajena])
    lista = m.herramientas.consultar_cv()
    assert [r["empresa"] for r in lista] == ["Mia"]
    assert m.trabajos.recientes_pedidos == [(USUARIA, 5)]
    assert lista[0]["trabajo_id"] == str(mia.id) and lista[0]["estado"] == "hecho"


def test_consultar_sin_trabajos_devuelve_lista_vacia():
    assert Montaje().herramientas.consultar_cv() == []


def test_consultar_tambien_pasa_por_el_limite_y_antes_de_la_base():
    m = Montaje(espera=30)
    with pytest.raises(ToolError) as exc:
        m.herramientas.consultar_cv(str(uuid4()))
    assert str(exc.value) == errores.mensaje("limite", espera=30)
    assert m.reg.eventos == [("limite", "consultar_cv", USUARIA)] and m.trabajos.consultas == []


def test_consultar_un_trabajo_en_curso_dice_como_volver_a_preguntar():
    t = _trabajo("generando")
    r = Montaje(propios=[t]).herramientas.consultar_cv(str(t.id))
    assert r["estado"] == "en_curso" and str(t.id) in r["mensaje"]


# --- anotaciones y descripcion (R20) ---------------------------------------------------------------

def test_anotaciones_de_generar():
    a = ANOTACIONES_GENERAR
    assert (a.read_only_hint, a.destructive_hint, a.idempotent_hint, a.open_world_hint) == (
        False, False, True, True)


def test_consultar_es_de_solo_lectura():
    assert ANOTACIONES_CONSULTAR.read_only_hint is True


@pytest.mark.parametrize("pista", ["50 s", "1-2 min", "consultar_cv", "sin argumentos", "no cobra dos veces"])
def test_la_descripcion_de_generar_avisa_de_arranque_duracion_y_como_retomar(pista):
    assert pista in DESCRIPCION_GENERAR


def test_ids_de_trabajo_son_uuid_legibles():
    t = _trabajo()
    assert UUID(Montaje(propios=[t]).herramientas.consultar_cv(str(t.id))["trabajo_id"]) == t.id


# --- estado_de: lo que usa la espera hibrida (J3b) -----------------------------------------------

def test_estado_de_da_el_estado_actual_de_un_trabajo_propio_sin_gastar_limite():
    t = _trabajo("listo", resultado={"link": "https://drive/1", "idioma": "es", "avisos": []})
    m = Montaje(propios=[t])
    r = m.herramientas.estado_de(str(t.id))
    assert r["estado"] == "hecho" and r["link"] == "https://drive/1" and r["trabajo_id"] == str(t.id)
    assert m.reg.eventos == []  # ni limite ni Notion: solo lee


def test_estado_de_un_trabajo_ajeno_o_inexistente_es_none():
    ajeno = _trabajo("listo", usuaria=OTRA)
    m = Montaje(propios=[ajeno])
    assert m.herramientas.estado_de(str(ajeno.id)) is None
    assert m.herramientas.estado_de(str(uuid4())) is None
    assert m.herramientas.estado_de("no-es-un-uuid") is None
