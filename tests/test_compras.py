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


def producto_hm(id, nombre, categoria="men_cardigansjumpers_jumpers", precios=(19.99,)):
    return {"id": id, "productName": nombre, "mainCatCode": categoria, "isOnline": True, "colorName": "Burdeos",
            "prices": [{"price": x} for x in precios], "url": f"/es_es/productpage.{id}.html",
            "productImage": f"https://image.hm.com/{id}.jpg",
            "swatches": [{"colorName": "Burdeos", "productImage": f"https://image.hm.com/{id}-burdeos.jpg"},
                         {"colorName": "Negro", "productImage": f"https://image.hm.com/{id}-negro.jpg"}]}


def hm_json():
    return {"searchHits": {"productList": [
        producto_hm("1", "Jersey de punto", "ladies_cardigansjumpers_jumpers"),          # de mujer: fuera
        producto_hm("2", "Jersey relaxed fit", precios=(9.99, 19.99)),                   # rebajado
        producto_hm("2", "Jersey relaxed fit"),                                           # repetido
        producto_hm("3", "Jersey sin precio", precios=()),
        producto_hm("4", "Sudadera", "kids_boy_tops")]}}


def tiendas_falsas(vistas, caida=None):
    def manejar(req):
        vistas.append(req)
        host, ruta = req.url.host, req.url.path
        if caida and caida in host:
            return httpx.Response(403)
        if "zara" in host:
            return httpx.Response(200, json=zara_json())
        if host == "api.hm.com":
            return httpx.Response(200, json=hm_json())
        if ruta.endswith("/query"):
            if len(req.url.params["query"].split()) > 2:            # consulta larga: nada (como Pull&Bear)
                return httpx.Response(200, json={"results": []})
            return httpx.Response(200, json={"results": [{"id": "1"}, {"id": "2"}, {"id": "3"}]})
        return httpx.Response(200, json={"products": [producto_inditex(1, "Blucher básico"),
                                                      producto_inditex(2, "Blucher básico"),       # repetido
                                                      producto_inditex(3, "Bota tacón", "WOMEN")]})
    return httpx.MockTransport(manejar)


def test_buscar_en_las_cuatro_tiendas():
    vistas = []
    r = asyncio.run(tiendas.buscar("zapatos derby negro", tiendas_falsas(vistas)))
    assert [p["tienda"] for p in r] == ["zara", "zara", "pullandbear", "bershka", "hm"]
    z, pb = r[0], r[2]
    assert z == {"tienda": "zara", "nombre": "Zapato piel 0", "precio": 59.95, "color": "Negro",
                 "foto": "https://static.zara.net/z0.jpg?w=500",
                 "url": "https://www.zara.com/es/es/zapato-piel-0-p10.html?v1=90"}
    assert pb["precio"] == 35.99 and pb["url"] == "https://www.pullandbear.com/es/blucher-básico-c0p1.html"
    consultas = [v.url.params["query"] for v in vistas if "pullandbear" in v.url.host and v.url.path.endswith("/query")]
    assert consultas == ["zapatos derby negro hombre", "zapatos derby hombre", "zapatos hombre"]   # quita palabras


def test_hm_solo_hombre_con_el_precio_rebajado_y_foto_por_color():
    vistas = []
    r = asyncio.run(tiendas.buscar("jersey burdeos", tiendas_falsas(vistas)))
    hm = [p for p in r if p["tienda"] == "hm"]
    assert hm == [{"tienda": "hm", "nombre": "Jersey relaxed fit", "precio": 9.99, "color": "Burdeos, Negro",
                   "foto": "https://image.hm.com/2-burdeos.jpg?imwidth=768",
                   "fotos": {"Burdeos": "https://image.hm.com/2-burdeos.jpg?imwidth=768",
                             "Negro": "https://image.hm.com/2-negro.jpg?imwidth=768"},
                   "url": "https://www2.hm.com/es_es/productpage.2.html"}]
    [pedido] = [v for v in vistas if v.url.host == "api.hm.com"]
    assert pedido.url.params["query"] == "jersey burdeos hombre" and pedido.url.params["pageSize"] == "60"


def test_una_tienda_caida_no_rompe_las_demas():
    r = asyncio.run(tiendas.buscar("blazer", tiendas_falsas([], caida="bershka")))
    assert {p["tienda"] for p in r} == {"zara", "pullandbear", "hm"}
    r = asyncio.run(tiendas.buscar("blazer", tiendas_falsas([], caida="hm.com")))
    assert {p["tienda"] for p in r} == {"zara", "pullandbear", "bershka"}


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
        {"resumen": "Mucha camiseta.",
         "encaje": [{"ref": "p1", "encaje": "va", "por_que": "Boxy."}, {"ref": "P2", "encaje": "aleja", "por_que": "Logo."},
                    {"ref": "p3", "encaje": "neutra", "por_que": "Sobra"}, {"ref": "p4", "encaje": "rarísima"},
                    {"ref": "p99", "encaje": "va"}],
         "clave": [{"pieza": "Cargo oliva", "tiene": []}, {"pieza": "Camiseta boxy", "tiene": ["p1", "p99"]}, {"pieza": ""}],
         "faltan": [
            {"que": "Zapatos de piel negros", "por_que": "Para arreglarse.", "busqueda": "zapatos piel negro",
             "combina": ["p1", "P2", "p99"], "looks_nuevos": "7"},
            {"que": "Blazer", "por_que": "Capa.", "busqueda": "blazer", "combina": [], "looks_nuevos": "muchos"}, "basura"],
         "retirar": [{"ref": "p2", "accion": "vender", "por_que": "Te aleja."}, {"ref": "p2", "accion": "donar"},
                     {"ref": "p3", "accion": "quemar"}, {"ref": "p77"}]},
        {"elecciones": [{"falta": 1, "productos": [{"ref": "c2", "por_que": "Con el chino (p3)."}, {"ref": "c9"},
                                                     {"ref": "c2"}]}]},
    ]
    r = asyncio.run(compras.analizar(armario, "- Estilo: urbano"))
    assert buscadas == ["zapatos piel negro", "blazer"]
    f = r["faltan"][0]
    assert f["combina"] == ids[:2] and [p["url"] for p in f["productos"]] == ["u2"] and f["looks_nuevos"] == 7
    assert f["productos"][0]["por_que"] == "Con el chino." and r["faltan"][1]["productos"] == []
    assert r["faltan"][1]["looks_nuevos"] is None and r["resumen"] == "Mucha camiseta."
    assert r["encaje"] == {ids[0]: {"encaje": "va", "por_que": "Boxy."}, ids[1]: {"encaje": "aleja", "por_que": "Logo."},
                           ids[2]: {"encaje": "neutra", "por_que": ""}, ids[3]: {"encaje": "neutra", "por_que": ""}}
    assert r["recuento"] == {"va": 1, "neutra": 2, "aleja": 1}
    assert r["clave"] == [{"pieza": "Cargo oliva", "tiene": []}, {"pieza": "Camiseta boxy", "tiene": [ids[0]]}]
    assert r["retirar"] == [{"id": ids[1], "accion": "vender", "por_que": "Te aleja."},
                            {"id": ids[2], "accion": "donar", "por_que": ""}]
    assert r["historial"] == [{"fecha": r["fecha"], "va": 1, "neutra": 2, "aleja": 1}]
    analisis, eleccion = claude.vistas[0][0], claude.vistas[1][0]
    assert "Prenda 0" in analisis and "Quién lo lleva" in analisis and "- Estilo: urbano" in analisis
    assert "c1: Zara · Zapato piel · Negro · 59,95" in eleccion and "(no se ha encontrado nada)" in eleccion
    assert compras.leer(armario) == r                                    # queda guardado


def test_el_historial_se_va_sumando(armario, claude, monkeypatch):
    ids = prendas_aprobadas(armario)

    async def nada(consulta, transport=None):
        return []
    monkeypatch.setattr(tiendas, "buscar", nada)
    claude.respuestas = [{"resumen": "x", "encaje": [{"ref": "p1", "encaje": "aleja"}]},
                         {"resumen": "y", "encaje": [{"ref": "p1", "encaje": "va"}, {"ref": "p2", "encaje": "va"}]}]
    asyncio.run(compras.analizar(armario))
    r = asyncio.run(compras.analizar(armario))
    assert [(h["va"], h["aleja"]) for h in r["historial"]] == [(0, 1), (2, 0)]
    assert r["encaje"][ids[0]]["encaje"] == "va" and r["retirar"] == [] and r["clave"] == []


def test_analizar_sin_productos_no_pregunta_dos_veces(armario, claude, monkeypatch):
    prendas_aprobadas(armario)

    async def nada(consulta, transport=None):
        return []
    monkeypatch.setattr(tiendas, "buscar", nada)
    claude.respuestas = [{"resumen": "x", "faltan": [{"que": "Blazer", "busqueda": "blazer"}]}]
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
    claude.respuestas = [{"resumen": "Bien.", "faltan": []}]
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


def test_sin_referencias():
    assert compras.sin_referencias("Con tu abrigo largo negro (p28) y la camiseta (p5, p7).") == \
        "Con tu abrigo largo negro y la camiseta."
    assert compras.sin_referencias("Mejor que c3 para el p12 y el polo") == "Mejor que para el y el polo"
    assert compras.sin_referencias("Talla XL, 2 piezas") == "Talla XL, 2 piezas"


def test_textos_largos_se_cortan_por_palabra():
    assert compras.sin_referencias("uno dos tres cuatro", 12) == "uno dos…"
    assert compras.sin_referencias("corto", 12) == "corto"


def test_foto_del_color_elegido(armario, claude, monkeypatch):
    prendas_aprobadas(armario)
    camisa = {"tienda": "bershka", "nombre": "Camisa boxy", "precio": 29.99, "color": "Arena, Negro", "foto": "arena.jpg",
              "fotos": {"Arena": "arena.jpg", "Negro": "negro.jpg"}, "url": "u9"}

    async def buscar(consulta, transport=None):
        return [camisa]
    monkeypatch.setattr(tiendas, "buscar", buscar)
    faltan = [{"que": "Camisa negra", "por_que": "x", "busqueda": "camisa", "productos": []},
              {"que": "Otra", "por_que": "x", "busqueda": "camisa", "productos": []}]
    claude.respuestas = [{"elecciones": [{"falta": 1, "productos": [{"ref": "c1", "color": "Negro", "por_que": "Negra."}]},
                                         {"falta": 2, "productos": [{"ref": "c2", "color": "Rosa"}]}]}]
    asyncio.run(compras.poner_productos(faltan, armario.vestibles(), ""))
    assert faltan[0]["productos"][0]["foto"] == "negro.jpg" and "fotos" not in faltan[0]["productos"][0]
    assert faltan[1]["productos"][0]["foto"] == "arena.jpg"          # color que no existe: la primera


def test_hasta_seis_productos_y_el_presupuesto():
    from app import perfil
    assert compras.MAX_PRODUCTOS == 6
    assert "Lo que pagas como mucho" in compras.INSTRUCCION_ELEGIR and "mejor menos productos que pasarse" in compras.INSTRUCCION_ELEGIR
    assert "- Lo que pagas como mucho: jerséis 50 €" in perfil.texto({"presupuesto": "jerséis 50 €"})
