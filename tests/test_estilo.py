import asyncio
import json
import secrets
import time

from fastapi.testclient import TestClient

from app import estilo, ia, perfil
from conftest import jpeg, openai


def test_la_primera_ronda_son_los_doce_estilos_con_sus_fotos(armario):
    estilo.guardar(armario, {"rondas": [estilo.ronda_inicial()]})
    vistas = []
    asyncio.run(estilo.generar_fotos(armario, 0, {"complexion": "atlético"}, "o", openai(vistas)))
    ronda = estilo.leer(armario)["rondas"][0]
    assert ronda["estado"] == "lista" and len(ronda["tarjetas"]) == 12
    assert all((estilo.carpeta(armario) / f"{t['foto']}.jpg").is_file() for t in ronda["tarjetas"])
    pedido = json.loads(vistas[0].content)
    assert str(vistas[0].url).endswith("/images/generations") and pedido["quality"] == "low"
    assert "atlético build" in pedido["prompt"] and "whole body" in pedido["prompt"]


def test_si_openai_falla_la_ronda_queda_con_error_y_se_completa_despues(armario):
    estilo.guardar(armario, {"rondas": [estilo.ronda_inicial()]})
    asyncio.run(estilo.generar_fotos(armario, 0, {}, "o", openai(codigo=503)))
    ronda = estilo.leer(armario)["rondas"][0]
    assert ronda["estado"] == "error" and "OpenAI" in ronda["error"] and not any(t["foto"] for t in ronda["tarjetas"])
    asyncio.run(estilo.generar_fotos(armario, 0, {}, "o", openai()))
    assert estilo.leer(armario)["rondas"][0]["estado"] == "lista"


def test_los_votos_y_la_ronda_siguiente_con_claude(armario, claude):
    estilo.guardar(armario, {"rondas": [estilo.ronda_inicial()]})
    t = estilo.leer(armario)["rondas"][0]["tarjetas"]
    estilo.votar(armario, 0, t[1]["id"], "si", ["Los colores", "inventado"], "me encanta el punto")
    estilo.votar(armario, 0, t[8]["id"], "no", [], "")
    actual = estilo.leer(armario)
    assert actual["rondas"][0]["tarjetas"][1]["motivos"] == ["Los colores"]
    votos = estilo.texto_votos(actual)
    assert "Old money" in votos and ": si · le pesa: Los colores · «me encanta el punto»" in votos
    assert "Techwear" in votos and "Urbano" not in votos   # solo lo votado
    claude.respuestas.append({"lectura": "Te tira lo clásico.", "tarjetas": [
        {"nombre": "Clásico relajado", "descripcion": "Polo de punto y chino", "prendas": "a knit polo and chinos"},
        {"nombre": "Sin prendas"}]})
    ronda = asyncio.run(estilo.siguiente_ronda(actual, "- Altura: 1,72"))
    assert ronda["lectura"] == "Te tira lo clásico." and [x["nombre"] for x in ronda["tarjetas"]] == ["Clásico relajado"]
    assert "Old money" in claude.vistas[0][0] and "1,72" in claude.vistas[0][0]


def test_cuestionario_por_la_api_hasta_el_perfil(armario, claude, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "Armario", lambda _: armario)
    monkeypatch.setattr(estilo, "foto", _foto_falsa)
    with TestClient(main.app) as cliente:
        assert cliente.get("/api/estilo").json()["rondas"] == []
        assert cliente.post("/api/estilo/rumbo").status_code == 409            # sin votos
        assert cliente.post("/api/estilo/ronda").status_code == 202
        ronda = _esperar(cliente, 0)
        assert len(ronda["tarjetas"]) == 12
        assert cliente.get(f"/estilo/{ronda['tarjetas'][0]['foto']}").status_code == 200
        assert cliente.post("/api/estilo/ronda").status_code == 409            # sin votar nada
        id = ronda["tarjetas"][0]["id"]
        r = cliente.put("/api/estilo/voto", json={"ronda": 0, "id": id, "voto": "si", "motivos": ["El corte"]})
        assert r.json()["rondas"][0]["tarjetas"][0]["voto"] == "si"
        assert cliente.put("/api/estilo/voto", json={"ronda": 0, "id": "otro", "voto": "si"}).status_code == 404
        claude.respuestas.append({"lectura": "Vas a lo ancho.", "tarjetas": [
            {"nombre": "Ancho gris", "descripcion": "Sudadera gris", "prendas": "a grey hoodie"}]})
        assert cliente.post("/api/estilo/ronda").status_code == 202
        assert _esperar(cliente, 1)["lectura"] == "Vas a lo ancho."
        claude.respuestas.append({"rumbo": "Urbano ancho en grises."})
        r = cliente.post("/api/estilo/rumbo")
        assert r.json()["perfil"]["rumbo"] == "Urbano ancho en grises." == perfil.leer(armario)["rumbo"]
        assert "Hacia dónde quieres ir: Urbano ancho" in perfil.texto(perfil.leer(armario))
        assert cliente.delete("/api/estilo").json()["rondas"] == []
        assert not list(estilo.carpeta(armario).glob("*.jpg")) and perfil.leer(armario)["rumbo"]


def test_si_claude_falla_al_preparar_la_ronda_se_puede_repetir(armario, claude, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "Armario", lambda _: armario)
    monkeypatch.setattr(estilo, "foto", _foto_falsa)
    ronda = estilo.ronda_inicial()
    ronda.update(estado="lista")
    ronda["tarjetas"][0]["voto"] = "si"
    estilo.guardar(armario, {"rondas": [ronda]})
    with TestClient(main.app) as cliente:
        claude.respuestas.append(ia.IAError("Claude no ha devuelto una respuesta válida."))
        cliente.post("/api/estilo/ronda")
        assert _esperar(cliente, 1, "error")["error"] == "Claude no ha devuelto una respuesta válida."
        claude.respuestas.append({"tarjetas": [{"nombre": "Otra", "descripcion": "x", "prendas": "y"}]})
        cliente.post("/api/estilo/ronda")
        assert _esperar(cliente, 1)["tarjetas"][0]["nombre"] == "Otra"
        assert len(cliente.get("/api/estilo").json()["rondas"]) == 2


def test_al_arrancar_lo_que_se_preparaba_queda_con_error(armario):
    estilo.guardar(armario, {"rondas": [estilo.ronda_inicial()]})
    estilo.recuperar(armario)
    assert estilo.leer(armario)["rondas"][0]["estado"] == "error"


def test_el_rumbo_puede_ser_mas_largo_que_el_resto_del_perfil():
    largo = perfil.limpiar({"rumbo": "x" * 900, "estilo": "y" * 900})
    assert len(largo["rumbo"]) == 800 and len(largo["estilo"]) == 300


async def _foto_falsa(armario, *_, **__):
    id = secrets.token_hex(16)
    (estilo.carpeta(armario) / f"{id}.jpg").write_bytes(jpeg())
    return id


def _esperar(cliente, n, estado="lista"):
    for _ in range(100):
        rondas = cliente.get("/api/estilo").json()["rondas"]
        if len(rondas) > n and rondas[n]["estado"] == estado:
            return rondas[n]
        time.sleep(0.05)
    raise AssertionError(rondas)
