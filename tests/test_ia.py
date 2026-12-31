import asyncio
import base64
import json

import httpx
import pytest

from app import ia
from conftest import FICHA, jpeg, openai


def test_girar_y_describir_por_separado(claude):
    claude.respuestas = [{"rotacion": 270}, {"rotacion": 45}]
    assert asyncio.run(ia.girar(b"foto")) == 270
    assert asyncio.run(ia.girar(b"foto")) == 0
    ficha = asyncio.run(ia.describir(b"foto"))
    assert ficha == {k: v for k, v in FICHA.items() if k != "rotacion"}
    instruccion, foto = claude.vistas[-1]
    assert "ya está derecha" in instruccion and foto == b"foto"


def test_la_ficha_se_limpia(claude):
    claude.respuestas = [{"proporcion": "mucho", "tipo": "toga", "categoria": "cabeza", "formalidad": "9",
                          "abrigo": None, "temporada": "siempre", "textos": ["  ", "ABC"], "colores_secundarios": "rojo"}]
    f = asyncio.run(ia.describir(b"x"))
    assert (f["proporcion"], f["tipo"], f["categoria"], f["formalidad"], f["abrigo"], f["temporada"]) == \
           (None, "otro", "arriba", 5, 2, "todo el año")
    assert f["textos"] == ["ABC"] and f["colores_secundarios"] == [] and f["nombre"] == "Prenda sin nombre"


def test_describir_acepta_json_con_cosas_alrededor(claude):
    claude.respuestas = ["```json\n" + json.dumps(FICHA) + "\n```", "Aquí tienes la ficha:\n" + json.dumps(FICHA)]
    assert asyncio.run(ia.describir(b"x"))["nombre"] == FICHA["nombre"]
    assert asyncio.run(ia.describir(b"x"))["nombre"] == FICHA["nombre"]


@pytest.mark.parametrize("respuesta, error", [
    ("no es json", ia.IAError),
    ("[1, 2]", ia.IAError),
    (ia.Saturado("Claude no está disponible ahora mismo."), ia.Saturado),
])
def test_errores_de_claude(claude, respuesta, error):
    claude.respuestas = [respuesta]
    with pytest.raises(error):
        asyncio.run(ia.describir(b"x"))


def test_instrucciones_de_la_imagen():
    t = ia.instrucciones(FICHA)
    assert "ironed" in t and FICHA["descripcion_en"] in t and '"1996 CHAMPIONS"' in t
    assert "Correction" not in t and "1.2 times as wide" in t and "cropped boxy" in t
    assert "times as wide" not in ia.instrucciones({**FICHA, "proporcion": None})
    t = ia.instrucciones({**FICHA, "categoria": "calzado", "textos": []}, "las suelas son blancas")
    assert "ironed" not in t and "Copy these texts" not in t
    assert t.endswith("apply it: las suelas son blancas")
    assert ia.tamano({"categoria": "calzado"}) == "1024x1024" and ia.tamano(FICHA) == "1024x1536"


def test_planchar_manda_foto_e_instrucciones():
    vistas = []
    png, uso = asyncio.run(ia.planchar(jpeg(), FICHA, "clave-o", "más larga", transport=openai(vistas)))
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
        asyncio.run(ia.planchar(jpeg(), FICHA, "c", transport=openai(codigo=codigo, error=error)))


def test_sin_clave_de_openai():
    with pytest.raises(ia.SinSaldo, match="ARMARIO_OPENAI_CLAVE"):
        asyncio.run(ia.planchar(jpeg(), FICHA, ""))


def test_el_corte_no_se_queda_a_medias():
    largo = "recto y clásico: el cuerpo es ligeramente más largo que ancho, con mangas cortas que llegan a medio brazo y bajo acanalado"
    corte = ia._limpiar_ficha({"corte": largo})["corte"]
    assert len(corte) <= 120 and largo.startswith(corte) and corte.endswith("ancho")
    assert ia._limpiar_ficha({"corte": "  recto   y slim "})["corte"] == "recto y slim"
