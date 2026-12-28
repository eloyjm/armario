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
