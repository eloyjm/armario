import pytest
from fastapi.testclient import TestClient

from conftest import FICHA_GEMINI, jpeg


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "DATOS", tmp_path / "datos")
    with TestClient(main.app) as c:
        yield c


def _subir(cliente, **extra):
    r = cliente.post("/api/prendas", files={"foto": ("p.jpg", jpeg(), "image/jpeg")}, data=extra)
    assert r.status_code == 201
    return r.json()["id"]


def _lista(cliente, id):
    a = cliente.app.state.armario
    a.cambiar(id, estado="pendiente", ficha=FICHA_GEMINI)
    a.ruta(id, "catalogo").write_bytes(jpeg())


def test_salud_y_pagina(cliente):
    assert cliente.get("/salud").json() == {"ok": True}
    r = cliente.get("/")
    assert r.status_code == 200 and "Armario" in r.text
    o = cliente.get("/api/opciones").json()
    assert "polo" in o["tipos"] and "calzado" in o["categorias"] and "verano" in o["temporadas"]


def test_subir_y_ver(cliente):
    id = _subir(cliente, nota="Para el verano", origen="jarvis")
    p = cliente.get(f"/api/prendas/{id}").json()
    assert (p["estado"], p["nota"], p["origen"]) == ("en_cola", "Para el verano", "jarvis")
    assert cliente.get("/api/prendas?estado=en_cola").json()[0]["id"] == id
    assert cliente.get("/api/prendas?estado=aprobada").json() == []
    assert cliente.get("/api/prendas?estado=rara").status_code == 400
    assert cliente.get(f"/fotos/{id}/original").headers["content-type"] == "image/jpeg"
    assert cliente.get(f"/fotos/{id}/catalogo").status_code == 404
    assert cliente.get("/fotos/../original").status_code == 404
    e = cliente.get("/api/estado").json()
    assert e["en_cola"] == 1 and e["pausa"] == "" and e["carpeta_entrada"].endswith("entrada")


def test_subir_algo_que_no_es_foto(cliente):
    r = cliente.post("/api/prendas", files={"foto": ("x.jpg", b"hola", "image/jpeg")})
    assert r.status_code == 400 and "imagen válida" in r.json()["detail"]


def test_revisar_aprobar_repetir_borrar(cliente):
    id = _subir(cliente)
    assert cliente.post(f"/api/prendas/{id}/aprobar").status_code == 409   # aún en cola
    assert cliente.post(f"/api/prendas/{id}/repetir", json={}).status_code == 409
    _lista(cliente, id)
    r = cliente.post(f"/api/prendas/{id}/repetir", json={"indicacion": "  más larga "})
    assert (r.json()["estado"], r.json()["indicacion"]) == ("en_cola", "más larga")
    _lista(cliente, id)
    assert cliente.post(f"/api/prendas/{id}/aprobar").json()["estado"] == "aprobada"
    assert cliente.delete(f"/api/prendas/{id}").status_code == 204
    assert cliente.get(f"/api/prendas/{id}").status_code == 404
    assert not cliente.app.state.armario.ruta(id, "original").exists()


def test_cambiar_la_ficha(cliente):
    id = _subir(cliente)
    _lista(cliente, id)
    r = cliente.patch(f"/api/prendas/{id}", json={"ficha": {"nombre": " Polo de verano ", "formalidad": 3,
                                                             "textos": ["A", " "], "categoria": "capa"}})
    f = r.json()["ficha"]
    assert (f["nombre"], f["formalidad"], f["textos"], f["categoria"], f["tipo"]) == \
           ("Polo de verano", 3, ["A"], "capa", "polo")
    for malo, texto in [({"precio": 3}, "no se puede cambiar"), ({"formalidad": 7}, "del 1 al 5"),
                        ({"tipo": "toga"}, "no válido"), ({"nombre": "  "}, "obligatorio"),
                        ({"textos": "A"}, "formato")]:
        r = cliente.patch(f"/api/prendas/{id}", json={"ficha": malo})
        assert r.status_code == 400 and texto in r.json()["detail"]
    assert cliente.patch(f"/api/prendas/{id}", json={}).status_code == 400
    assert cliente.patch("/api/prendas/" + "0" * 32, json={"ficha": {}}).status_code == 404


def test_reanudar(cliente):
    a = cliente.app.state.armario
    a.poner_ajuste("pausa", "Sin saldo")
    from datetime import datetime, timezone
    a.poner_ajuste("pausa_desde", datetime.now(timezone.utc).isoformat())
    assert cliente.get("/api/estado").json()["pausa"] == "Sin saldo"
    cliente.post("/api/reanudar")
    assert cliente.get("/api/estado").json()["pausa"] == ""


def test_espalda(cliente):
    id = _subir(cliente)
    r = cliente.delete(f"/api/prendas/{id}/espalda")
    assert r.status_code == 200 and r.json()["espalda"] == ""
    assert cliente.post(f"/api/prendas/{id}/espalda/repetir").status_code == 409     # no hay espalda
    r = cliente.post(f"/api/prendas/{id}/espalda", files={"foto": ("atras.jpg", jpeg(), "image/jpeg")})
    assert r.status_code == 200 and r.json()["espalda"] == "en_cola"
    assert cliente.get(f"/fotos/{id}/espalda-original").status_code == 200
    assert cliente.get(f"/fotos/{id}/espalda").status_code == 404                    # aún no generada
    assert cliente.post(f"/api/prendas/{id}/espalda", files={"foto": ("a.jpg", jpeg(), "image/jpeg")}).status_code == 409
    assert cliente.get("/api/estado").json()["espaldas_en_proceso"] == 1
    assert cliente.post(f"/api/prendas/{id}/espalda", files={"foto": ("x.jpg", b"nada", "image/jpeg")}).status_code in (400, 409)
    r = cliente.delete(f"/api/prendas/{id}/espalda")
    assert r.json()["espalda"] == "" and cliente.get(f"/fotos/{id}/espalda-original").status_code == 404
    assert cliente.post(f"/api/prendas/{id}/espalda", files={"foto": ("x.jpg", b"nada", "image/jpeg")}).status_code == 400
    assert cliente.get(f"/fotos/{id}/otra").status_code == 404


def test_foto_recortada(cliente):
    from PIL import Image
    import io
    id = _subir(cliente)
    assert cliente.get(f"/fotos/{id}/recorte").status_code == 404                # sin foto de catálogo aún
    img = Image.new("RGB", (300, 300), "white")
    img.paste(Image.new("RGB", (60, 120), "navy"), (100, 100))
    b = io.BytesIO(); img.save(b, "JPEG")
    cliente.app.state.armario.ruta(id, "catalogo").write_bytes(b.getvalue())
    r = cliente.get(f"/fotos/{id}/recorte")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert Image.open(io.BytesIO(r.content)).size[1] < 140


def test_logo_iconos_y_manifest(cliente):
    for ruta, tipo in [("logo.svg", "image/svg+xml"), ("icono-180.png", "image/png"), ("icono-512.png", "image/png"),
                       ("manifest.webmanifest", "application/manifest+json")]:
        r = cliente.get(f"/estaticos/{ruta}")
        assert r.status_code == 200 and r.headers["content-type"].startswith(tipo), ruta
    assert 'rel="apple-touch-icon"' in cliente.get("/").text
