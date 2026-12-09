"""4.3: registro dinamico (DCR) detras de su flag, solo clientes publicos (R14). BD local; sin red."""
import anyio
import pytest
from fastapi import FastAPI
from mcp.server.auth.provider import RegistrationError
from sqlalchemy import text
from starlette.testclient import TestClient

from mcp_remoto import almacen, montaje
from mcp_remoto.clientes import BuscadorClientes, leer_dcr_de_bd
from mcp_remoto.config import ConfiguracionMCP
from mcp_remoto.proveedor import ProveedorCV
from test_mcp_consentimiento import GOOGLE_CLIENT
from test_mcp_montaje import BASE, ENTORNO
from test_migracion_0001 import motor  # noqa: F401

pytestmark = pytest.mark.bd

ENTORNO_DCR = {**ENTORNO, "MCP_DCR_ACTIVO": "1"}
VALIDO = {"redirect_uris": ["https://cliente.example/cb"], "token_endpoint_auth_method": "none",
          "client_name": "Cliente dinamico", "grant_types": ["authorization_code", "refresh_token"],
          "response_types": ["code"]}


class _SinDescarga:
    def descargar(self, url):
        raise AssertionError("no debe descargar")


@pytest.fixture(autouse=True)
def _limpio(motor):  # noqa: F811
    with motor.begin() as c:
        c.execute(text("DELETE FROM mcp_clientes WHERE origen = 'dcr'"))
    yield
    with motor.begin() as c:
        c.execute(text("DELETE FROM mcp_clientes WHERE origen = 'dcr'"))


def _app(motor, entorno):  # noqa: F811
    app = FastAPI()
    buscador = BuscadorClientes(descargador=_SinDescarga(), leer_dcr=leer_dcr_de_bd(lambda: motor), entorno={})
    montaje.montar(app, entorno=entorno, motor=lambda: motor, buscar_cliente=buscador.buscar,
                   autorizar=lambda i: True, resolver_usuario=lambda i: None, verificar=lambda t: None,
                   google_client_id=GOOGLE_CLIENT)
    return TestClient(app, base_url=BASE, follow_redirects=False), buscador


def _guardados(motor):  # noqa: F811
    with motor.connect() as c:
        return c.execute(text("SELECT count(*) FROM mcp_clientes WHERE origen = 'dcr'")).scalar()


# ---------------------------------------------------------------- flag apagado

@pytest.mark.parametrize("valor", [None, "", "0", "false", "no", "off"])
def test_con_el_flag_apagado_register_no_existe_y_no_se_anuncia(motor, valor):  # noqa: F811
    entorno = dict(ENTORNO) if valor is None else {**ENTORNO, "MCP_DCR_ACTIVO": valor}
    http, _ = _app(motor, entorno)
    assert http.post("/register", json=VALIDO).status_code == 404
    assert "registration_endpoint" not in http.get("/.well-known/oauth-authorization-server").json()
    assert _guardados(motor) == 0


def test_el_flag_se_lee_en_la_configuracion_al_llamar():
    assert ConfiguracionMCP.desde_entorno({"MCP_DCR_ACTIVO": "1"}).dcr_activo is True
    assert ConfiguracionMCP.desde_entorno({}).dcr_activo is False


# ---------------------------------------------------------------- flag encendido: cliente publico

def test_con_el_flag_encendido_se_anuncia_el_registro(motor):  # noqa: F811
    http, _ = _app(motor, ENTORNO_DCR)
    assert http.get("/.well-known/oauth-authorization-server").json()["registration_endpoint"] == f"{BASE}/register"


def test_registra_un_cliente_publico_sin_secreto_y_se_puede_buscar(motor):  # noqa: F811
    http, buscador = _app(motor, ENTORNO_DCR)
    r = http.post("/register", json=VALIDO)
    assert r.status_code == 201
    cuerpo = r.json()
    assert not cuerpo.get("client_secret") and cuerpo["token_endpoint_auth_method"] == "none"
    assert _guardados(motor) == 1
    cliente = anyio.run(buscador.buscar, cuerpo["client_id"])
    assert cliente is not None and cliente.client_secret is None and cliente.token_endpoint_auth_method == "none"
    assert [str(u) for u in cliente.redirect_uris] == ["https://cliente.example/cb"]


def test_en_bd_no_se_guarda_ningun_secreto(motor):  # noqa: F811
    http, _ = _app(motor, ENTORNO_DCR)
    http.post("/register", json=VALIDO)
    with motor.connect() as c:
        meta = c.execute(text("SELECT metadatos::text FROM mcp_clientes WHERE origen = 'dcr'")).scalar()
    assert "client_secret" not in meta.replace('"client_secret": null', "")


# ---------------------------------------------------------------- flag encendido: nada de secretos (R14)

PETICIONES_CON_SECRETO = {
    "client_secret_post": {**VALIDO, "token_endpoint_auth_method": "client_secret_post"},
    "client_secret_basic": {**VALIDO, "token_endpoint_auth_method": "client_secret_basic"},
    "private_key_jwt": {**VALIDO, "token_endpoint_auth_method": "private_key_jwt"},
    "metodo_ausente_vale_secreto_por_defecto": {k: v for k, v in VALIDO.items() if k != "token_endpoint_auth_method"},
    "none_pero_trae_client_secret": {**VALIDO, "client_secret": "lo-elijo-yo"},
    "none_pero_trae_client_secret_expires_at": {**VALIDO, "client_secret_expires_at": 0},
    "metodo_raro": {**VALIDO, "token_endpoint_auth_method": "NONE"},
}


@pytest.mark.parametrize("nombre", sorted(PETICIONES_CON_SECRETO))
def test_pedir_un_secreto_se_rechaza_y_no_se_guarda_nada(motor, nombre):  # noqa: F811
    http, _ = _app(motor, ENTORNO_DCR)
    r = http.post("/register", json=PETICIONES_CON_SECRETO[nombre])
    assert r.status_code == 400 and r.json()["error"] == "invalid_client_metadata"
    assert "client_secret" not in r.text.replace("token_endpoint_auth_method", "")
    assert _guardados(motor) == 0


@pytest.mark.parametrize("cuerpo", [b"no es json", b"[]", b"null", b"", b'{"token_endpoint_auth_method": "none"'])
def test_cuerpo_que_no_es_un_objeto_json_se_rechaza(motor, cuerpo):  # noqa: F811
    http, _ = _app(motor, ENTORNO_DCR)
    r = http.post("/register", content=cuerpo, headers={"Content-Type": "application/json"})
    assert r.status_code == 400
    assert _guardados(motor) == 0


@pytest.mark.parametrize("uris", [["http://evil.example/cb"], ["javascript:alert(1)"], ["https://a.example/cb#frag"],
                                  ["https://*.example/cb"], []])
def test_redirect_uris_inseguras_se_rechazan(motor, uris):  # noqa: F811
    http, _ = _app(motor, ENTORNO_DCR)
    r = http.post("/register", json={**VALIDO, "redirect_uris": uris})
    assert r.status_code == 400
    assert _guardados(motor) == 0


def test_se_aceptan_redirect_de_loopback_para_clientes_nativos(motor):  # noqa: F811
    http, _ = _app(motor, ENTORNO_DCR)
    assert http.post("/register", json={**VALIDO, "redirect_uris": ["http://127.0.0.1:8123/cb"]}).status_code == 201


def test_cuerpo_gigante_se_rechaza_antes_de_leerlo_entero(motor):  # noqa: F811
    http, _ = _app(motor, ENTORNO_DCR)
    r = http.post("/register", json={**VALIDO, "client_name": "x" * 100_000})
    assert r.status_code == 413
    assert _guardados(motor) == 0


# ---------------------------------------------------------------- defensa en profundidad: el proveedor tambien lo exige

def _proveedor(motor):  # noqa: F811
    return ProveedorCV(motor, ConfiguracionMCP.desde_entorno(ENTORNO_DCR), lambda cid: None)


def _info(**cambios):
    from mcp.shared.auth import OAuthClientInformationFull
    base = {"client_id": "uno", "redirect_uris": ["https://c.example/cb"], "token_endpoint_auth_method": "none"}
    return OAuthClientInformationFull.model_validate(base | cambios)


@pytest.mark.parametrize("cambios, codigo", [
    ({"client_secret": "x"}, "invalid_client_metadata"),
    ({"token_endpoint_auth_method": "client_secret_post"}, "invalid_client_metadata"),
    ({"redirect_uris": ["http://evil.example/cb"]}, "invalid_redirect_uri")])
def test_el_proveedor_rechaza_por_su_cuenta(motor, cambios, codigo):  # noqa: F811
    with pytest.raises(RegistrationError) as e:
        anyio.run(_proveedor(motor).register_client, _info(**cambios))
    assert e.value.error == codigo
    assert _guardados(motor) == 0


def test_el_proveedor_guarda_un_cliente_publico(motor):  # noqa: F811
    anyio.run(_proveedor(motor).register_client, _info(client_id="guardado-1"))
    with motor.connect() as c:
        assert almacen.leer_cliente_dcr(c, "guardado-1")["redirect_uris"] == ["https://c.example/cb"]
        assert almacen.leer_cliente_dcr(c, "no-existe") is None


# ---------------------------------------------------------------- cada capa por separado (si una falla, la otra sigue)

@pytest.mark.parametrize("cuerpo", [b"", b"no es json", b"[]", b"null", b'{"a": 1}', b'{"token_endpoint_auth_method": null}',
                                    b'{"token_endpoint_auth_method": "none", "client_secret": "x"}',
                                    b'{"token_endpoint_auth_method": "none", "client_secret_expires_at": 0}'])
def test_la_guarda_de_register_rechaza_por_si_sola(cuerpo):
    from mcp_remoto.proveedor import _revisar_solo_publico
    error = _revisar_solo_publico(cuerpo)
    assert error is not None and error[0] == "invalid_client_metadata"


def test_la_guarda_de_register_deja_pasar_un_cliente_publico():
    from mcp_remoto.proveedor import _revisar_solo_publico
    assert _revisar_solo_publico(b'{"token_endpoint_auth_method": "none", "redirect_uris": ["https://a.example/cb"]}') is None


def test_el_proveedor_rechaza_una_lista_vacia_de_redirect(motor):  # noqa: F811
    from mcp.shared.auth import OAuthClientInformationFull
    info = OAuthClientInformationFull.model_construct(client_id="x", redirect_uris=[], token_endpoint_auth_method="none",
                                                      client_secret=None)
    with pytest.raises(RegistrationError):
        anyio.run(_proveedor(motor).register_client, info)
    assert _guardados(motor) == 0


def test_el_alcance_por_defecto_es_cv_y_otro_alcance_se_rechaza(motor):  # noqa: F811
    http, buscador = _app(motor, ENTORNO_DCR)
    sin_alcance = http.post("/register", json=VALIDO).json()
    assert sin_alcance["scope"] == "cv"
    assert http.post("/register", json={**VALIDO, "scope": "cv admin"}).status_code == 400
    assert _guardados(motor) == 1
