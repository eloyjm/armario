"""El perfil de quien lleva la ropa: lo que cuenta Eloy de sí mismo y lo que Claude saca de sus fotos.

Va en cada petición de looks, para que Claude elija también por estilo, colores que le favorecen y cortes que le
sientan bien. Las fotos (cara y cuerpo entero) no se guardan: Claude las mira una vez, devuelve una descripción en
texto y esa descripción, que se puede corregir, es lo que queda en el perfil. Todo son textos cortos; se guarda como
JSON en `ajustes` (clave «perfil»).
"""
import json

from . import ia
from .datos import Armario

# (clave, etiqueta, ayuda, grupo): «tu» lo rellena Eloy; «cara» y «cuerpo», Claude a partir de la foto
CAMPOS = [
    ("altura", "Altura", "p. ej. 1,80 m", "tu"),
    ("complexion", "Complexión", "delgado, atlético, ancho de hombros…", "tu"),
    ("tallas", "Tallas", "arriba M, pantalón 42, pie 43", "tu"),
    ("estilo", "Tu estilo", "urbano oversize, clásico, minimalista…", "tu"),
    ("colores_gustan", "Colores que te gustan", "", "tu"),
    ("colores_evitas", "Colores que no te pones", "", "tu"),
    ("nunca", "Lo que nunca te pondrías", "p. ej. pitillos, camisas estampadas", "tu"),
    ("ocasiones", "Para qué te vistes normalmente", "oficina, fines de semana, cenas…", "tu"),
    ("presupuesto", "Lo que pagas como mucho", "camisetas 25 €, jerséis 50 €, chaquetas 80 €…", "tu"),
    ("piel", "Piel", "tono y subtono", "cara"),
    ("rasgos", "Pelo, ojos y contraste", "", "cara"),
    ("colores_favorecen", "Colores que te favorecen", "", "cara"),
    ("colores_menos", "Colores que te favorecen menos", "", "cara"),
    ("cuerpo", "Proporciones", "", "cuerpo"),
    ("cortes", "Cortes que te sientan bien", "", "cuerpo"),
    ("rumbo", "Hacia dónde quieres ir", "", "estilo"),
    ("reglas", "Reglas de estilo que sigue", "una por línea", "reglas"),
]
CLAVES = [c[0] for c in CAMPOS]
MAX = 300
MAX_CAMPO = {"rumbo": 800,     # lo escribe Claude al acabar «Encuentra tu estilo»
             "reglas": 2000}   # de color y proporción, sacadas de vídeos de moda; una por línea

INSTRUCCION_CARA = """\
Eres un asesor de imagen. Esta es una foto de la cara de la persona que lleva el armario. Mira solo lo que se ve \
(sin juzgar el físico ni su atractivo) y devuelve SOLO este JSON, con frases cortas en español:
{"piel": "tono de piel y subtono (cálido, frío o neutro), y por qué lo ves así",
 "rasgos": "color de pelo, barba si hay, color de ojos y nivel de contraste entre piel, pelo y ojos (bajo, medio, alto)",
 "colores_favorecen": "6 a 10 colores de ropa concretos que le favorecen por su colorimetría (p. ej. azul marino, \
verde botella, blanco roto…)",
 "colores_menos": "colores que le favorecen menos cerca de la cara",
 "aviso": "si la luz, un filtro o la foto no dejan ver bien el tono, dilo; si no, \"\""}\
"""

INSTRUCCION_CUERPO = """\
Eres un asesor de imagen. Esta es una foto de cuerpo entero de la persona que lleva el armario. Mira solo lo que se \
ve (sin juzgar el físico ni su atractivo; la ropa que lleva puesta no importa) y devuelve SOLO este JSON, con frases \
cortas en español:
{"cuerpo": "proporciones: hombros frente a cadera, largo de piernas frente a torso, complexión general",
 "cortes": "cortes y siluetas de ropa que le sientan bien por esas proporciones (p. ej. pantalón recto o \
ligeramente ancho, camisetas de hombro caído…) y cuáles menos",
 "aviso": "si la foto no deja ver bien el cuerpo (postura, ángulo, ropa muy holgada), dilo; si no, \"\""}\
"""
INSTRUCCIONES = {"cara": INSTRUCCION_CARA, "cuerpo": INSTRUCCION_CUERPO}


def leer(armario: Armario) -> dict:
    try:
        datos = json.loads(armario.ajuste("perfil", "{}"))
    except ValueError:
        datos = {}
    return limpiar(datos if isinstance(datos, dict) else {})


def limpiar(datos: dict) -> dict:
    """Solo las claves conocidas, como texto corto. Las reglas, una por línea y sin líneas vacías."""
    limpio = {k: str(datos.get(k) or "").strip() for k in CLAVES}
    limpio["reglas"] = "\n".join(l.strip() for l in limpio["reglas"].splitlines() if l.strip())
    return {k: v[:MAX_CAMPO.get(k, MAX)] for k, v in limpio.items()}


def guardar(armario: Armario, datos: dict) -> dict:
    perfil = limpiar(datos)
    armario.poner_ajuste("perfil", json.dumps(perfil, ensure_ascii=False))
    return perfil


async def analizar(foto: bytes, tipo: str) -> tuple[dict, str]:
    """Lo que Claude ve en la foto (`tipo`: cara o cuerpo): los campos de ese grupo y un aviso si la foto no sirve
    del todo."""
    respuesta = await ia._preguntar(foto, INSTRUCCIONES[tipo])
    campos = {k: str(respuesta.get(k) or "").strip()[:MAX] for k, *_, grupo in CAMPOS if grupo == tipo}
    if not any(campos.values()):
        raise ia.IAError("Claude no ha sabido describir esa foto. Prueba con otra, con luz natural.")
    return campos, str(respuesta.get("aviso") or "").strip()[:MAX]


def texto(perfil: dict) -> str:
    """El perfil para la petición de looks: una línea por campo relleno (las reglas, cada una en la suya); vacío si
    no hay nada."""
    lineas = []
    for k, etiqueta, *_ in CAMPOS:
        if not perfil.get(k):
            continue
        if k == "reglas":
            lineas += [f"- {etiqueta}:"] + [f"  · {r}" for r in perfil[k].splitlines()]
        else:
            lineas.append(f"- {etiqueta}: {perfil[k]}")
    return "\n".join(lineas)
