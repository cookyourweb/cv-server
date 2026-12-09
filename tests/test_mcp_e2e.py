"""Prueba de punta a punta de `/mcp` (J3.10, R25, R29b): la app ASGI de verdad, sin red ni modelo.

Todo el camino real del servidor: /authorize -> consentimiento -> vuelta de Google (simulado) -> /token ->
`/mcp` con ese token. Solo son de mentira Google y el generador del CV (que SI reserva cuota real, para
poder contar las reservas).
"""
import base64
import hashlib
import json
import secrets
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import anyio
import httpx
import pytest
from mcp.shared.auth import OAuthClientInformationFull
from sqlalchemy import text
from starlette.testclient import TestClient

from test_migracion_0001 import motor  # noqa: F401
from test_mcp_transporte import (BASE, CABECERAS, LINK, OFERTA, RECURSO, datos, llamar, mensajes, mundo,  # noqa: F401
                                 resultado, rpc)

pytestmark = pytest.mark.bd

REDIRECT = "https://app.example/cb"
CLIENTE = "cli-e2e"


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Cliente(OAuthClientInformationFull):
    pass


async def _buscar(client_id):
    return Cliente(client_id=CLIENTE, redirect_uris=[REDIRECT], token_endpoint_auth_method="none",
                   client_name="Cliente de prueba", scope="cv") if client_id == CLIENTE else None


def _b64(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).rstrip(b"=").decode()


def obtener_token(http, antes=None) -> dict:
    """El baile OAuth completo, con Google de mentira. Devuelve lo que contesta /token.

    `antes(codigo)`, si se da, corre justo antes del canje correcto (para probar intentos malos con ese codigo).
    """
    verificador = secrets.token_urlsafe(48)
    reto = _b64(hashlib.sha256(verificador.encode()).digest())
    r = http.get("/authorize", params={
        "response_type": "code", "client_id": CLIENTE, "redirect_uri": REDIRECT, "code_challenge": reto,
        "code_challenge_method": "S256", "state": "estado-del-cliente", "resource": RECURSO, "scope": "cv"})
    assert r.status_code == 302, r.text
    assert "solicitud" in parse_qs(urlsplit(r.headers["location"]).query), r.headers["location"]
    solicitud = parse_qs(urlsplit(r.headers["location"]).query)["solicitud"][0]
    assert http.get("/oauth/consentimiento", params={"solicitud": solicitud}).status_code == 200
    a_google = http.post("/oauth/consentimiento", data={"solicitud": solicitud})
    assert urlsplit(a_google.headers["location"]).netloc == "accounts.google.com"
    estado = parse_qs(urlsplit(a_google.headers["location"]).query)["state"][0]
    vuelta = http.get("/oauth/google/callback", params={"code": "code-de-google", "state": estado})
    destino = parse_qs(urlsplit(vuelta.headers["location"]).query)
    assert destino["state"] == ["estado-del-cliente"] and "code" in destino, vuelta.headers["location"]
    if antes is not None:
        antes(destino["code"][0])
    t = http.post("/token", data={"grant_type": "authorization_code", "code": destino["code"][0],
                                  "redirect_uri": REDIRECT, "client_id": CLIENTE, "code_verifier": verificador,
                                  "resource": RECURSO})
    assert t.status_code == 200, t.text
    return t.json()


def _montar(mundo):
    from fastapi import FastAPI
    from mcp_remoto import montaje
    app = FastAPI()
    assert montaje.montar(
        app, entorno=mundo.entorno, motor=lambda: mundo.motor, buscar_cliente=_buscar,
        autorizar=lambda i: True, resolver_usuario=lambda i: mundo.uid, verificar=lambda t: SimpleNamespace(),
        google_client_id="google-cliente", canjear_google=lambda code, verif, redir: "id-token-falso",
        servicios=lambda: mundo.fabricar(mundo.entorno)) is True
    return app


def test_the_whole_path_a_token_from_the_provider_lists_the_tools_and_generates_a_cv(mundo, caplog):
    caplog.set_level("INFO")
    with TestClient(_montar(mundo), base_url=BASE, follow_redirects=False) as http:
        token = obtener_token(http)["access_token"]
        nombres = {t["name"] for t in resultado(rpc(http, "tools/list", token=token))["tools"]}
        assert nombres == {"generar_cv", "consultar_cv"}

        generado = datos(llamar(http, token, "generar_cv", OFERTA))
        assert generado["estado"] == "hecho" and generado["link"] == LINK
        propio = datos(llamar(http, token, "consultar_cv", {"trabajo_id": generado["trabajo_id"]}))
        assert propio["estado"] == "hecho" and propio["link"] == LINK
        lista = [json.loads(c["text"]) for c in resultado(llamar(http, token, "consultar_cv"))["content"]]
        assert [x["trabajo_id"] for x in lista] == [generado["trabajo_id"]]

        # Repetir la misma peticion: mismo trabajo, mismo link, y NO se cobra otra vez.
        repetido = datos(llamar(http, token, "generar_cv", OFERTA))
        assert repetido["trabajo_id"] == generado["trabajo_id"] and repetido["link"] == LINK

    assert mundo.generador.llamadas == 1 and mundo.generador.reservas == 1
    with mundo.motor.connect() as c:
        assert c.execute(text("SELECT count(*) FROM gastos_generacion WHERE usuario_id=:u"),
                         {"u": mundo.uid}).scalar_one() == 1
    # R29b: ni tokens, ni ids de trabajo, ni la oferta, ni el correo en los logs DEL SERVIDOR (el log de
    # `httpx` es del cliente de la prueba: ve sus propias URL).
    servidor = "\n".join(r.getMessage() for r in caplog.records if not r.name.startswith("httpx"))
    for secreto in (token, generado["trabajo_id"], OFERTA["descripcion"], mundo.email, "code-de-google"):
        assert secreto not in servidor, secreto


def test_a_wrong_pkce_verifier_is_invalid_grant_and_does_not_spend_the_code_end_to_end(mundo):
    """R4 (segunda mitad), de punta a punta: con el codigo REAL que emite el flujo completo."""
    intentos = []

    def intento_malo(codigo):
        malo = http.post("/token", data={"grant_type": "authorization_code", "code": codigo,
                                         "redirect_uri": REDIRECT, "client_id": CLIENTE,
                                         "code_verifier": "w" * 43, "resource": RECURSO})
        intentos.append(malo)
        with mundo.motor.connect() as c:  # el intento malo no emitio ningun token
            assert c.execute(text("SELECT count(*) FROM mcp_tokens WHERE client_id=:c"), {"c": CLIENTE}).scalar_one() == 0

    with TestClient(_montar(mundo), base_url=BASE, follow_redirects=False) as http:
        cuerpo = obtener_token(http, antes=intento_malo)  # el canje correcto despues del malo SI funciona (200)
    (malo,) = intentos
    assert malo.status_code == 400 and malo.json()["error"] == "invalid_grant"
    assert cuerpo["access_token"] and cuerpo["refresh_token"]


def test_even_with_debug_logging_the_streamed_answers_are_not_logged(mundo, caplog):
    """`sse_starlette` registra cada trozo enviado a nivel DEBUG (con link e id del trabajo): se sube a INFO (R29b)."""
    caplog.set_level("DEBUG")
    with TestClient(_montar(mundo), base_url=BASE, follow_redirects=False) as http:
        token = obtener_token(http)["access_token"]
        generado = datos(llamar(http, token, "generar_cv", OFERTA))
    servidor = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("sse_starlette"))
    assert generado["trabajo_id"] not in servidor and LINK not in servidor


def test_one_person_cannot_see_the_job_of_another_through_mcp(mundo):
    from test_mcp_transporte import _token
    from test_migracion_0001 import _usuario
    with TestClient(_montar(mundo), base_url=BASE, follow_redirects=False) as http:
        mio = obtener_token(http)["access_token"]
        trabajo = datos(llamar(http, mio, "generar_cv", OFERTA))["trabajo_id"]
        with mundo.motor.begin() as c:
            otra = _usuario(c)
        try:
            ajeno = _token(mundo.motor, otra)
            res = resultado(llamar(http, ajeno, "consultar_cv", {"trabajo_id": trabajo}))
            inexistente = resultado(llamar(http, ajeno, "consultar_cv",
                                           {"trabajo_id": "00000000-0000-4000-8000-000000000000"}))
        finally:
            with mundo.motor.begin() as c:
                c.execute(text("DELETE FROM usuarios WHERE id=:u"), {"u": otra})
    assert res["isError"] is True and res == inexistente


@pytest.mark.anyio
async def test_the_client_hangs_up_after_a_few_seconds_and_consultar_cv_still_gets_the_finished_cv(mundo):
    """R25: el cliente corta a mitad de la espera; la generacion sigue y acaba con UNA sola reserva."""
    mundo.generador.bloqueado.set()
    mundo.entorno["MCP_ESPERA_SEGUNDOS"] = "1.5"
    app = _montar(mundo)
    token = obtener_token(TestClient(app, base_url=BASE, follow_redirects=False))["access_token"]  # sin `with`: no corre el lifespan
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as http:
            cab = {**CABECERAS, "Authorization": f"Bearer {token}"}
            cuerpo = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                 "params": {"name": "generar_cv", "arguments": OFERTA}})
            with anyio.move_on_after(1.0) as corte:        # el "cliente" cuelga a los 1,0 s (en vez de 5 s)
                await http.post("/mcp", headers=cab, content=cuerpo)
            assert corte.cancelled_caught

            await anyio.sleep(1.0)                         # pasa tambien la espera del servidor: ya nadie escucha
            mundo.generador.soltar.set()                   # la generacion termina DESPUES de colgar
            final = None
            for _ in range(100):
                r = await http.post("/mcp", headers=cab, content=json.dumps(
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                     "params": {"name": "consultar_cv", "arguments": {}}}))
                lista = [json.loads(c["text"]) for c in resultado(r)["content"]]
                if lista and lista[0]["estado"] == "hecho":
                    final = lista[0]
                    break
                await anyio.sleep(0.1)
    assert final is not None and final["link"] == LINK
    assert mundo.generador.llamadas == 1 and mundo.generador.reservas == 1

