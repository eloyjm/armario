import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from app import busquedas, ia, tiendas
from test_compras import prendas_aprobadas

PACKS = [
    {"tienda": "hm", "nombre": "Pack de 5 calzoncillos trunk", "precio": 19.99, "color": "Negro, Gris",
     "foto": "f1", "fotos": {"Negro": "f1-negro", "Gris": "f1-gris"}, "url": "u1"},
    {"tienda": "zara", "nombre": "Bóxer pack 3", "precio": 19.95, "color": "Negro", "foto": "f2", "url": "u2"},
    {"tienda": "bershka", "nombre": "Pack 3 boxer rosa", "precio": 15.99, "color": "Rosa", "foto": "f3", "url": "u3"},
    {"tienda": "zara", "nombre": "Bóxer seda", "precio": 45.0, "color": "Negro", "foto": "f4", "url": "u4"},
]


def test_busca_compara_y_recomienda(armario, claude, monkeypatch):
    prendas_aprobadas(armario)
    buscadas = []

    async def buscar(consulta, transport=None):
        buscadas.append(consulta)
        return PACKS if "pack" in consulta else PACKS[:2]   # lo repetido entre búsquedas, una vez
    monkeypatch.setattr(tiendas, "buscar", buscar)
    b = busquedas.crear(armario, "  pack de calzoncillos   negros ", "jarvis")
    assert b["estado"] == "buscando" and b["peticion"] == "pack de calzoncillos negros" and b["origen"] == "jarvis"
    claude.respuestas = [
        {"titulo": "Calzoncillos negros", "busquedas": ["pack boxer negro", "calzoncillos negros", "PACK BOXER NEGRO",
                                                        "a", "b", "c"], "precio_max": "30"},
        {"resumen": "Te recomiendo el de H&M (c1): sale a 4 € cada uno.",
         "productos": [{"ref": "c1", "color": "Negro", "por_que": "5 por 19,99 €: 4 € la unidad."},
                       {"ref": "c4", "por_que": "Se pasa."}, {"ref": "c9"}, {"ref": "c1"},
                       {"ref": "c2", "por_que": "Modal."}]}]
    r = asyncio.run(busquedas.buscar(armario, b["id"], "- Estilo: urbano"))
    assert r["estado"] == "listo"
    res = r["resultado"]
    assert res["titulo"] == "Calzoncillos negros" and res["precio_max"] == 30
    assert res["resumen"] == "Te recomiendo el de H&M: sale a 4 € cada uno."   # sin la referencia
    assert [p["url"] for p in res["productos"]] == ["u1", "u2"]
    assert res["productos"][0]["foto"] == "f1-negro" and res["productos"][0]["color"] == "Negro"
    assert "fotos" not in res["productos"][0]
    assert buscadas == ["pack boxer negro", "calzoncillos negros", "a", "b"]   # sin repetir y como mucho 4
    plan, elegir = claude.vistas[0][0], claude.vistas[1][0]
    assert "«pack de calzoncillos negros»" in plan and "Quién lo lleva" in plan
    assert "(como mucho 30 €)" in elegir and "Bóxer seda" not in elegir        # lo caro ni se le enseña
    assert elegir.count("Pack de 5 calzoncillos trunk") == 1
    assert busquedas.leer(armario)[0] == r


def test_sin_nada_que_valga_y_con_error(armario, claude, monkeypatch):
    async def nada(consulta, transport=None):
        return []
    monkeypatch.setattr(tiendas, "buscar", nada)
    with pytest.raises(ValueError):
        busquedas.crear(armario, "   ")
    b = busquedas.crear(armario, "jersey negro de punto, 40 €")
    claude.respuestas = [{"titulo": "Jersey negro", "busquedas": [], "precio_max": 40}]
    r = asyncio.run(busquedas.buscar(armario, b["id"]))
    assert r["resultado"]["productos"] == [] and "por menos de 40 €" in r["resultado"]["resumen"]
    assert len(claude.vistas) == 1                                             # sin productos, no se pregunta más
    claude.respuestas = [ia.Saturado("Claude no está disponible ahora mismo.")]
    busquedas.empezar(armario, b["id"])
    with pytest.raises(ia.Saturado):
        asyncio.run(busquedas.buscar(armario, b["id"]))
    assert busquedas.obtener(armario, b["id"])["estado"] == "error"
    with pytest.raises(KeyError):
        busquedas.empezar(armario, "nada")


def test_recuperar_y_limite(armario):
    for i in range(busquedas.MAX_BUSQUEDAS + 2):
        busquedas.crear(armario, f"cosa {i}")
    lista = busquedas.leer(armario)
    assert len(lista) == busquedas.MAX_BUSQUEDAS and lista[0]["peticion"] == f"cosa {busquedas.MAX_BUSQUEDAS + 1}"
    with pytest.raises(ValueError):
        busquedas.empezar(armario, lista[0]["id"])                             # ya se está buscando
    busquedas.recuperar(armario)
    assert {b["estado"] for b in busquedas.leer(armario)} == {"error"}


def test_api(tmp_path, monkeypatch, claude):
    from app import main
    monkeypatch.setattr(main, "DATOS", tmp_path / "datos")

    async def buscar(consulta, transport=None):
        return PACKS[:2]
    monkeypatch.setattr(tiendas, "buscar", buscar)
    with TestClient(main.app) as c:
        assert c.post("/api/busquedas", json={"peticion": ""}).status_code == 400
        claude.respuestas = [{"titulo": "Calzoncillos", "busquedas": ["boxer negro"], "precio_max": None},
                             {"resumen": "El de H&M.", "productos": [{"ref": "c1", "por_que": "Barato."}]}]
        r = c.post("/api/busquedas", json={"peticion": "calzoncillos negros", "origen": "raro"})
        assert r.status_code == 202 and r.json()["origen"] == "web"
        id = r.json()["id"]
        for _ in range(50):
            b = c.get(f"/api/busquedas/{id}").json()
            if b["estado"] != "buscando":
                break
            time.sleep(0.05)
        assert b["estado"] == "listo" and b["resultado"]["productos"][0]["url"] == "u1"
        assert c.get("/api/busquedas").json()["busquedas"][0]["id"] == id
        assert c.get("/api/busquedas/nada").status_code == 404
        claude.respuestas = [{"titulo": "Otra vez", "busquedas": ["boxer"]}, {"resumen": "", "productos": []}]
        assert c.post(f"/api/busquedas/{id}/repetir").status_code == 202
        assert c.post("/api/busquedas/nada/repetir").status_code == 404
        for _ in range(50):
            b = c.get(f"/api/busquedas/{id}").json()
            if b["estado"] != "buscando":
                break
            time.sleep(0.05)
        assert b["resultado"]["titulo"] == "Otra vez" and b["resultado"]["productos"] == []
        assert c.delete(f"/api/busquedas/{id}").status_code == 204
        assert c.delete(f"/api/busquedas/{id}").status_code == 404
