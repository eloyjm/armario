import asyncio
import time

import httpx
import pytest

from app import compras, ia, tiendas
from conftest import FICHA, jpeg


def zara_json(n=2):
    return {"results": [{"content": {
        "type": "Product", "name": f"ZAPATO PIEL {i}", "price": 5995,
        "availableColors": [{"colorName": "Negro"}],
        "seo": {"keyword": f"zapato-piel-{i}", "seoProductId": f"1{i}", "discernProductId": f"9{i}"},
        "xmedia": [{"url": f"https://static.zara.net/z{i}.jpg?w={{width}}"}]}} for i in range(n)]}


def producto_inditex(id, nombre, seccion="MEN"):
    return {"id": id, "name": nombre, "sectionNameEN": seccion, "bundleProductSummaries": [{
        "sectionNameEN": seccion, "productUrl": f"{nombre.lower().replace(' ', '-')}-l123",
        "detail": {"colors": [{"name": "Negro", "sizes": [{"price": "3999"}, {"price": "3599"}]}],
                   "xmedia": [{"xmediaItems": [{"medias": [{"extraInfo": {"deliveryUrl": f"https://static/{id}.jpg"}}]}]}]}}]}


def tiendas_falsas(vistas, caida=None):
    def manejar(req):
        vistas.append(req)
        host, ruta = req.url.host, req.url.path
        if caida and caida in host:
            return httpx.Response(403)
        if "zara" in host:
            return httpx.Response(200, json=zara_json())
        if ruta.endswith("/query"):
            if len(req.url.params["query"].split()) > 2:            # consulta larga: nada (como Pull&Bear)
                return httpx.Response(200, json={"results": []})
            return httpx.Response(200, json={"results": [{"id": "1"}, {"id": "2"}, {"id": "3"}]})
        return httpx.Response(200, json={"products": [producto_inditex(1, "Blucher básico"),
                                                      producto_inditex(2, "Blucher básico"),       # repetido
                                                      producto_inditex(3, "Bota tacón", "WOMEN")]})
    return httpx.MockTransport(manejar)


def test_buscar_en_las_tres_tiendas():
    vistas = []
    r = asyncio.run(tiendas.buscar("zapatos derby negro", tiendas_falsas(vistas)))
    assert [p["tienda"] for p in r] == ["zara", "zara", "pullandbear", "bershka"]
    z, pb = r[0], r[2]
    assert z == {"tienda": "zara", "nombre": "Zapato piel 0", "precio": 59.95, "color": "Negro",
                 "foto": "https://static.zara.net/z0.jpg?w=500",
                 "url": "https://www.zara.com/es/es/zapato-piel-0-p10.html?v1=90"}
    assert pb["precio"] == 35.99 and pb["url"] == "https://www.pullandbear.com/es/blucher-básico-c0p1.html"
    consultas = [v.url.params["query"] for v in vistas if "pullandbear" in v.url.host and v.url.path.endswith("/query")]
    assert consultas == ["zapatos derby negro hombre", "zapatos derby hombre", "zapatos hombre"]   # quita palabras


def test_una_tienda_caida_no_rompe_las_demas():
    r = asyncio.run(tiendas.buscar("blazer", tiendas_falsas([], caida="bershka")))
    assert {p["tienda"] for p in r} == {"zara", "pullandbear"}


def prendas_aprobadas(armario, n=4):
    ids = []
    for i in range(n):
        id = armario.crear(jpeg())
        armario.cambiar(id, estado="aprobada", ficha={**FICHA, "nombre": f"Prenda {i}", "categoria": "arriba"})
        ids.append(id)
    return ids


PRODUCTOS = [{"tienda": "zara", "nombre": "Zapato piel", "precio": 59.95, "color": "Negro", "foto": "f1", "url": "u1"},
             {"tienda": "bershka", "nombre": "Blucher", "precio": 35.99, "color": "Negro", "foto": "f2", "url": "u2"}]


def test_analizar(armario, claude, monkeypatch):
    ids = prendas_aprobadas(armario)
    buscadas = []

    async def buscar(consulta, transport=None):
        buscadas.append(consulta)
        return PRODUCTOS if "zapatos" in consulta else []
    monkeypatch.setattr(tiendas, "buscar", buscar)
    claude.respuestas = [
        {"resumen": "Mucha camiseta.", "faltan": [
            {"que": "Zapatos de piel negros", "por_que": "Para arreglarse.", "busqueda": "zapatos piel negro",
             "combina": ["p1", "P2", "p99"]},
            {"que": "Blazer", "por_que": "Capa.", "busqueda": "blazer", "combina": []}, "basura"],
         "sobran": [{"que": "Camisetas negras", "por_que": "Muchas."}]},
        {"elecciones": [{"falta": 1, "productos": [{"ref": "c2", "por_que": "Con el chino."}, {"ref": "c9"},
                                                     {"ref": "c2"}]}]},
    ]
    r = asyncio.run(compras.analizar(armario, "- Estilo: urbano"))
    assert buscadas == ["zapatos piel negro", "blazer"]
    f = r["faltan"][0]
    assert f["combina"] == ids[:2] and [p["url"] for p in f["productos"]] == ["u2"]
    assert f["productos"][0]["por_que"] == "Con el chino." and r["faltan"][1]["productos"] == []
    assert r["sobran"] == [{"que": "Camisetas negras", "por_que": "Muchas."}] and r["resumen"] == "Mucha camiseta."
    analisis, eleccion = claude.vistas[0][0], claude.vistas[1][0]
    assert "Prenda 0" in analisis and "Quién lo lleva" in analisis and "- Estilo: urbano" in analisis
    assert "c1: Zara · Zapato piel · Negro · 59,95" in eleccion and "(no se ha encontrado nada)" in eleccion
    assert compras.leer(armario) == r                                    # queda guardado


def test_analizar_sin_productos_no_pregunta_dos_veces(armario, claude, monkeypatch):
    prendas_aprobadas(armario)

    async def nada(consulta, transport=None):
        return []
    monkeypatch.setattr(tiendas, "buscar", nada)
    claude.respuestas = [{"resumen": "x", "faltan": [{"que": "Blazer", "busqueda": "blazer"}], "sobran": []}]
    r = asyncio.run(compras.analizar(armario))
    assert len(claude.vistas) == 1 and r["faltan"][0]["productos"] == []


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    monkeypatch.setattr(main, "DATOS", tmp_path / "datos")
    with TestClient(main.app) as c:
        yield c


def test_api_compras(cliente, claude, monkeypatch):
    assert cliente.get("/api/compras").json() == {"compras": None, "analizando": False, "error": ""}
    assert cliente.post("/api/compras").status_code == 409                     # armario vacío
    prendas_aprobadas(cliente.app.state.armario)

    async def nada(consulta, transport=None):
        return []
    monkeypatch.setattr(tiendas, "buscar", nada)
    claude.respuestas = [ia.Saturado("Claude no está disponible ahora mismo.")]
    assert cliente.post("/api/compras").status_code == 202
    assert "Prueba en un minuto" in _esperar(cliente)["error"]
    claude.respuestas = [{"resumen": "Bien.", "faltan": [], "sobran": []}]
    r = cliente.post("/api/compras")
    assert r.status_code == 202 and r.json()["analizando"] and r.json()["error"] == ""
    assert _esperar(cliente)["compras"]["resumen"] == "Bien."


def _esperar(cliente):
    for _ in range(100):
        r = cliente.get("/api/compras").json()
        if not r["analizando"]:
            return r
        time.sleep(0.05)
    raise AssertionError(r)
