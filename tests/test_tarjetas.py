import json
import time

import pytest
from fastapi.testclient import TestClient

from app import compras, ia, tarjetas
from conftest import FICHA, jpeg


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "DATOS", tmp_path / "datos")
    with TestClient(main.app) as c:
        yield c


def _aprobar(cliente, nombre, categoria):
    id = cliente.post("/api/prendas", files={"foto": ("p.jpg", jpeg(), "image/jpeg")}).json()["id"]
    cliente.app.state.armario.cambiar(id, estado="aprobada", ficha={**FICHA, "nombre": nombre, "categoria": categoria})
    return id


def _esperar(cliente):
    for _ in range(100):
        r = cliente.get("/api/tarjetas").json()
        if not r["montando"]:
            return r
        time.sleep(0.05)
    raise AssertionError("no acaba")


PRODUCTO = {"tienda": "zara", "nombre": "Jersey crudo", "precio": 29.95, "color": "Crudo",
            "foto": "https://static.zara.net/j.jpg", "url": "https://www.zara.com/es/j.html", "por_que": "Va."}
OTRO = {**PRODUCTO, "nombre": "Cargo oliva", "url": "https://www.zara.com/es/c.html"}


def test_mazo_contestar_y_aprender(cliente, monkeypatch):
    preguntas = []

    async def falso(foto, texto):
        preguntas.append(texto)
        return {"conjuntos": [
            {"titulo": "Noche", "ocasion": "salir", "prendas": ["p1", "p2", "p3"], "porque": "La camiseta (p1) va."},
            {"titulo": "Mal", "prendas": ["p2", "p3"]},                      # sin prenda de arriba: fuera
            {"titulo": "Dos abajo", "prendas": ["p1", "p2", "p4"]},          # dos de abajo: fuera
            {"titulo": "Oficina", "ocasion": "oficina", "prendas": ["p1", "p4"]},
            {"titulo": "Repe", "prendas": ["p3", "p2", "p1"]}]}              # el mismo que el primero: fuera
    monkeypatch.setattr(ia, "_preguntar", falso)
    assert cliente.post("/api/tarjetas").status_code == 409   # sin prendas
    camiseta, vaquero = _aprobar(cliente, "Camiseta boxy negra", "arriba"), _aprobar(cliente, "Vaquero ancho", "abajo")
    chaqueta, chino = _aprobar(cliente, "Chaqueta de chándal", "capa"), _aprobar(cliente, "Chino beige", "abajo")
    assert cliente.post("/api/tarjetas").status_code == 202
    r = _esperar(cliente)
    assert r["error"] == "" and [t["titulo"] for t in r["mazo"]] == ["Noche", "Oficina"]
    noche, oficina = r["mazo"]
    assert noche["prendas"] == [camiseta, vaquero, chaqueta] and noche["porque"] == "La camiseta va."
    assert "Monta 12 conjuntos" in preguntas[0] and "Camiseta boxy negra" in preguntas[0]

    # Sí: se guarda como look y sale del mazo
    look = cliente.post(f"/api/tarjetas/{noche['id']}", json={"si": True}).json()["look"]
    assert look["peticion"] == "¿Te lo pondrías? · salir" and look["resultado"]["looks"][0]["prendas"] == noche["prendas"]
    assert cliente.get("/api/looks").json()["looks"][0]["id"] == look["id"]
    # No, y después el motivo
    assert cliente.post(f"/api/tarjetas/{oficina['id']}", json={"si": False}).json()["look"] is None
    assert cliente.post(f"/api/tarjetas/{oficina['id']}", json={"si": False, "motivo": "Los colores"}).json()["look"] is None
    assert cliente.post("/api/tarjetas/nada", json={"si": True}).status_code == 404
    r = cliente.get("/api/tarjetas").json()
    assert r["mazo"] == [] and r["contestadas"] == {"si": 1, "no": 1}

    texto = tarjetas.texto(cliente.app.state.armario, cliente.app.state.armario.vestibles())
    assert "se pondría (le gustan" in texto and "Camiseta boxy negra + Vaquero ancho + Chaqueta de chándal — para salir" in texto
    assert "NO se pondría" in texto and "Camiseta boxy negra + Chino beige — para oficina (no le gusta: los colores)" in texto
    # El mazo siguiente y los looks lo tienen en cuenta
    cliente.post("/api/tarjetas"); _esperar(cliente)
    assert "Camiseta boxy negra + Chino beige" in preguntas[-1]


def test_mazo_con_claude_mal(cliente, monkeypatch):
    async def falso(foto, texto):
        return {"conjuntos": [{"titulo": "Nada", "prendas": ["p9"]}]}
    monkeypatch.setattr(ia, "_preguntar", falso)
    for n, c in (("Camiseta", "arriba"), ("Vaquero", "abajo"), ("Botas", "calzado")):
        _aprobar(cliente, n, c)
    cliente.post("/api/tarjetas")
    assert "ningún conjunto" in _esperar(cliente)["error"]


def test_mazo_de_tienda(cliente, monkeypatch):
    a = cliente.app.state.armario
    plan = {"faltan": [{"que": "Jersey crudo", "productos": [PRODUCTO, {**PRODUCTO, "url": "https://www.zara.com/es/j2.html"}]},
                       {"que": "Cargo oliva", "productos": [OTRO]}]}
    a.poner_ajuste("compras", json.dumps(plan))
    # Alterna faltas
    assert [p["url"][-7:] for p in cliente.get("/api/tarjetas").json()["productos"]] == ["/j.html", "/c.html", "j2.html"]
    # Sí: a la lista de deseos; no: descartado
    d = cliente.post("/api/tarjetas/producto", json={"url": PRODUCTO["url"], "si": True}).json()["deseo"]
    assert d["titulo"] == "Jersey crudo" and d["detalle"] == "Jersey crudo"
    assert cliente.post("/api/tarjetas/producto", json={"url": OTRO["url"], "si": False}).json()["deseo"] is None
    assert cliente.post("/api/tarjetas/producto", json={"url": "https://x.es", "si": True}).status_code == 404
    assert [p["url"][-7:] for p in cliente.get("/api/tarjetas").json()["productos"]] == ["j2.html"]
    assert tarjetas.descartados(a) == {OTRO["url"]}
    assert "Ropa de tienda que ha descartado" in tarjetas.texto(a, []) and "Cargo oliva (Crudo, zara)" in tarjetas.texto(a, [])


def test_el_plan_no_vuelve_a_proponer_lo_descartado(monkeypatch):
    import asyncio
    vistas = []

    async def buscar(consulta, transport=None):
        return [PRODUCTO, OTRO]

    async def falso(foto, texto):
        vistas.append(texto)
        return {"elecciones": [{"falta": 1, "productos": [{"ref": "c1"}, {"ref": "c2"}]}]}
    monkeypatch.setattr(compras.tiendas, "buscar", buscar)
    monkeypatch.setattr(ia, "_preguntar", falso)
    faltan = [{"que": "Jersey", "por_que": "", "busqueda": "jersey", "productos": []}]
    asyncio.run(compras.poner_productos(faltan, [], "", excluir={OTRO["url"]}))
    assert "Cargo oliva" not in vistas[0] and [p["nombre"] for p in faltan[0]["productos"]] == ["Jersey crudo"]
