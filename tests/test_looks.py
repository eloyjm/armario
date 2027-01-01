import asyncio
import json
import tempfile
import time
from datetime import date
from pathlib import Path

import pytest

from app import ia, looks, relojes, tiendas
from app.datos import Armario
from conftest import FICHA, jpeg

COLECCION = [
    {"id": "seiko-kinetic", "nombre": "Seiko Kinetic negro", "marca": "Seiko", "modelo": "Kinetic", "tipo": "pulsera",
     "material": "Acero", "destino": "uso", "fotos": ["a" * 32], "ia": {"resumen": "Diario y sobrio."}, "ponible": True,
     "aspecto": "Mediano, esfera negra; discreto",
     "alta": "aprobado"},
    {"id": "rolex", "nombre": "Rolex Oyster", "tipo": "pulsera", "destino": "coleccion", "fotos": [], "ponible": True,
     "alta": "aprobado"},
    {"id": "nuevo", "nombre": "Sin revisar", "tipo": "pulsera", "fotos": [], "ponible": True, "alta": "pendiente"},
    {"id": "poljot", "nombre": "Poljot de Luxe", "tipo": "pulsera", "fotos": [], "ponible": False, "alta": "aprobado"},
    {"id": "cauny-bolsillo", "nombre": "Cauny de bolsillo", "tipo": "bolsillo", "fotos": ["b" * 32], "ponible": True,
     "alta": "aprobado"},
]


def con_coleccion(armario):
    for r in COLECCION:
        armario.poner_reloj(r["id"], r)
    return armario


def prenda(id, nombre, categoria, **extra):
    return {"id": id * 32, "estado": "aprobada", "ficha": {**FICHA, "nombre": nombre, "categoria": categoria,
                                                           **extra}}


PRENDAS = [prenda("a", "Polo rojo", "arriba"), prenda("b", "Chino beige", "abajo"),
           prenda("c", "Zapatilla blanca", "calzado"), prenda("d", "Vaquero", "abajo"),
           prenda("e", "Sudadera verde", "capa"), prenda("f", "Plumífero negro", "capa")]
# Para la instrucción, el Seiko primero (r1)
RELOJES = sorted(relojes.para_looks(con_coleccion(Armario(Path(tempfile.mkdtemp())))), key=lambda r: r["id"] != "seiko-kinetic")


def test_en_los_looks_solo_los_de_pulsera_ponibles():
    assert [r["id"] for r in RELOJES] == ["seiko-kinetic", "rolex"]
    assert RELOJES[0]["foto"] == "a" * 32 and RELOJES[1]["foto"] == ""
    assert RELOJES[0]["modelo"] == "Seiko Kinetic" and RELOJES[0]["resumen"] == "Diario y sobrio."
    assert RELOJES[0]["aspecto"] == "Mediano, esfera negra; discreto" and RELOJES[1]["aspecto"] == ""
    # Claude no ve las fotos: de cada reloj le llega cómo se ve
    assert "aspecto: Mediano, esfera negra; discreto" in looks._linea_reloj("r1", RELOJES[0])
    assert "aspecto" not in looks._linea_reloj("r2", RELOJES[1])


def test_instruccion_con_referencias_cortas_y_prenda_fija():
    texto = looks.instruccion(PRENDAS, RELOJES, "cena un poco formal", PRENDAS[1], date(2026, 12, 25))
    assert "«cena un poco formal»" in texto and "(invierno)" in texto
    assert "p2: Chino beige · polo · abajo" in texto and "proporción 1.2" in texto
    assert "Pantalón ancho" in texto and "Siluetas que casen" in texto
    assert "p3: Zapatilla blanca · polo · calzado · rojo (negro, blanco) · letras · piqué · formalidad 2" in texto
    assert "tienen que llevar esta prenda: Chino beige (referencia p2)" in texto
    assert "r1: Seiko Kinetic negro · Seiko Kinetic · Acero · de diario · aspecto: Mediano, esfera negra; discreto · Diario y sobrio." in texto
    assert "r2: Rolex Oyster · de colección" in texto
    assert "a" * 32 not in texto                                    # los ids largos no se le pasan
    assert "(ninguno)" in looks.instruccion(PRENDAS, [], "oficina", None, date(2026, 7, 1))


def test_limpiar_deja_solo_lo_que_existe():
    respuesta = {"looks": [
        {"titulo": "Cena", "prendas": ["p1", "P2", "p1", "p99"], "reloj": "r1", "porque": "Rojo y beige."},
        {"titulo": "Solo una", "prendas": ["p1"], "reloj": None},            # con la fija son dos: vale
        {"titulo": "Sin camiseta", "prendas": ["p6", "p5", "p3"]},           # dos capas y nada debajo: no vale
        {"titulo": "Capas bien", "prendas": ["p6", "p5", "p1", "p3"]},       # con la prenda de arriba: vale
        {"titulo": "Nada", "prendas": ["p77"]},                              # solo la fija: no vale
        "basura",
    ], "aviso": "No tienes zapatos formales."}
    r = looks.limpiar(respuesta, PRENDAS, RELOJES, PRENDAS[3])
    assert [l["titulo"] for l in r["looks"]] == ["Cena", "Solo una", "Capas bien"]
    assert r["looks"][0]["prendas"] == ["d" * 32, "a" * 32, "b" * 32]       # la fija delante, sin repetidas
    assert r["looks"][0]["reloj"] == {"id": "seiko-kinetic", "nombre": "Seiko Kinetic negro", "foto": "a" * 32}
    assert r["looks"][1]["reloj"] is None and r["aviso"] == "No tienes zapatos formales."
    with pytest.raises(ia.IAError):
        looks.limpiar({"looks": [{"prendas": ["p1"]}]}, PRENDAS, RELOJES, None)
    dentro = {"looks": [{"prendas": ["p1", "p2"], "aviso": ""}, {"prendas": ["p1", "p3"], "aviso": "Faltan botas."}]}
    assert looks.limpiar(dentro, PRENDAS, RELOJES, None)["aviso"] == "Faltan botas."


def test_montar_pregunta_solo_texto(claude):
    claude.respuestas = [{"looks": [{"titulo": "Oficina", "prendas": ["p1", "p2", "p3"], "reloj": "r2",
                                     "porque": "Sobrio."}]}]
    r = asyncio.run(looks.montar(PRENDAS, RELOJES, "oficina", None, date(2026, 12, 25)))
    assert r["looks"][0]["reloj"]["id"] == "rolex" and len(r["looks"][0]["prendas"]) == 3
    instruccion, foto = claude.vistas[0]
    assert foto is None and "«oficina»" in instruccion


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    monkeypatch.setattr(main, "DATOS", tmp_path / "datos")
    with TestClient(main.app) as c:
        con_coleccion(c.app.state.armario)
        yield c


def _aprobar(cliente, nombre, categoria):
    r = cliente.post("/api/prendas", files={"foto": ("p.jpg", jpeg(), "image/jpeg")})
    id = r.json()["id"]
    cliente.app.state.armario.cambiar(id, estado="aprobada", ficha={**FICHA, "nombre": nombre,
                                                                     "categoria": categoria})
    return id


def test_api_looks(cliente, monkeypatch):
    preguntas = []

    async def falso(foto, texto):
        preguntas.append(texto)
        return {"looks": [{"titulo": "Cena", "prendas": ["p1", "p2"], "reloj": "r1", "porque": "Va bien."}],
                "aviso": ""}
    monkeypatch.setattr(ia, "_preguntar", falso)
    assert cliente.post("/api/looks", json={"peticion": "cena"}).status_code == 409   # armario vacío
    polo, chino = _aprobar(cliente, "Polo", "arriba"), _aprobar(cliente, "Chino", "abajo")
    assert cliente.post("/api/looks", json={}).status_code == 400
    assert cliente.post("/api/looks", json={"prenda": "f" * 32}).status_code == 400
    r = cliente.post("/api/looks", json={"peticion": "cena un poco formal"})
    assert r.status_code == 202 and r.json()["montando"] and r.json()["peticion"] == "cena un poco formal"
    look = esperar_looks(cliente)["looks"][0]
    assert look["peticion"] == "cena un poco formal" and look["resultado"]["looks"][0]["prendas"] == [polo, chino]
    assert cliente.post("/api/looks", json={"prenda": chino}).status_code == 202
    assert [l["prenda"] for l in esperar_looks(cliente)["looks"]] == [chino, ""]      # lo último, primero
    assert "referencia p2" in preguntas[-1]
    assert cliente.delete(f"/api/looks/{look['id']}").status_code == 204
    assert cliente.delete(f"/api/looks/{look['id']}").status_code == 404
    assert len(cliente.get("/api/looks").json()["looks"]) == 1


def test_api_borrar_un_look_de_su_tanda(cliente):
    polo, chino = _aprobar(cliente, "Polo", "arriba"), _aprobar(cliente, "Chino", "abajo")
    armario = cliente.app.state.armario
    tanda = armario.guardar_look("oficina", "", {"aviso": "", "looks": [
        {"titulo": "Uno", "prendas": [polo, chino]}, {"titulo": "Dos", "prendas": [chino, polo]}]})
    assert cliente.delete(f"/api/looks/{tanda['id']}/5").status_code == 404
    assert cliente.delete(f"/api/looks/{tanda['id']}/0").status_code == 204
    assert [l["titulo"] for l in armario.look(tanda["id"])["resultado"]["looks"]] == ["Dos"]
    assert cliente.delete(f"/api/looks/{tanda['id']}/0").status_code == 204      # era el último: fuera la tanda
    assert armario.look(tanda["id"]) is None


def test_api_looks_con_claude_saturado_o_mal(cliente, monkeypatch):
    _aprobar(cliente, "Polo", "arriba"), _aprobar(cliente, "Chino", "abajo")

    async def saturado(*a, **k):
        raise ia.Saturado("Claude no está disponible ahora mismo.")
    monkeypatch.setattr(ia, "_preguntar", saturado)
    assert cliente.post("/api/looks", json={"peticion": "cena"}).status_code == 202
    assert "Prueba en un minuto" in esperar_looks(cliente)["error"]

    async def nada(*a, **k):
        return {"looks": []}
    monkeypatch.setattr(ia, "_preguntar", nada)
    assert cliente.post("/api/looks", json={"peticion": "cena"}).status_code == 202
    r = esperar_looks(cliente)
    assert "ningún look" in r["error"] and r["looks"] == []


def test_api_looks_de_uno_en_uno(cliente, monkeypatch):
    _aprobar(cliente, "Polo", "arriba"), _aprobar(cliente, "Chino", "abajo")
    from app import main
    monkeypatch.setitem(main._looks, "montando", True)                      # como si hubiera otros en marcha
    assert cliente.post("/api/looks", json={"peticion": "cena"}).status_code == 409


def esperar_looks(cliente):
    for _ in range(100):
        r = cliente.get("/api/looks").json()
        if not r["montando"]:
            return r
        time.sleep(0.05)
    raise AssertionError(r)


def test_foto_de_reloj_solo_con_id_valido(cliente):
    assert cliente.get("/relojes/foto/..%2Fsecreto").status_code == 404
    assert cliente.get("/relojes/foto/xyz").status_code == 404


def test_propio_sin_opinion_y_con_opinion(claude):
    ids = [PRENDAS[0]["id"], PRENDAS[3]["id"], PRENDAS[0]["id"]]
    r = asyncio.run(looks.propio(PRENDAS, RELOJES, "  ", ids, "rolex", False))
    l = r["looks"][0]
    assert l == {"titulo": "Mi conjunto", "prendas": [PRENDAS[0]["id"], PRENDAS[3]["id"]],
                 "reloj": {"id": "rolex", "nombre": "Rolex Oyster", "foto": ""}, "porque": "", "propio": True}
    assert claude.vistas == []
    claude.respuestas = [{"opinion": "Bien, pero el chino iría mejor.", "reloj": "r1"}]
    l = asyncio.run(looks.propio(PRENDAS, RELOJES, "Cena", ids, None, True, date(2026, 12, 25), "- Altura: 1,80"))["looks"][0]
    assert l["porque"] == "Bien, pero el chino iría mejor." and l["reloj"]["id"] == "seiko-kinetic"
    texto = claude.vistas[0][0]
    assert "«Cena»" in texto and "- Polo rojo" in texto and "Chino beige" in texto and "Quién lo lleva" in texto
    assert "r1: Seiko Kinetic" in texto and "Siluetas que casen" in texto
    claude.respuestas = [{"opinion": "Vale.", "reloj": "r2"}]                    # con reloj elegido no lo cambia
    l = asyncio.run(looks.propio(PRENDAS, RELOJES, "Cena", ids, "seiko-kinetic", True))["looks"][0]
    assert l["reloj"]["id"] == "seiko-kinetic" and "Reloj: Seiko Kinetic negro · Seiko Kinetic · Acero" in claude.vistas[-1][0]
    assert "aspecto: Mediano, esfera negra; discreto" in claude.vistas[-1][0]


def test_propio_lo_completa_claude(claude):
    """Con pantalón y calzado, Claude añade la parte de arriba (y lo que sobra o no existe no entra)."""
    vaquero, zapatilla, polo, chino = PRENDAS[3]["id"], PRENDAS[2]["id"], PRENDAS[0]["id"], PRENDAS[1]["id"]
    claude.respuestas = [{"anadir": ["p1", "p2", "p3", "p99", "p1"], "opinion": "Le he puesto el polo rojo.",
                          "reloj": None}]
    l = asyncio.run(looks.propio(PRENDAS, RELOJES, "", [zapatilla, vaquero], None, True))["looks"][0]
    assert l["prendas"] == [polo, vaquero, zapatilla] and l["porque"] == "Le he puesto el polo rojo."
    texto = claude.vistas[-1][0]
    assert "complétalo" in texto and "p1: Polo rojo" in texto and "Vaquero" not in texto.split("Su armario")[1]
    assert chino not in l["prendas"]
    claude.respuestas = [{"anadir": ["p2"], "opinion": "Con el polo, el chino.", "reloj": None}]   # una sola prenda
    l = asyncio.run(looks.propio(PRENDAS, RELOJES, "", [polo], None, True))["looks"][0]
    assert l["prendas"] == [polo, chino]


@pytest.mark.parametrize("ids, reloj", [([], None), (["a" * 32], None), (["a" * 32, "z" * 32], None),
                                        (["z" * 32], None),
                                        (["a" * 32, "b" * 32], "no-existe")])
def test_propio_invalido(ids, reloj):
    with pytest.raises(ValueError):
        asyncio.run(looks.propio(PRENDAS, RELOJES, "", ids, reloj, False))


def test_api_propio(cliente, claude):
    polo, chino = _aprobar(cliente, "Polo", "arriba"), _aprobar(cliente, "Chino", "abajo")
    assert cliente.post("/api/looks/propio", json={"prendas": [polo]}).status_code == 400
    r = cliente.post("/api/looks/propio", json={"titulo": "Domingo", "prendas": [polo, chino], "reloj": "seiko-kinetic"})
    assert r.status_code == 200 and r.json()["peticion"] == "Creado por ti"
    assert r.json()["resultado"]["looks"][0]["titulo"] == "Domingo"
    claude.respuestas = [ia.Saturado("Claude no está disponible ahora mismo.")]
    r = cliente.post("/api/looks/propio", json={"prendas": [polo, chino], "opinar": True})
    assert r.status_code == 503 and "sin opinión" in r.json()["detail"]
    assert len(cliente.get("/api/looks").json()["looks"]) == 1                # sin opinión no se guarda
    assert [x["id"] for x in cliente.get("/api/relojes/ponibles").json()] == ["rolex", "seiko-kinetic"]


def test_api_coleccion_y_ponible(cliente):
    assert [x["nombre"] for x in cliente.get("/api/relojes").json()] == [
        "Cauny de bolsillo", "Poljot de Luxe", "Rolex Oyster", "Seiko Kinetic negro", "Sin revisar"]
    r = cliente.patch("/api/relojes/poljot", json={"ponible": True, "ia": {"resumen": "Listo"}, "id": "otro"})
    assert r.status_code == 200 and r.json()["ponible"] is True and r.json()["id"] == "poljot"
    assert "poljot" in [x["id"] for x in cliente.get("/api/relojes/ponibles").json()]
    assert cliente.patch("/api/relojes/poljot", json={"ponible": "sí"}).status_code == 400
    assert cliente.patch("/api/relojes/poljot", json={"nombre": ""}).status_code == 400
    assert cliente.patch("/api/relojes/nada", json={"ponible": True}).status_code == 404
    assert cliente.patch("/api/relojes/poljot", content=b"no").status_code == 400
    assert cliente.delete("/api/relojes/poljot").status_code == 204
    assert cliente.delete("/api/relojes/poljot").status_code == 404


def test_foto_de_reloj(cliente):
    cliente.app.state.armario.fotos_relojes.joinpath("c" * 32).write_bytes(jpeg())
    r = cliente.get("/relojes/foto/" + "c" * 32)
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"


def test_looks_antiguos_cambian_el_reloj_que_ya_no_esta(cliente, monkeypatch):
    from app import main
    armario = cliente.app.state.armario
    polo, chino = _aprobar(cliente, "Polo", "arriba"), _aprobar(cliente, "Chino", "abajo")
    seiko = {"id": "seiko-kinetic", "nombre": "Seiko Kinetic negro", "foto": "a" * 32}
    rolex = {"id": "rolex", "nombre": "Rolex Oyster", "foto": ""}
    viejo = armario.guardar_look("cena", "", {"looks": [
        {"titulo": "Cena", "prendas": [polo, chino], "reloj": seiko, "porque": "El Seiko le da un aire sobrio."},
        {"titulo": "Otro", "prendas": [polo, chino], "reloj": rolex, "porque": "Con el Rolex."}], "aviso": ""})
    lanzados = []
    monkeypatch.setattr(main, "_en_segundo_plano", lambda c: (lanzados.append(c), c.close()))
    assert cliente.patch("/api/relojes/seiko-kinetic", json={"nombre": "Seiko"}).status_code == 200 and not lanzados
    assert cliente.patch("/api/relojes/seiko-kinetic", json={"ponible": False}).status_code == 200 and len(lanzados) == 1
    preguntas = []

    async def falso(foto, texto):
        preguntas.append(texto)
        return {"looks": [{"n": 1, "reloj": "r9", "porque": "x"}, {"n": 1, "reloj": "r1", "porque": "El Rolex lo sube."}]}
    monkeypatch.setattr(ia, "_preguntar", falso)
    assert cliente.post("/api/looks/cambiar-relojes").json() == {"cambiados": 1}
    texto = preguntas[0]
    assert "«Cena» (antes con Seiko" in texto and "r1: Rolex Oyster" in texto and "Seiko Kinetic negro ·" not in texto
    assert "«Otro»" not in texto   # el del Rolex sigue disponible: no se toca
    look = next(g for g in armario.listar_looks() if g["id"] == viejo["id"])["resultado"]["looks"]
    assert look[0]["reloj"]["id"] == "rolex" and look[0]["porque"] == "El Rolex lo sube." and look[1]["reloj"] == rolex
    assert cliente.post("/api/looks/cambiar-relojes").json() == {"cambiados": 0} and len(preguntas) == 1


def test_los_looks_dicen_cuanto_ha_salido_cada_prenda():
    guardados = [{"resultado": {"looks": [{"prendas": [PRENDAS[0]["id"], PRENDAS[3]["id"]]},
                                          {"prendas": [PRENDAS[0]["id"]]}]}}]
    usadas = looks.usos(guardados)
    assert usadas == {PRENDAS[0]["id"]: 2, PRENDAS[3]["id"]: 1}
    texto = looks.instruccion(PRENDAS, RELOJES, "cena", None, date(2026, 12, 26), usadas=usadas)
    lineas = {l.split(":")[0]: l for l in texto.splitlines() if l[:1] == "p" and ":" in l[:4]}
    assert lineas["p1"].endswith("en 2 de sus últimos looks")
    assert lineas["p2"].endswith("no ha salido en sus últimos looks")
    assert "Varía" in texto


PRODUCTO = {"tienda": "zara", "nombre": "Pantalón cargo", "precio": 35.95, "color": "Oliva",
            "foto": "https://static.zara.net/cargo.jpg", "url": "https://www.zara.com/cargo", "por_que": "Con tu polo."}
FALTAN = [{"que": "Cargo oliva", "por_que": "Urbano.", "productos": [PRODUCTO]},
          {"que": "Blazer marino", "por_que": "Formal.", "productos": [{**PRODUCTO, "nombre": "Blazer"}]}]
NORMAL = {"titulo": "Oficina", "prendas": ["p1", "p2"], "reloj": "r1", "porque": "Sobrio."}


def test_paso_mas_con_el_plan_de_renovacion(claude):
    claude.respuestas = [{"looks": [NORMAL], "paso": {"titulo": "Cargo y polo", "nueva": "N1", "categoria": "abajo",
                                                      "prendas": ["p1", "p2", "p3"], "reloj": "r2",
                                                      "porque": "El cargo te lleva a lo urbano."}}]
    r = asyncio.run(looks.montar(PRENDAS, RELOJES, "oficina", None, date(2026, 12, 25), faltan=FALTAN))
    assert len(claude.vistas) == 1                                   # en la misma pregunta
    assert "n1: Cargo oliva (en la tienda: Pantalón cargo, Oliva)" in claude.vistas[0][0]
    assert '"nueva": "n1"' in claude.vistas[0][0] and '"paso": null' in claude.vistas[0][0]
    paso = r["looks"][-1]
    assert len(r["looks"]) == 2 and paso["titulo"] == "Cargo y polo" and paso["reloj"]["id"] == "rolex"
    # la nueva es de abajo: el chino (de abajo) sale; el polo y la zapatilla se quedan
    assert paso["prendas"] == [PRENDAS[0]["id"], PRENDAS[2]["id"]]
    assert paso["paso"] == {"que": "Cargo oliva", "categoria": "abajo", "producto": PRODUCTO}


@pytest.mark.parametrize("paso", [
    None, "basura", {"nueva": "n9", "categoria": "abajo", "prendas": ["p1"]},          # no existe en el plan
    {"nueva": "n1", "categoria": "sombrero", "prendas": ["p1"]},                        # categoría que no vale
    {"nueva": "n1", "categoria": "abajo", "prendas": ["p2"]},                           # solo le queda la de abajo suya
    {"nueva": "n1", "categoria": "abajo", "prendas": ["p5", "p3"]},                     # sin prenda de arriba
])
def test_paso_mas_que_no_vale_no_sale(claude, paso):
    claude.respuestas = [{"looks": [NORMAL], "paso": paso}]
    r = asyncio.run(looks.montar(PRENDAS, RELOJES, "oficina", None, date(2026, 12, 25), faltan=FALTAN))
    assert len(r["looks"]) == 1 and "paso" not in r["looks"][0]


def test_paso_mas_con_prenda_fija_de_su_categoria_no_sale(claude):
    claude.respuestas = [{"looks": [NORMAL], "paso": {"nueva": "n1", "categoria": "abajo", "prendas": ["p1"]}}]
    r = asyncio.run(looks.montar(PRENDAS, RELOJES, "", PRENDAS[1], date(2026, 12, 25), faltan=FALTAN))
    assert len(r["looks"]) == 1


def test_paso_mas_sin_plan_se_busca_en_las_tiendas(claude, monkeypatch):
    buscadas = []

    async def buscar(consulta, transport=None):
        buscadas.append(consulta)
        return [{**PRODUCTO, "fotos": {"Oliva": "https://static.zara.net/oliva.jpg"}}]
    monkeypatch.setattr(tiendas, "buscar", buscar)
    claude.respuestas = [
        {"looks": [NORMAL], "paso": {"titulo": "Un paso", "nueva": {"que": "Cargo oliva recto", "busqueda": "cargo oliva"},
                                     "categoria": "abajo", "prendas": ["p1", "p3"], "porque": "Más urbano."}},
        {"elecciones": [{"falta": 1, "productos": [{"ref": "c1", "color": "Oliva", "por_que": "Va con tu polo."}]}]}]
    r = asyncio.run(looks.montar(PRENDAS, RELOJES, "oficina", None, date(2026, 12, 25), perfil="- Rumbo: urbano"))
    assert buscadas == ["cargo oliva"]
    assert "acerque al estilo" in claude.vistas[0][0] and '"busqueda"' in claude.vistas[0][0]
    assert "Cargo oliva recto (Más urbano.)" in claude.vistas[1][0] and "- Rumbo: urbano" in claude.vistas[1][0]
    paso = r["looks"][-1]["paso"]
    assert paso["que"] == "Cargo oliva recto" and "busqueda" not in paso
    assert paso["producto"]["foto"] == "https://static.zara.net/oliva.jpg" and "fotos" not in paso["producto"]


@pytest.mark.parametrize("eleccion", [{"elecciones": []}, ia.Saturado("Claude está saturado.")])
def test_paso_mas_sin_plan_y_sin_producto_no_sale(claude, monkeypatch, eleccion):
    async def buscar(consulta, transport=None):
        return [PRODUCTO]
    monkeypatch.setattr(tiendas, "buscar", buscar)
    claude.respuestas = [{"looks": [NORMAL], "paso": {"nueva": {"que": "Cargo"}, "categoria": "abajo",
                                                      "prendas": ["p1"]}}, eleccion]
    r = asyncio.run(looks.montar(PRENDAS, RELOJES, "oficina", None, date(2026, 12, 25)))
    assert len(r["looks"]) == 1 and "paso" not in r["looks"][0]


def test_api_looks_usa_el_plan_de_renovacion(cliente, monkeypatch):
    preguntas = []

    async def falso(foto, texto):
        preguntas.append(texto)
        return {"looks": [{"titulo": "Cena", "prendas": ["p1", "p2"]}],
                "paso": {"titulo": "Con cargo", "nueva": "n1", "categoria": "abajo", "prendas": ["p1"], "porque": "x"}}
    monkeypatch.setattr(ia, "_preguntar", falso)
    _aprobar(cliente, "Polo", "arriba"), _aprobar(cliente, "Chino", "abajo")
    cliente.app.state.armario.poner_ajuste("compras", json.dumps(
        {"faltan": [{"que": "Sin productos", "productos": []}, FALTAN[0]]}))
    assert cliente.post("/api/looks", json={"peticion": "cena"}).status_code == 202
    tanda = esperar_looks(cliente)["looks"][0]["resultado"]["looks"]
    assert "n1: Cargo oliva" in preguntas[0] and "Sin productos" not in preguntas[0]
    assert tanda[-1]["paso"]["producto"]["nombre"] == "Pantalón cargo"
