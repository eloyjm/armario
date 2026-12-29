import asyncio
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app import fotos, probador
from conftest import FICHA, jpeg, openai


def _prenda(armario, nombre, categoria):
    id = armario.crear(fotos.normalizar(jpeg()))
    armario.cambiar(id, estado="aprobada", ficha={**FICHA, "nombre": nombre, "categoria": categoria})
    armario.ruta(id, "catalogo").write_bytes(jpeg(30, 40, "white"))
    return id


def _look(armario, reloj=None):
    ids = [_prenda(armario, "Sudadera verde", "capa"), _prenda(armario, "Camiseta negra", "arriba"),
           _prenda(armario, "Vaquero", "abajo")]
    return armario.guardar_look("cine", "", {"looks": [{"titulo": "Cine", "prendas": ids, "reloj": reloj, "porque": ""}],
                                             "aviso": ""})


def test_las_referencias_se_guardan_reducidas_y_las_caras_se_sustituyen(armario):
    assert probador.referencias(armario) == {"cuerpo": False, "cara-1": False, "cara-2": False, "cara-3": False}
    r = probador.poner_referencias(armario, jpeg(3000, 4000), [jpeg(), jpeg(), jpeg(), jpeg()])
    assert r == {"cuerpo": True, "cara-1": True, "cara-2": True, "cara-3": True}      # como mucho tres caras
    assert max(fotos._abrir((probador.carpeta(armario) / "cuerpo.jpg").read_bytes()).size) == 1024
    assert probador.poner_referencias(armario, None, [jpeg()]) == {"cuerpo": True, "cara-1": True, "cara-2": False,
                                                                   "cara-3": False}
    with pytest.raises(fotos.FotoError):
        probador.poner_referencias(armario, b"no es una foto", [])


def test_instruccion_en_orden_con_la_altura_y_el_reloj():
    prendas = [{"ficha": {"nombre": "Camiseta negra", "categoria": "arriba"}},
               {"ficha": {"nombre": "Sudadera verde", "categoria": "capa"}}]
    texto = probador.instruccion(prendas, {"aspecto": "Discreto: caja mediana"}, {"altura": "1,72", "complexion": "atlético",
                                                                                 "piel": "clara con subtono cálido"}, 2, "Cine")
    assert "first 3 images" in texto and "images 2 to 3 his face" in texto
    assert "«clara con subtono cálido»" in texto and "never paler" in texto
    assert f"Pose: {probador.pose('Cine')}." in texto and "never a big toothy grin" in texto
    assert "- Image 4: Camiseta negra (arriba)" in texto and "- Image 5: Sudadera verde (capa) (worn over" in texto
    assert "- Image 6: the wristwatch, on his left wrist (Discreto: caja mediana)." in texto
    assert "He is 1.72 m tall. Build: atlético." in texto and "7 heads" in texto
    sin = probador.instruccion(prendas[:1], None, {}, 0)
    assert "image 2 his face" in probador.instruccion(prendas[:1], None, {}, 1)
    assert "first 1 images" in sin and "his face up close" not in sin and "wristwatch" not in sin and "tall." not in sin


def test_generar_con_las_fotos_de_referencia_y_las_prendas(armario):
    guardado = _look(armario)
    look = guardado["resultado"]["looks"][0]
    with pytest.raises(ValueError):
        asyncio.run(probador.generar(armario, look, {}, "o", openai()))      # sin foto de cuerpo entero
    probador.poner_referencias(armario, jpeg(), [jpeg()])
    vistas = []
    id = asyncio.run(probador.generar(armario, look, {"altura": "1,72"}, "o", openai(vistas)))
    assert (probador.carpeta(armario) / f"{id}.jpg").is_file()
    cuerpo = vistas[0].content
    assert cuerpo.count(b'name="image[]"') == 5                            # cuerpo, cara y tres prendas
    assert b"quality" in cuerpo and b"medium" in cuerpo
    # De dentro afuera: la camiseta (arriba) antes que la sudadera (capa)
    assert cuerpo.index(b"Image 3: Camiseta negra") < cuerpo.index(b"Image 4: Sudadera verde")


def _con_tienda(vistas, foto=None):
    """OpenAI falso que además sirve la foto del producto de la tienda."""
    de_openai = openai(vistas)

    def manejar(req):
        if req.url.host == "static.zara.net":
            vistas.append(req)
            return httpx.Response(200, content=foto if foto is not None else jpeg(50, 70, "green"))
        return de_openai.handle_request(req)
    return httpx.MockTransport(manejar)


PASO = {"que": "Cargo oliva", "categoria": "abajo",
        "producto": {"tienda": "zara", "nombre": "Pantalón cargo", "foto": "https://static.zara.net/cargo.jpg"}}


def test_generar_el_paso_mas_con_la_foto_de_la_tienda(armario):
    probador.poner_referencias(armario, jpeg(), [])
    ids = [_prenda(armario, "Sudadera verde", "capa"), _prenda(armario, "Camiseta negra", "arriba")]
    look = {"titulo": "Cargo", "prendas": ids, "reloj": None, "paso": PASO}
    vistas = []
    asyncio.run(probador.generar(armario, look, {}, "o", _con_tienda(vistas)))
    assert str(vistas[0].url) == "https://static.zara.net/cargo.jpg"
    cuerpo = vistas[1].content
    assert cuerpo.count(b'name="image[]"') == 4                            # cuerpo, dos prendas suyas y la nueva
    # de dentro afuera y de arriba abajo: la nueva (abajo) después de la camiseta y la sudadera
    assert cuerpo.index(b"Image 2: Camiseta negra") < cuerpo.index(b"Image 3: Sudadera verde")
    assert "Image 4: Pantalón cargo (abajo), the garment as shown in this shop photo".encode() in cuerpo
    assert b"ignore the model wearing it" in cuerpo


@pytest.mark.parametrize("foto, url", [(b"no es una foto", PASO["producto"]["foto"]), (None, "http://x/cargo.jpg"),
                                       (None, "")])
def test_paso_mas_sin_foto_de_la_tienda_que_valga(armario, foto, url):
    probador.poner_referencias(armario, jpeg(), [])
    ids = [_prenda(armario, "Camiseta negra", "arriba")]
    look = {"titulo": "Cargo", "prendas": ids, "paso": {**PASO, "producto": {**PASO["producto"], "foto": url}}}
    vistas = []
    with pytest.raises(ValueError):
        asyncio.run(probador.generar(armario, look, {}, "o", _con_tienda(vistas, foto)))
    assert not any(v.url.host == "api.openai.com" for v in vistas)          # sin foto no se paga nada


def test_cada_look_con_su_pose_y_siempre_la_misma():
    poses = {probador.pose(t) for t in ["Cine", "Cena", "Urbano verde oscuro", "Clásico elegante", "Punto taupe y cargo"]}
    assert len(poses) > 1 and probador.pose("Cine") == probador.pose("Cine")


def test_sin_saldo_se_avisa(armario):
    from app import ia
    probador.poner_referencias(armario, jpeg(), [])
    look = _look(armario)["resultado"]["looks"][0]
    sin_saldo = openai(codigo=429, error={"type": "insufficient_quota", "code": "credit_balance_exhausted"})
    with pytest.raises(ia.SinSaldo):
        asyncio.run(probador.generar(armario, look, {}, "o", sin_saldo))


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "DATOS", tmp_path / "datos")
    with TestClient(main.app) as c:
        yield c


def test_api_referencias_probar_y_borrar(cliente, monkeypatch):
    from app import main
    armario = main.app.state.armario
    guardado = _look(armario)
    url = f"/api/looks/{guardado['id']}/0/probar"
    assert cliente.post(url).status_code == 409                            # falta la foto de cuerpo entero
    assert cliente.post("/api/probador").status_code == 400
    r = cliente.post("/api/probador", files=[("cuerpo", ("c.jpg", jpeg(), "image/jpeg")),
                                             ("caras", ("a.jpg", jpeg(), "image/jpeg"))])
    assert r.json() == {"cuerpo": True, "cara-1": True, "cara-2": False, "cara-3": False} == cliente.get("/api/probador").json()
    assert cliente.get("/probador/cuerpo").status_code == 200 and cliente.get("/probador/cara-2").status_code == 404
    assert cliente.get("/probador/..%2Fsecreto").status_code == 404

    hechas = []

    async def generar(armario_, look, perfil, clave):
        hechas.append(look["titulo"])
        id = f"{len(hechas):032x}"
        (probador.carpeta(armario_) / f"{id}.jpg").write_bytes(jpeg())
        return id
    monkeypatch.setattr(probador, "generar", generar)
    assert cliente.post(f"/api/looks/{guardado['id']}/5/probar").status_code == 404
    r = cliente.post(url)
    assert r.status_code == 202 and r.json()["probador"]["estado"] == "procesando"
    for _ in range(50):                                                    # se hace en segundo plano
        p = armario.look(guardado["id"])["resultado"]["looks"][0]["probador"]
        if p["estado"] != "procesando":
            break
        time.sleep(0.02)
    assert p == {"estado": "lista", "foto": f"{1:032x}", "error": ""}
    assert cliente.get(f"/probador/{p['foto']}").status_code == 200
    # Repetirla sustituye la foto anterior
    cliente.post(url)
    for _ in range(50):
        p = armario.look(guardado["id"])["resultado"]["looks"][0]["probador"]
        if p["estado"] != "procesando":
            break
        time.sleep(0.02)
    assert p["foto"] == f"{2:032x}" and not (probador.carpeta(armario) / f"{1:032x}.jpg").exists()
    # Al borrar el look se borra su foto
    assert cliente.delete(f"/api/looks/{guardado['id']}").status_code == 204
    assert not (probador.carpeta(armario) / f"{2:032x}.jpg").exists()


def test_lo_que_se_quedo_a_medias_al_arrancar_pasa_a_error(armario):
    guardado = _look(armario)
    guardado["resultado"]["looks"][0]["probador"] = {"estado": "procesando"}
    armario.cambiar_look(guardado["id"], guardado["resultado"])
    probador.recuperar(armario)
    p = armario.look(guardado["id"])["resultado"]["looks"][0]["probador"]
    assert p["estado"] == "error" and "vuelve a pedirla" in p["error"]
