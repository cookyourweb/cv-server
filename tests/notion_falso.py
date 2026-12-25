"""An in-memory Notion for the machine API tests: it answers GET/PATCH/query like the real API."""
import copy
import uuid

import requests

import notion

BASE = "b" * 32


def texto(valor):
    return [{"plain_text": valor, "text": {"content": valor}}] if valor else []


def pagina(estado="En proceso", email="rrhh@acme.test", carta="Hola", cv="https://cv.test/1",
           duenas=("d" * 32,), base=BASE, **extra):
    """A page of the offers database, ready to be sent unless told otherwise."""
    return {"parent": {"database_id": base}, "properties": {
        "Empresa": {"type": "title", "title": texto("Acme")},
        "Puesto": {"type": "rich_text", "rich_text": texto("Dev")},
        "Estado": {"type": "select", "select": {"name": estado} if estado else None},
        "Email empresa": {"type": "email", "email": email},
        "Carta Enviada": {"type": "rich_text", "rich_text": texto(carta)},
        "Link CV Drive": {"type": "url", "url": cv},
        "Usuario": {"type": "relation", "relation": [{"id": d} for d in duenas]},
        **extra}}


def _respuesta(codigo, cuerpo):
    r = requests.Response()
    r.status_code = codigo
    foto = copy.deepcopy(cuerpo)  # what Notion answered at that moment, not later
    r.json = lambda: foto
    return r


class NotionFalso:
    def __init__(self, monkeypatch):
        self.paginas, self.parches, self.consultas = {}, [], []
        # user pages, outside the offers database: page id -> primary mailbox
        self.usuarias = {"d" * 32: "duena@acme.test", "e" * 32: "otra@acme.test"}
        monkeypatch.setattr(notion, "NOTION_TOKEN", "t")
        monkeypatch.setattr(notion, "NOTION_DB_OFERTAS", BASE)
        for metodo in ("get", "patch", "post"):
            monkeypatch.setattr(notion.requests, metodo, getattr(self, "_" + metodo))

    def nueva(self, **kw) -> str:
        pagina_id = uuid.uuid4().hex
        self.paginas[pagina_id] = pagina(**kw)
        return pagina_id

    def props(self, pagina_id):
        return self.paginas[pagina_id]["properties"]

    def estado(self, pagina_id):
        return (self.props(pagina_id)["Estado"]["select"] or {}).get("name")

    def _get(self, url, **kw):
        pedida = url.rsplit("/", 1)[-1]
        if pedida in self.usuarias:
            return _respuesta(200, {"properties": {"Email": {"type": "email", "email": self.usuarias[pedida]}}})
        encontrada = self.paginas.get(pedida)
        return _respuesta(200, encontrada) if encontrada else _respuesta(404, {})

    def _patch(self, url, json, **kw):
        pagina_id = url.rsplit("/", 1)[-1]
        self.parches.append((pagina_id, json["properties"]))
        for nombre, valor in json["properties"].items():
            valor = copy.deepcopy(valor)
            for trozo in valor.get("rich_text", []):
                trozo["plain_text"] = trozo["text"]["content"]
            self.props(pagina_id)[nombre] = {"type": next(iter(valor)), **valor}
        return _respuesta(200, self.paginas[pagina_id])

    def _post(self, url, json, **kw):
        self.consultas.append((url, json))
        estado = json.get("filter", {}).get("select", {}).get("equals")
        hallazgos = [{"id": str(uuid.UUID(i)), **p} for i, p in self.paginas.items()
                     if estado is None or (p["properties"]["Estado"]["select"] or {}).get("name") == estado]
        return _respuesta(200, {"results": hallazgos[:json.get("page_size", 100)], "has_more": False})
