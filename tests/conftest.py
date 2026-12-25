import base64
import io
import json
import os

os.environ["ARMARIO_COLA"] = "0"   # sin la cola de fondo: los tests la llaman a mano

import httpx
import pytest
from PIL import Image

FICHA = {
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


class ClaudeFalso:
    """Ocupa el sitio de claude.preguntar: apunta cada pregunta (instrucción, foto) y contesta lo que haya en
    `respuestas` (un dict, un texto o una excepción), y después la ficha."""
    def __init__(self):
        self.vistas, self.respuestas = [], []

    async def __call__(self, instruccion, foto=None):
        self.vistas.append((instruccion, foto))
        r = self.respuestas.pop(0) if self.respuestas else FICHA
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, str) else json.dumps(r)


@pytest.fixture(autouse=True)
def claude(monkeypatch):
    """Ningún test habla con Claude de verdad."""
    from app import claude as modulo
    falso = ClaudeFalso()
    monkeypatch.setattr(modulo, "preguntar", falso)
    return falso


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
