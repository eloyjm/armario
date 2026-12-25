import asyncio
import base64
import json

import httpx
import pytest

from app import ia
from conftest import FICHA_GEMINI, gemini, jpeg, openai


def test_girar_y_describir_por_separado():
    assert asyncio.run(ia.girar(b"foto", "c", transport=gemini(ficha={"rotacion": 270}))) == 270
    assert asyncio.run(ia.girar(b"foto", "c", transport=gemini(ficha={"rotacion": 45}))) == 0
    vistas = []
    ficha = asyncio.run(ia.describir(b"foto", "clave-g", transport=gemini(vistas)))
    assert ficha == {k: v for k, v in FICHA_GEMINI.items() if k != "rotacion"}
    assert "ya está derecha" in json.loads(vistas[0].content)["contents"][0]["parts"][1]["text"]
    req = vistas[0]
    assert ia.MODELO_FICHA in str(req.url) and req.headers["x-goog-api-key"] == "clave-g"
    cuerpo = json.loads(req.content)
    assert cuerpo["contents"][0]["parts"][0]["inline_data"]["data"] == base64.b64encode(b"foto").decode()
    assert cuerpo["generationConfig"]["responseMimeType"] == "application/json"


def _modelos(vistas):
    return [v.url.path.split("/")[-1].split(":")[0] for v in vistas]


def test_describir_con_el_principal_saturado_usa_las_reservas_en_orden():
    vistas = []
    asyncio.run(ia.describir(b"foto", "c", transport=gemini(vistas, codigos=[503])))
    assert _modelos(vistas) == [ia.MODELO_FICHA, ia.MODELOS_RESERVA[0]]
    vistas = []
    asyncio.run(ia.describir(b"foto", "c", transport=gemini(vistas, codigos=[429, 503])))
    assert _modelos(vistas) == [ia.MODELO_FICHA, *ia.MODELOS_RESERVA]


def test_todos_saturados_es_saturado():
    vistas = []
    with pytest.raises(ia.Saturado):
        asyncio.run(ia.describir(b"foto", "c", transport=gemini(vistas, codigos=[503, 429, 503])))
    assert len(vistas) == 1 + len(ia.MODELOS_RESERVA)


def test_la_ficha_se_limpia():
    raro = {"proporcion": "mucho", "tipo": "toga", "categoria": "cabeza", "formalidad": "9", "abrigo": None,
            "temporada": "siempre", "textos": ["  ", "ABC"], "colores_secundarios": "rojo"}
    f = asyncio.run(ia.describir(b"x", "c", transport=gemini(ficha=raro)))
    assert (f["proporcion"], f["tipo"], f["categoria"], f["formalidad"], f["abrigo"], f["temporada"]) == \
           (None, "otro", "arriba", 5, 2, "todo el año")
    assert f["textos"] == ["ABC"] and f["colores_secundarios"] == [] and f["nombre"] == "Prenda sin nombre"


def test_describir_acepta_json_entre_comillas_de_codigo():
    def manejar(req):
        texto = "```json\n" + json.dumps(FICHA_GEMINI) + "\n```"
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": texto}]}}]})
    assert asyncio.run(ia.describir(b"x", "c", transport=httpx.MockTransport(manejar)))["nombre"] == FICHA_GEMINI["nombre"]


@pytest.mark.parametrize("respuesta, error", [
    (httpx.Response(403, json={}), ia.IAError),
    (httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "no es json"}]}}]}), ia.IAError),
    (httpx.Response(503, json={}), ia.Saturado),          # principal y reserva saturados
])
def test_errores_de_gemini(respuesta, error):
    with pytest.raises(error):
        asyncio.run(ia.describir(b"x", "c", transport=httpx.MockTransport(lambda req: respuesta)))


def test_sin_clave_de_gemini():
    with pytest.raises(ia.IAError, match="ARMARIO_GEMINI_CLAVE"):
        asyncio.run(ia.describir(b"x", ""))


def test_instrucciones_de_la_imagen():
    t = ia.instrucciones(FICHA_GEMINI)
    assert "ironed" in t and FICHA_GEMINI["descripcion_en"] in t and '"1996 CHAMPIONS"' in t
    assert "Correction" not in t and "1.2 times as wide" in t and "cropped boxy" in t
    assert "times as wide" not in ia.instrucciones({**FICHA_GEMINI, "proporcion": None})
    t = ia.instrucciones({**FICHA_GEMINI, "categoria": "calzado", "textos": []}, "las suelas son blancas")
    assert "ironed" not in t and "Copy these texts" not in t
    assert t.endswith("apply it: las suelas son blancas")
    assert ia.tamano({"categoria": "calzado"}) == "1024x1024" and ia.tamano(FICHA_GEMINI) == "1024x1536"


def test_planchar_manda_foto_e_instrucciones():
    vistas = []
    png, uso = asyncio.run(ia.planchar(jpeg(), FICHA_GEMINI, "clave-o", "más larga", transport=openai(vistas)))
    assert png.startswith(b"\x89PNG") and uso == {"total_tokens": 3100}
    req = vistas[0]
    assert req.headers["authorization"] == "Bearer clave-o" and str(req.url) == ia.URL_OPENAI
    cuerpo = req.content.decode("latin-1")
    for trozo in ('name="model"', ia.MODELO_IMAGEN, "1024x1536", "medium", "más larga".encode().decode("latin-1"),
                  'filename="prenda.jpg"'):
        assert trozo in cuerpo


@pytest.mark.parametrize("codigo, error, clase, texto", [
    (401, {"code": "invalid_api_key"}, ia.SinSaldo, "rechaza la clave"),
    (429, {"code": "insufficient_quota"}, ia.SinSaldo, "saldo"),
    (429, {"code": "rate_limit_exceeded"}, ia.Saturado, "no está disponible"),
    (400, {"code": "moderation_blocked"}, ia.IAError, "filtro"),
    (400, {"code": "invalid_value", "message": "mal"}, ia.IAError, r"error \(400\): mal"),
])
def test_errores_de_openai(codigo, error, clase, texto):
    with pytest.raises(clase, match=texto):
        asyncio.run(ia.planchar(jpeg(), FICHA_GEMINI, "c", transport=openai(codigo=codigo, error=error)))


def test_sin_clave_de_openai():
    with pytest.raises(ia.SinSaldo, match="ARMARIO_OPENAI_CLAVE"):
        asyncio.run(ia.planchar(jpeg(), FICHA_GEMINI, ""))
