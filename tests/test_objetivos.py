import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from app import ia, objetivos, tiendas
from conftest import jpeg
from test_compras import PRODUCTOS, prendas_aprobadas

RESPUESTA = {
    "titulo": "Total black con textura", "claves": "Un solo color y texturas distintas.",
    "piezas": [{"pieza": "Jersey de canalé negro", "tiene": ["p1", "p2", "p3"], "parecido": "parecida",
                "diferencia": "El tuyo es liso.", "busqueda": "no hace falta"},
               {"pieza": "Pantalón de pinzas negro", "tiene": ["p99"], "busqueda": "pantalón pinzas negro"},
               {"pieza": "Zapatos de piel", "tiene": [], "parecido": "igual", "diferencia": "x"},
               {"pieza": ""}, "basura"],
    "como": "Con tu jersey negro y tu vaquero negro.", "encaje": "va", "encaje_por_que": "Es limpio."}


def test_crear_y_analizar(armario, claude, monkeypatch):
    ids = prendas_aprobadas(armario)
    buscadas = []

    async def buscar(consulta, transport=None):
        buscadas.append(consulta)
        return PRODUCTOS if "zapatos" in consulta.lower() else []
    monkeypatch.setattr(tiendas, "buscar", buscar)
    o = objetivos.crear(armario, [jpeg(), jpeg()], "Tres looks para la cena de empresa; el segundo, total black.",
                        "https://www.instagram.com/reel/x", "jarvis")
    assert o["estado"] == "analizando" and len(o["fotos"]) == 2 and o["origen"] == "jarvis"
    claude.respuestas = [RESPUESTA, {"elecciones": [{"falta": 3, "productos": [{"ref": "c1", "por_que": "Lisos."}]}]}]
    r = asyncio.run(objetivos.analizar(armario, o["id"], "- Estilo: urbano"))
    assert r["estado"] == "listo" and r["error"] == ""
    res = r["resultado"]
    assert res["titulo"] == "Total black con textura" and res["encaje"] == "va"
    p1, p2, p3 = res["piezas"]
    assert p1 == {"pieza": "Jersey de canalé negro", "tiene": ids[:2], "parecido": "parecida",
                  "diferencia": "El tuyo es liso.", "busqueda": "no hace falta", "productos": []}
    assert p2["tiene"] == [] and p2["busqueda"] == "pantalón pinzas negro" and p2["parecido"] == ""
    assert p3["busqueda"] == "Zapatos de piel" and p3["diferencia"] == ""
    assert buscadas == ["no hace falta", "pantalón pinzas negro", "Zapatos de piel"]   # la parecida, también
    assert [p["url"] for p in p3["productos"]] == ["u1"] and p3["productos"][0]["por_que"] == "Lisos."
    instruccion, fotos = claude.vistas[0]
    assert len(fotos) == 2 and "total black" in instruccion and "Prenda 0" in instruccion
    assert "Quién lo lleva" in instruccion
    assert objetivos.leer(armario)[0] == r                               # queda guardado


def test_solo_con_descripcion_y_sin_nada(armario, claude, monkeypatch):
    prendas_aprobadas(armario)

    async def nada(consulta, transport=None):
        return []
    monkeypatch.setattr(tiendas, "buscar", nada)
    with pytest.raises(ValueError):
        objetivos.crear(armario, [], "  ")
    o = objetivos.crear(armario, [], "Chaqueta marrón, camiseta crema y vaquero claro")
    claude.respuestas = [{"titulo": "Workwear", "piezas": [{"pieza": "Chaqueta marrón", "tiene": []}]}]
    r = asyncio.run(objetivos.analizar(armario, o["id"]))
    instruccion, fotos = claude.vistas[0]
    assert fotos is None and "No hay fotos" in instruccion and len(claude.vistas) == 1   # sin productos, sin elegir
    assert r["resultado"]["encaje"] == "neutra" and r["resultado"]["piezas"][0]["productos"] == []


def test_si_falla_queda_con_error_y_se_repite(armario, claude):
    prendas_aprobadas(armario)
    o = objetivos.crear(armario, [jpeg()])
    claude.respuestas = [ia.Saturado("Claude está saturado.")]
    with pytest.raises(ia.IAError):
        asyncio.run(objetivos.analizar(armario, o["id"]))
    assert objetivos.obtener(armario, o["id"])["estado"] == "error"
    assert objetivos.empezar(armario, o["id"])["estado"] == "analizando"
    with pytest.raises(ValueError):
        objetivos.empezar(armario, o["id"])
    objetivos.recuperar(armario)                                          # al arrancar la app
    assert objetivos.obtener(armario, o["id"])["error"].startswith("Se interrumpió")
    claude.respuestas = [{"piezas": []}]
    with pytest.raises(ia.IAError):
        asyncio.run(objetivos.analizar(armario, o["id"]))


def test_se_quedan_los_ultimos_y_se_borran_sus_fotos(armario, monkeypatch):
    monkeypatch.setattr(objetivos, "MAX_OBJETIVOS", 2)
    primero = objetivos.crear(armario, [jpeg()])
    objetivos.crear(armario, [], "b")
    tercero = objetivos.crear(armario, [jpeg()])
    assert [o["id"] for o in objetivos.leer(armario)][0] == tercero["id"] and len(objetivos.leer(armario)) == 2
    assert not (objetivos.carpeta(armario) / f"{primero['fotos'][0]}.jpg").exists()
    assert objetivos.borrar(armario, tercero["id"]) and not objetivos.borrar(armario, tercero["id"])
    assert not (objetivos.carpeta(armario) / f"{tercero['fotos'][0]}.jpg").exists()


def test_api(tmp_path, monkeypatch, claude):
    from app import main
    monkeypatch.setattr(main, "DATOS", tmp_path / "datos")

    async def nada(consulta, transport=None):
        return []
    monkeypatch.setattr(tiendas, "buscar", nada)
    with TestClient(main.app) as c:
        prendas_aprobadas(c.app.state.armario)
        assert c.post("/api/objetivos", data={"descripcion": ""}).status_code == 400
        demasiadas = [("fotos", (f"{i}.jpg", jpeg(), "image/jpeg")) for i in range(5)]
        assert c.post("/api/objetivos", files=demasiadas).status_code == 400
        claude.respuestas = [{"titulo": "Look", "piezas": [{"pieza": "Jersey", "tiene": ["p1"]}]}]
        r = c.post("/api/objetivos", files=[("fotos", ("a.jpg", jpeg(), "image/jpeg"))], data={"origen": "raro"})
        assert r.status_code == 202 and r.json()["origen"] == "web"
        id, foto = r.json()["id"], r.json()["fotos"][0]
        for _ in range(50):
            o = c.get("/api/objetivos").json()["objetivos"][0]
            if o["estado"] != "analizando":
                break
            time.sleep(0.05)
        assert o["estado"] == "listo" and o["resultado"]["titulo"] == "Look"
        assert c.get(f"/objetivos/foto/{foto}").headers["content-type"] == "image/jpeg"
        assert c.get("/objetivos/foto/../datos").status_code == 404
        claude.respuestas = [{"titulo": "Otra vez", "piezas": [{"pieza": "Jersey", "tiene": ["p1"]}]}]
        assert c.post(f"/api/objetivos/{id}/repetir").status_code == 202
        assert c.post("/api/objetivos/nada/repetir").status_code == 404
        for _ in range(50):
            o = c.get("/api/objetivos").json()["objetivos"][0]
            if o["estado"] != "analizando":
                break
            time.sleep(0.05)
        assert o["resultado"]["titulo"] == "Otra vez"
        assert c.delete(f"/api/objetivos/{id}").status_code == 204
        assert c.delete(f"/api/objetivos/{id}").status_code == 404
