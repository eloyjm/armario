import asyncio

import pytest
from fastapi.testclient import TestClient

from app import correas, deseos
from conftest import jpeg, openai

PROPUESTAS = {"propuestas": [
    {"nombre": "Piel marrón tabaco", "material": "piel", "color": "marrón", "porque": "Calienta la esfera crema",
     "ancho_mm": 20, "precio": "20–40 €", "descripcion_en": "tobacco-brown calf leather strap, steel pin buckle"},
    {"nombre": "Malla milanesa", "material": "acero", "color": "plata", "porque": "Más formal",
     "ancho_mm": 99, "precio": "30 €", "descripcion_en": "polished steel milanese mesh bracelet"},
    {"nombre": "Sin descripción"},                                                          # no vale: se descarta
]}


def _reloj(armario, **extra):
    id = armario.crear_reloj([jpeg()])
    armario.cambiar_reloj(id, **{"alta": "aprobado", "tipo": "pulsera", "nombre": "Orient Bambino", "marca": "Orient",
                                 "catalogo": armario.foto_reloj(jpeg(40, 40, "white")), **extra})
    return id


def test_proponer_y_redibujar_cada_correa(armario, claude):
    id = _reloj(armario, material="Acero con correa de piel negra")
    claude.respuestas = [PROPUESTAS]
    correas.pedir(armario, id)
    assert armario.reloj(id)["correas"]["estado"] == "procesando"
    assert armario.recuento()["relojes_en_proceso"] == 1
    vistas = []
    asyncio.run(correas.generar(armario, id, "o", openai(vistas)))
    c = armario.reloj(id)["correas"]
    assert c["estado"] == "lista" and len(c["propuestas"]) == 2
    assert c["propuestas"][0]["ancho_mm"] == 20 and c["propuestas"][1]["ancho_mm"] is None     # 99 mm no es un ancho
    assert all((armario.fotos_relojes / p["foto"]).is_file() for p in c["propuestas"])
    instruccion, foto = claude.vistas[0]
    assert "«Orient Bambino»" in instruccion and "Acero con correa de piel negra" in instruccion and foto
    assert len(vistas) == 2 and b"replace ONLY the strap" in vistas[0].content
    assert b"tobacco-brown calf leather" in vistas[0].content and b"milanese" in vistas[1].content
    # A la lista de deseos, con su imagen; repetir borra las imágenes de antes
    d = correas.a_deseos(armario, id, 0)
    assert d["titulo"] == "Correa: Piel marrón tabaco" and d["foto"] is True and "20 mm entre asas" in d["detalle"]
    assert (deseos.carpeta(armario) / f"{d['id']}.jpg").is_file()
    viejas = [p["foto"] for p in c["propuestas"]]
    correas.pedir(armario, id)
    assert not any((armario.fotos_relojes / f).exists() for f in viejas)
    with pytest.raises(ValueError):
        correas.pedir(armario, id)                                                          # ya en marcha


def test_fallos_y_relojes_que_no_valen(armario, claude):
    sin_catalogo = armario.crear_reloj([jpeg()])
    with pytest.raises(KeyError):
        correas.pedir(armario, sin_catalogo)
    with pytest.raises(KeyError):
        correas.pedir(armario, _reloj(armario, tipo="bolsillo"))
    id = _reloj(armario)
    claude.respuestas = [{"propuestas": []}]
    correas.pedir(armario, id)
    asyncio.run(correas.generar(armario, id, "o", openai()))
    assert armario.reloj(id)["correas"]["estado"] == "error"
    # Una imagen que falla no tumba las demás
    claude.respuestas = [PROPUESTAS]
    correas.pedir(armario, id)
    asyncio.run(correas.generar(armario, id, "o", openai(codigo=400, error={"message": "mal"})))
    c = armario.reloj(id)["correas"]
    assert c["estado"] == "lista" and all(p["error"] and not p["foto"] for p in c["propuestas"])
    # Se interrumpió a medias: al arrancar pasa a error; borrar el reloj borra sus imágenes
    armario.cambiar_reloj(id, correas={"estado": "procesando", "propuestas": []})
    correas.recuperar(armario)
    assert armario.reloj(id)["correas"]["estado"] == "error"


def test_borrar_el_reloj_borra_las_imagenes(armario, claude):
    id = _reloj(armario)
    claude.respuestas = [PROPUESTAS]
    correas.pedir(armario, id)
    asyncio.run(correas.generar(armario, id, "o", openai()))
    fotos_ = [p["foto"] for p in armario.reloj(id)["correas"]["propuestas"]]
    armario.borrar_reloj(id)
    assert not any((armario.fotos_relojes / f).exists() for f in fotos_)


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "DATOS", tmp_path / "datos")
    with TestClient(main.app) as c:
        yield c


def test_api(cliente, monkeypatch, claude):
    armario = cliente.app.state.armario
    id = _reloj(armario)
    hechos = []

    async def generar(a, i, clave, transport=None):
        hechos.append(i)
    monkeypatch.setattr(correas, "generar", generar)
    assert cliente.post("/api/relojes/no-existe/correas").status_code == 404
    r = cliente.post(f"/api/relojes/{id}/correas")
    assert r.status_code == 202 and r.json()["correas"]["estado"] == "procesando" and hechos == [id]
    assert cliente.post(f"/api/relojes/{id}/correas").status_code == 409
    assert cliente.patch(f"/api/relojes/{id}", json={"correas": {}}).json()["correas"]["estado"] == "procesando"
    assert cliente.post(f"/api/relojes/{id}/correas/0/deseo").status_code == 404
    armario.cambiar_reloj(id, correas={"estado": "lista", "propuestas": [{"nombre": "NATO gris", "foto": ""}]})
    d = cliente.post(f"/api/relojes/{id}/correas/0/deseo")
    assert d.status_code == 201 and d.json()["foto"] is False and d.json()["nota"] == "Para el Orient Bambino"
