import base64
import io
import json
import os

os.environ["ARMARIO_COLA"] = "0"   # sin la cola de fondo: los tests la llaman a mano

import httpx
import pytest
from PIL import Image

FICHA_GEMINI = {
    "rotacion": 90, "proporcion": 1.2, "nombre": "Polo rojo Brave Soul", "tipo": "polo", "categoria": "arriba",
    "color_principal": "rojo", "colores_secundarios": ["negro", "blanco"], "estampado": "letras", "tejido": "piqué",
    "corte": "corto y holgado", "formalidad": 2, "abrigo": 2, "temporada": "verano",
    "textos": ["BRAVE", "SOUL", "1996 CHAMPIONS"],
    "descripcion_en": "Cropped boxy red polo; black diagonal band from the viewer's left shoulder to the right hem.",
}


def jpeg(ancho=60, alto=40, color="red", fmt="JPEG") -> bytes:
    salida = io.BytesIO()
    Image.new("RGB", (ancho, alto), color).save(salida, fmt)
    return salida.getvalue()


def png_catalogo() -> bytes:
    return jpeg(32, 48, "white", "PNG")


def gemini(vistas=None, ficha=None, codigos=()):
    """MockTransport de Gemini: responde los `codigos` dados en orden y después la ficha."""
    cola = list(codigos)

    def manejar(req):
        if vistas is not None:
            vistas.append(req)
        if cola:
            return httpx.Response(cola.pop(0), json={"error": {}})
        texto = json.dumps(FICHA_GEMINI if ficha is None else ficha)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": texto}]}}]})
    return httpx.MockTransport(manejar)


def openai(vistas=None, codigo=200, error=None):
    def manejar(req):
        if vistas is not None:
            vistas.append(req)
        if codigo != 200:
            return httpx.Response(codigo, json={"error": error or {}})
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(png_catalogo()).decode()}],
                                         "usage": {"total_tokens": 3100}})
    return httpx.MockTransport(manejar)


@pytest.fixture
def armario(tmp_path):
    from app.datos import Armario
    return Armario(tmp_path / "datos")
