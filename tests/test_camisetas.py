"""Las camisetas de fútbol: prendas de la colección (`ficha.coleccion = "futbol"`), con sus datos en `ficha.futbol`."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from app import fotos, ia, proceso
from conftest import FICHA, jpeg, openai

CAMISETA = {"club": "Sevilla FC", "seleccion": False, "temporada": "2005/06", "equipacion": "local",
            "version": "jugador", "marca": "Joma", "patrocinador": "Andalucía", "dorsal": "3", "jugador": "DANI ALVES",
            "competicion": "UEFA", "resumen": "La de la primera UEFA.", "valor_min": "120", "valor_max": 180.4,
            "razon_valor": "Así se venden.", "confianza": "alta"}


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "DATOS", tmp_path / "datos")
    with TestClient(main.app) as c:
        yield c


def test_limpiar_y_nombre():
    f = ia.limpiar_camiseta({**CAMISETA, "equipacion": "rara", "version": None, "valor_min": "mucho", "seleccion": "sí"})
    assert f["equipacion"] == "otra" and f["version"] == "desconocida" and f["seleccion"] is False
    assert f["valor_min"] is None and f["valor_max"] == 180
    assert ia.nombre_camiseta(f) == "Sevilla FC 2005/06"
    assert ia.nombre_camiseta(ia.limpiar_camiseta(CAMISETA)) == "Sevilla FC 2005/06 · local"
    assert ia.nombre_camiseta({}) == "Camiseta de fútbol"


def test_la_cola_identifica_la_camiseta_con_delante_y_espalda(armario, claude):
    id = armario.crear(fotos.normalizar(jpeg()), coleccion="futbol")
    assert armario.obtener(id)["ficha"] == {"coleccion": "futbol", "ponible": False}
    armario.ruta(id, "espalda-original").write_bytes(fotos.normalizar(jpeg(color="blue")))
    claude.respuestas = [FICHA, FICHA, {"rotacion": 0}, CAMISETA]   # giro, ficha, giro de la espalda, camiseta
    assert asyncio.run(proceso.procesar_una(armario, "o", openai())) == "hecha"
    f = armario.obtener(id)["ficha"]
    assert f["coleccion"] == "futbol" and f["ponible"] is False and f["futbol"]["jugador"] == "DANI ALVES"
    assert f["nombre"] == "Sevilla FC 2005/06 · local" and f["descripcion_en"] == FICHA["descripcion_en"]
    assert len(claude.vistas[3][1]) == 2                             # delante y espalda juntas
    # al repetir la foto no se vuelve a identificar
    armario.cambiar(id, estado="en_cola")
    claude.vistas.clear()
    asyncio.run(proceso.procesar_una(armario, "o", openai()))
    assert claude.vistas == [] and armario.obtener(id)["ficha"]["futbol"]["dorsal"] == "3"


def test_solo_las_ponibles_entran_en_el_armario(armario):
    normal = armario.crear(jpeg())
    cami = armario.crear(jpeg(), coleccion="futbol")
    for id in (normal, cami):
        armario.cambiar(id, estado="aprobada", ficha={**armario.obtener(id)["ficha"], **FICHA})
    assert [p["id"] for p in armario.vestibles()] == [normal]
    armario.cambiar(cami, ficha={**armario.obtener(cami)["ficha"], "ponible": True})
    assert {p["id"] for p in armario.vestibles()} == {normal, cami}


def test_api_subir_cambiar_y_faltan(cliente):
    assert cliente.post("/api/prendas", files={"foto": ("p.jpg", jpeg(), "image/jpeg")},
                        data={"coleccion": "sellos"}).status_code == 400
    id = cliente.post("/api/prendas", files={"foto": ("p.jpg", jpeg(), "image/jpeg")},
                      data={"coleccion": "futbol"}).json()["id"]
    normal = cliente.post("/api/prendas", files={"foto": ("p.jpg", jpeg(), "image/jpeg")}).json()["id"]
    a = cliente.app.state.armario
    a.cambiar(id, ficha={**a.obtener(id)["ficha"], **FICHA, "futbol": ia.limpiar_camiseta(CAMISETA)})
    assert cliente.patch(f"/api/prendas/{normal}", json={"ficha": {"ponible": True}}).status_code == 400
    assert cliente.patch(f"/api/prendas/{id}", json={"ficha": {"ponible": "sí"}}).status_code == 400
    assert cliente.patch(f"/api/prendas/{id}", json={"ficha": {"futbol": {"club": " "}}}).status_code == 400
    r = cliente.patch(f"/api/prendas/{id}", json={"ficha": {"ponible": True, "futbol": {
        "temporada": "2006/07", "talla": "L", "estado": "muy buen estado", "firmada": True, "pagado": "45",
        "como_llego": "Regalo", "estado_raro": 1}}})
    assert r.status_code == 200
    f = r.json()["ficha"]
    assert f["ponible"] is True and f["nombre"] == "Sevilla FC 2006/07 · local"
    assert f["futbol"]["jugador"] == "DANI ALVES" and f["futbol"]["firmada"] is True and f["futbol"]["pagado"] == 45
    assert "estado_raro" not in f["futbol"]
    assert "estados_camiseta" in cliente.get("/api/opciones").json()
    assert cliente.get("/api/camisetas/faltan").json() == []
    assert cliente.put("/api/camisetas/faltan", json={"faltan": [{"club": ""}]}).status_code == 400
    r = cliente.put("/api/camisetas/faltan", json={"faltan": [{"club": "Sevilla FC", "temporada": "1993/94",
                                                              "equipacion": "nada"}]})
    assert r.json() == [{"club": "Sevilla FC", "temporada": "1993/94", "equipacion": "local", "nota": ""}]
    assert cliente.get("/api/camisetas/faltan").json() == r.json()
