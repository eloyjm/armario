import asyncio
import io

import pytest
from PIL import Image

from app import fotos, ia, proceso, relojes
from conftest import jpeg, openai

IDENTIFICADO = {
    "nombre": "Omega dorado", "marca": "Omega", "modelo": "Seamaster De Ville", "tipo": "pulsera",
    "movimiento": "automatico", "anio": "años 60", "material": "Chapado en oro", "categoria": "vestir",
    "interes": "alto", "estado": "raro", "destino": "coleccion", "resumen": "Un clásico.", "valor_min": "300",
    "valor_max": 500.4, "coste_min": -5, "tareas": ["Revisión completa", ""], "alertas": ["No pulir"],
    "confianza": "media", "textos": ["OMEGA", "AUTOMATIC"], "descripcion_en": "Gold round case, champagne dial.",
    "aspecto": "Pequeño y dorado, esfera champán; elegante y discreto.",
}


def correr(armario, o=None):
    return asyncio.run(proceso.procesar_una(armario, "o", o or openai()))


def test_limpiar_reloj():
    f = ia._limpiar_reloj(IDENTIFICADO)
    assert f["nombre"] == "Omega dorado" and f["estado"] == "sin_revisar" and f["destino"] == "coleccion"
    assert f["ia"]["valor_min"] == 300 and f["ia"]["valor_max"] == 500 and f["ia"]["coste_min"] is None
    assert f["tareas"] == [{"t": "Revisión completa", "hecho": False}] and f["ia"]["alertas"] == ["No pulir"]
    assert ia._limpiar_reloj({})["nombre"] == "Reloj sin nombre"


def test_alta_de_un_reloj_nuevo(armario, claude):
    id = armario.crear_reloj([fotos.normalizar(jpeg(60, 40)), fotos.normalizar(jpeg(50, 50, "blue"))], nota="Del abuelo")
    r = armario.reloj(id)
    assert r["alta"] == "en_cola" and len(r["fotos"]) == 2 and r["original"] == r["fotos"][0] and r["ponible"] is False
    assert armario.recuento()["relojes_en_proceso"] == 1
    claude.respuestas = [{"rotacion": 90}, {"rotacion": 0}, IDENTIFICADO]
    vistas_o = []
    assert correr(armario, openai(vistas_o)) == "hecha"
    # Un giro por foto (con la instrucción del reloj) y la identificación con las dos fotos ya derechas
    assert "las 12 arriba" in claude.vistas[0][0]
    instruccion, fotos_ = claude.vistas[2]
    assert "relojero tasador" in instruccion and [Image.open(io.BytesIO(f)).size for f in fotos_] == [(40, 60), (50, 50)]
    r = armario.reloj(id)
    assert r["alta"] == "pendiente" and r["nombre"] == "Omega dorado" and r["notas"] == "Del abuelo"
    assert r["ia"]["resumen"] == "Un clásico." and r["ia"]["fecha"] and r["rotacion"] == 90
    assert r["aspecto"].startswith("Pequeño y dorado")              # para elegirlo en los looks sin ver la foto
    assert (armario.fotos_relojes / r["catalogo"]).is_file()
    prompt = vistas_o[0].content
    assert b"front view of the watch" in prompt and b"1024x1024" in prompt and b"Gold round case" in prompt
    assert armario.recuento()["relojes_pendientes"] == 1
    assert relojes.para_looks(armario) == []                       # pendiente: aún no entra en los looks
    relojes.aprobar(armario, id)
    armario.cambiar_reloj(id, ponible=True)
    assert [x["foto"] for x in relojes.para_looks(armario)] == [r["catalogo"]]   # con su foto de catálogo
    assert correr(armario) == "nada"


def test_foto_de_catalogo_de_uno_de_pelucos(armario, claude):
    original = armario.foto_reloj(fotos.normalizar(jpeg(60, 40)))
    armario.poner_reloj("seiko", {"alta": "aprobado", "nombre": "Seiko", "fotos": [original], "original": original,
                                  "ia": {"resumen": "Mío"}, "tareas": [{"t": "Pila", "hecho": True}]})
    armario.poner_reloj("rado", {"alta": "aprobado", "nombre": "Rado", "fotos": [original], "catalogo": "c" * 32})
    assert relojes.pedir_todas(armario) == 1                       # el Rado ya la tiene
    claude.respuestas = [{"rotacion": 0}, IDENTIFICADO]
    assert correr(armario) == "hecha"
    r = armario.reloj("seiko")
    # La ficha no se toca: solo se apunta lo que hace falta para la imagen
    assert r["nombre"] == "Seiko" and r["ia"] == {"resumen": "Mío"} and r["tareas"] == [{"t": "Pila", "hecho": True}]
    assert r["foto"] == "" and r["descripcion_en"] and r["catalogo"] and r["aspecto"].startswith("Pequeño y dorado")
    primera = r["catalogo"]
    relojes.pedir_foto(armario, "seiko", "más de frente")
    with pytest.raises(ValueError):
        relojes.pedir_foto(armario, "seiko")
    vistas_o = []
    assert correr(armario, openai(vistas_o)) == "hecha"
    assert len(claude.vistas) == 2                                  # ya tenía la descripción: no se pregunta otra vez
    assert b"m\xc3\xa1s de frente" in vistas_o[0].content
    nueva = armario.reloj("seiko")["catalogo"]
    assert nueva != primera and not (armario.fotos_relojes / primera).exists()


def test_a_uno_con_descripcion_sin_aspecto_se_le_saca_el_aspecto(armario, claude):
    original = armario.foto_reloj(fotos.normalizar(jpeg(60, 40)))
    armario.poner_reloj("citizen", {"alta": "aprobado", "nombre": "Citizen", "fotos": [original], "original": original,
                                    "descripcion_en": "Titanium chronograph."})
    relojes.pedir_foto(armario, "citizen")
    claude.respuestas = [{"aspecto": "Cronógrafo grande; llamativo."}]
    assert correr(armario) == "hecha"
    assert armario.reloj("citizen")["aspecto"] == "Cronógrafo grande; llamativo."
    assert len(claude.vistas) == 1 and "combinarlo con ropa" in claude.vistas[0][0]


def test_errores_de_la_cola_de_relojes(armario, claude):
    id = armario.crear_reloj([fotos.normalizar(jpeg())])
    claude.respuestas = [ia.Saturado("Ocupado")]
    assert correr(armario) == "saturado" and armario.reloj(id)["alta"] == "en_cola"
    claude.respuestas = [{"rotacion": 0}, IDENTIFICADO]
    assert correr(armario, openai(codigo=400, error={"code": "moderation_blocked"})) == "error"
    r = armario.reloj(id)
    assert r["alta"] == "error" and "filtro" in r["error"]
    relojes.reintentar(armario, id)
    assert armario.reloj(id)["alta"] == "en_cola"
    with pytest.raises(ValueError):
        relojes.reintentar(armario, id)


def test_la_cola_vuelve_a_empezar_lo_que_quedo_a_medias(tmp_path):
    from app.datos import Armario
    a = Armario(tmp_path)
    a.poner_reloj("x", {"alta": "procesando", "nombre": "X"})
    a.poner_reloj("y", {"alta": "aprobado", "foto": "procesando", "nombre": "Y"})
    b = Armario(tmp_path)
    assert b.reloj("x")["alta"] == "en_cola" and b.reloj("y")["foto"] == "en_cola"


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    monkeypatch.setattr(main, "DATOS", tmp_path / "datos")
    with TestClient(main.app) as c:
        yield c


def test_api_alta_revision_y_fotos(cliente):
    assert cliente.post("/api/relojes", files=[]).status_code in (400, 422)
    r = cliente.post("/api/relojes", files=[("fotos", ("a.jpg", jpeg(), "image/jpeg")), ("fotos", ("b.jpg", jpeg(), "image/jpeg"))],
                     data={"nota": "Del abuelo", "origen": "jarvis"})
    assert r.status_code == 201
    id = r.json()["id"]
    a = cliente.app.state.armario
    assert a.reloj(id)["origen"] == "jarvis" and len(a.reloj(id)["fotos"]) == 2
    assert cliente.post("/api/relojes", files=[("fotos", ("a.jpg", b"no", "image/jpeg"))]).status_code == 400
    assert cliente.post(f"/api/relojes/{id}/aprobar").status_code == 404          # aún en cola
    assert cliente.patch(f"/api/relojes/{id}", json={"alta": "aprobado", "nombre": "Mío"}).json()["alta"] == "en_cola"
    a.cambiar_reloj(id, alta="pendiente")
    assert cliente.post(f"/api/relojes/{id}/foto", json={"indicacion": "sin reflejos"}).json()["foto"] == "en_cola"
    assert cliente.post(f"/api/relojes/{id}/foto").status_code == 409
    assert cliente.post(f"/api/relojes/{id}/aprobar").json()["alta"] == "aprobado"
    assert cliente.post("/api/relojes/fotos-catalogo").json() == {"en_cola": 0}   # ya tiene la suya en cola
    estado = cliente.get("/api/estado").json()
    assert estado["relojes_en_proceso"] == 1 and estado["relojes_pendientes"] == 0
    fotos_ = a.reloj(id)["fotos"]
    assert cliente.delete(f"/api/relojes/{id}").status_code == 204
    assert not any((a.fotos_relojes / f).exists() for f in fotos_)                # se borran sus fotos


def test_los_de_bolsillo_sin_correa():
    texto = ia.instrucciones({"categoria": "reloj", "tipo": "bolsillo", "descripcion_en": "Gold pocket watch."})
    assert "pocket watch" in texto and "do not add one" in texto and "out of the top and bottom" not in texto
    assert "out of the top and bottom" in ia.instrucciones({"categoria": "reloj", "tipo": "pulsera"})
