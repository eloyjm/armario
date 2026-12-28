from datetime import date

import pytest

from app import ia, looks, perfil
from conftest import FICHA, jpeg
from test_looks import esperar_looks


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    monkeypatch.setattr(main, "DATOS", tmp_path / "datos")
    with TestClient(main.app) as c:
        yield c


def test_perfil_vacio_guardar_y_limpiar(cliente):
    r = cliente.get("/api/perfil").json()
    assert set(r["perfil"].values()) == {""} and [c["clave"] for c in r["campos"]] == perfil.CLAVES
    r = cliente.put("/api/perfil", json={"altura": " 1,80 m ", "estilo": "urbano" * 100, "inventado": "x"}).json()
    assert r["perfil"]["altura"] == "1,80 m" and len(r["perfil"]["estilo"]) == perfil.MAX and "inventado" not in r["perfil"]
    assert cliente.get("/api/perfil").json()["perfil"]["altura"] == "1,80 m"


def test_foto_de_la_cara_rellena_sus_campos_y_no_se_guarda(cliente, claude, tmp_path):
    cliente.put("/api/perfil", json={"altura": "1,80 m", "piel": "vieja"})
    claude.respuestas = [{"piel": "clara, subtono frío", "rasgos": "pelo castaño, contraste medio",
                          "colores_favorecen": "azul marino, gris", "colores_menos": "naranja", "aviso": "Poca luz.",
                          "cuerpo": "no debería entrar"}]
    r = cliente.post("/api/perfil/foto", data={"tipo": "cara"}, files={"foto": ("c.jpg", jpeg(), "image/jpeg")})
    assert r.status_code == 200
    p = r.json()["perfil"]
    assert p["piel"] == "clara, subtono frío" and p["altura"] == "1,80 m" and p["cuerpo"] == ""
    assert r.json()["aviso"] == "Poca luz."
    instruccion, foto = claude.vistas[0]
    assert "cara" in instruccion and foto[:2] == b"\xff\xd8"
    assert not any(f.suffix == ".jpg" for f in (tmp_path / "datos").rglob("*"))   # la foto no se guarda


def test_foto_de_perfil_errores(cliente, claude):
    foto = {"foto": ("c.jpg", jpeg(), "image/jpeg")}
    assert cliente.post("/api/perfil/foto", data={"tipo": "pies"}, files=foto).status_code == 400
    assert cliente.post("/api/perfil/foto", data={"tipo": "cara"},
                        files={"foto": ("c.jpg", b"no", "image/jpeg")}).status_code == 400
    claude.respuestas = [{"aviso": "no se ve nada"}]
    assert cliente.post("/api/perfil/foto", data={"tipo": "cuerpo"}, files=foto).status_code == 502
    claude.respuestas = [ia.Saturado("Claude no está disponible ahora mismo.")]
    assert cliente.post("/api/perfil/foto", data={"tipo": "cuerpo"}, files=foto).status_code == 503


def test_el_perfil_va_en_los_looks(cliente, claude):
    for nombre, categoria in (("Polo", "arriba"), ("Chino", "abajo")):
        id = cliente.post("/api/prendas", files={"foto": ("p.jpg", jpeg(), "image/jpeg")}).json()["id"]
        cliente.app.state.armario.cambiar(id, estado="aprobada", ficha={**FICHA, "nombre": nombre, "categoria": categoria})
    claude.respuestas = [{"looks": [{"titulo": "A", "prendas": ["p1", "p2"]}]}]
    cliente.post("/api/looks", json={"peticion": "cena"})
    esperar_looks(cliente)
    assert "Quién lo lleva" not in claude.vistas[-1][0]                    # sin perfil, nada
    cliente.put("/api/perfil", json={"estilo": "urbano oversize", "nunca": "pitillos"})
    claude.respuestas = [{"looks": [{"titulo": "A", "prendas": ["p1", "p2"]}]}]
    cliente.post("/api/looks", json={"peticion": "cena"})
    esperar_looks(cliente)
    texto = claude.vistas[-1][0]
    assert "Quién lo lleva" in texto and "- Tu estilo: urbano oversize" in texto and "- Lo que nunca te pondrías: pitillos" in texto


def test_texto_del_perfil():
    assert perfil.texto(perfil.limpiar({})) == ""
    assert perfil.texto(perfil.limpiar({"altura": "1,80", "cortes": "rectos"})) == "- Altura: 1,80\n- Cortes que te sientan bien: rectos"
    assert "Quién lo lleva" in looks.instruccion([], [], "x", None, date(2026, 1, 1), "- Altura: 1,80")


def test_reglas_de_estilo_una_por_linea_y_en_los_looks(cliente, claude):
    r = cliente.put("/api/perfil", json={"reglas": "  Vaquero claro y crema: chaqueta marrón \n\n Pantalón ancho: arriba limpio\n"})
    assert r.json()["perfil"]["reglas"] == "Vaquero claro y crema: chaqueta marrón\nPantalón ancho: arriba limpio"
    assert len(perfil.limpiar({"reglas": "x" * 3000})["reglas"]) == 2000
    assert perfil.texto(perfil.leer(cliente.app.state.armario)) == (
        "- Reglas de estilo que sigue:\n  · Vaquero claro y crema: chaqueta marrón\n  · Pantalón ancho: arriba limpio")
    for nombre, categoria in (("Polo", "arriba"), ("Chino", "abajo")):
        id = cliente.post("/api/prendas", files={"foto": ("p.jpg", jpeg(), "image/jpeg")}).json()["id"]
        cliente.app.state.armario.cambiar(id, estado="aprobada", ficha={**FICHA, "nombre": nombre, "categoria": categoria})
    claude.respuestas = [{"looks": [{"titulo": "A", "prendas": ["p1", "p2"]}]}]
    cliente.post("/api/looks", json={"peticion": "cena"})
    esperar_looks(cliente)
    assert "sus reglas de estilo" in claude.vistas[-1][0] and "  · Pantalón ancho: arriba limpio" in claude.vistas[-1][0]
