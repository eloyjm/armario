import pytest
from fastapi.testclient import TestClient

from app import deseos
from conftest import jpeg


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "DATOS", tmp_path / "datos")
    with TestClient(main.app) as c:
        yield c


def test_anadir_con_foto_ver_y_quitar(cliente):
    assert cliente.get("/api/deseos").json() == []
    r = cliente.post("/api/deseos", data={"tipo": "reloj", "titulo": " Seiko SNXS79 ", "detalle": "Automático",
                                          "precio": "199,90 €", "enlace": "https://www.seiko.es", "nota": "Del vídeo"},
                     files={"foto": ("s.jpg", jpeg(), "image/jpeg")})
    assert r.status_code == 201
    d = r.json()
    assert d["titulo"] == "Seiko SNXS79" and d["precio"] == 199.9 and d["foto"] is True and d["tipo"] == "reloj"
    foto = cliente.get(f"/deseos/{d['id']}")
    assert foto.status_code == 200 and foto.headers["content-type"] == "image/jpeg"
    sin_foto = cliente.post("/api/deseos", data={"tipo": "camiseta", "titulo": "Sevilla FC · 2005/06", "detalle": "Local"}).json()
    assert sin_foto["foto"] is False and sin_foto["precio"] is None
    assert cliente.get(f"/deseos/{sin_foto['id']}").status_code == 404
    assert [x["id"] for x in cliente.get("/api/deseos").json()] == [d["id"], sin_foto["id"]]
    assert cliente.delete(f"/api/deseos/{d['id']}").json() == {"ok": True}
    assert cliente.get(f"/deseos/{d['id']}").status_code == 404
    assert not (deseos.carpeta(cliente.app.state.armario) / f"{d['id']}.jpg").exists()
    assert cliente.delete(f"/api/deseos/{d['id']}").status_code == 404
    assert [x["id"] for x in cliente.get("/api/deseos").json()] == [sin_foto["id"]]


def test_errores(cliente):
    falta = lambda **k: cliente.post("/api/deseos", data={"tipo": "reloj", "titulo": "X", **k}).status_code
    assert falta(tipo="sello") == 400
    assert falta(titulo="  ") == 400
    assert falta(enlace="javascript:alert(1)") == 400
    assert cliente.post("/api/deseos", data={"tipo": "reloj", "titulo": "X"},
                        files={"foto": ("x.jpg", b"no es una foto", "image/jpeg")}).status_code == 400
    assert cliente.get("/api/deseos").json() == []
    assert cliente.get("/deseos/..%2Farmario.db").status_code == 404


PRODUCTO = {"tienda": "hm", "nombre": "Jersey relaxed fit", "precio": 31.99, "color": "Burdeos, Crema",
            "foto": "https://image.hm.com/2.jpg", "url": "https://www2.hm.com/es_es/productpage.2.html",
            "detalle": "Jersey o sudadera burdeos", "por_que": "no se guarda"}


def test_corazon_de_un_producto_de_tienda(cliente):
    r = cliente.post("/api/deseos/ropa", json=PRODUCTO)
    assert r.status_code == 201
    d = r.json()
    assert {k: d[k] for k in ("tipo", "titulo", "detalle", "precio", "enlace", "tienda", "color", "imagen", "foto")} == {
        "tipo": "ropa", "titulo": "Jersey relaxed fit", "detalle": "Jersey o sudadera burdeos", "precio": 31.99,
        "enlace": PRODUCTO["url"], "tienda": "hm", "color": "Burdeos, Crema", "imagen": PRODUCTO["foto"], "foto": False}
    # el mismo producto otra vez: el que había, sin repetir
    assert cliente.post("/api/deseos/ropa", json={**PRODUCTO, "precio": 20}).json()["id"] == d["id"]
    assert [x["id"] for x in cliente.get("/api/deseos").json()] == [d["id"]]
    assert cliente.delete(f"/api/deseos/{d['id']}").status_code == 200
    assert cliente.get("/api/deseos").json() == []


def test_corazon_errores(cliente):
    assert cliente.post("/api/deseos/ropa", json={**PRODUCTO, "url": ""}).status_code == 400
    assert cliente.post("/api/deseos/ropa", json={**PRODUCTO, "foto": "javascript:alert(1)"}).status_code == 400
    assert cliente.post("/api/deseos/ropa", json={**PRODUCTO, "nombre": ""}).status_code == 400
    assert cliente.post("/api/deseos/ropa", content=b"[]", headers={"Content-Type": "application/json"}).status_code == 400


def test_foto_de_tienda_por_el_armario(cliente, monkeypatch):
    import httpx
    from app import main
    pedidas = []

    class Cliente(httpx.AsyncClient):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(
                lambda req: pedidas.append(str(req.url)) or httpx.Response(200, content=b"jpg",
                                                                            headers={"content-type": "image/jpeg"})), **kw)
    monkeypatch.setattr(main.httpx, "AsyncClient", Cliente)
    r = cliente.get("/tienda/foto", params={"url": "https://image.hm.com/a.jpg?imwidth=768"})
    assert r.status_code == 200 and r.content == b"jpg" and "max-age=604800" in r.headers["cache-control"]
    assert pedidas[0] == "https://image.hm.com/a.jpg?imwidth=768"
    assert cliente.get("/tienda/foto", params={"url": "https://media.arket.com/b.jpg"}).status_code == 200
    assert cliente.get("/tienda/foto", params={"url": "https://evil.example/a.jpg"}).status_code == 400
    assert cliente.get("/tienda/foto", params={"url": "https://image.hm.com.evil.example/a.jpg"}).status_code == 400
