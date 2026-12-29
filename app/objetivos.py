"""«Quiero este look»: Eloy enseña un look que le gusta (fotos, capturas de un reel o lo que cuenta Jarvis de un reel)
y Claude le dice cómo hacerlo con su ropa, qué le falta y dónde comprarlo.

Claude descompone el look en sus piezas y, de cada una, qué prenda suya hace ese papel (igual o parecida, y en qué
cambia) o, si no tiene ninguna, cómo buscarla; lo que falta y lo parecido se buscan en las cuatro tiendas y Claude elige (lo mismo que
el plan de renovación: compras.poner_productos). Se queda guardado como «look objetivo»: al comprar lo que falta se
vuelve a mirar con el armario de ese momento y sale completo.

Las fotos se guardan en `datos/objetivos/`. El estado va en el ajuste «objetivos», lo último primero:
[{"id", "creado", "origen": "web|jarvis", "fuente": "enlace del reel o vacío", "descripcion": "lo que contó Eloy o
  Jarvis", "fotos": [ids], "estado": "analizando|listo|error", "error",
  "resultado": {"fecha", "titulo", "claves", "como", "encaje": "va|neutra|aleja", "encaje_por_que",
                "piezas": [{"pieza", "tiene": [ids], "parecido": "igual|parecida", "diferencia", "busqueda",
                            "productos"}]}}]
"""
import json
import re
import secrets
from datetime import date, datetime, timezone
from pathlib import Path

from . import compras, fotos, ia, looks
from .datos import Armario, ahora

ID = re.compile(r"^[0-9a-f]{32}$")
MAX_OBJETIVOS = 30
MAX_FOTOS = 4
MAX_PIEZAS = 8
MAX_DESCRIPCION = 3000
ORIGENES = ("web", "jarvis")
PARECIDOS = ("igual", "parecida")

INSTRUCCION = """\
Eres un estilista personal. A este hombre le gusta un look y quiere hacerlo con su ropa.
{fotos}{descripcion}
Su armario:
{prendas}
Hoy es {hoy} ({temporada}).
{perfil}
Háblale de tú, con sinceridad. Si hay varios looks, quédate con el principal (o con el que diga la descripción).
1. Descompón el look en sus piezas (de 3 a {max_piezas}: las prendas, el calzado y los complementos que cuentan) y di \
en una o dos frases qué lo hace funcionar (colores, volúmenes, texturas).
2. De cada pieza, qué prenda suya hace ese papel («tiene»: una o dos referencias, la mejor primero) y si es igual \
(«igual») o se parece pero cambia algo («parecida», y di qué cambia en «diferencia»). Si no tiene nada que valga, \
«tiene» vacío. Sé exigente: si lo suyo cambia mucho el efecto (otra prenda, otro cuello, otra manga, otro \
tejido que se nota), no vale. En las que le faltan y en las parecidas, una búsqueda corta para comprar la del look.
3. Cómo hacerlo hoy con lo que tiene, nombrando sus prendas, y si el look va con el estilo hacia el que quiere ir.

Devuelve SOLO este JSON:
{{"titulo": "de 2 a 6 palabras (p. ej. «Total black con textura»)",
 "claves": "una o dos frases: qué hace que funcione",
 "piezas": [{{"pieza": "la pieza del look (p. ej. «Pantalón de pinzas marrón»)", "tiene": ["p3"], \
"parecido": "igual|parecida", "diferencia": "una frase corta (vacía si es igual o le falta)", \
"busqueda": "2 o 3 palabras para buscar la del look en Zara, Pull&Bear, Bershka y H&M (vacía si la tiene igual)"}}],
 "como": "una o dos frases: cómo hacerlo con su ropa (y qué cambiar si le falta algo)",
 "encaje": "va|neutra|aleja", "encaje_por_que": "una frase: si le acerca o le aleja del estilo al que quiere ir"}}
En los textos, nombra sus prendas por lo que son, nunca por la referencia (p1…).\
"""
FOTOS = "Las fotos son el look (capturas de un vídeo o fotos sueltas).\n"
SIN_FOTOS = "No hay fotos: solo la descripción.\n"
DESCRIPCION = "Lo que se sabe del look:\n{}\n"


def carpeta(armario: Armario) -> Path:
    c = armario.carpeta / "objetivos"
    c.mkdir(exist_ok=True)
    return c


def leer(armario: Armario) -> list[dict]:
    try:
        datos = json.loads(armario.ajuste("objetivos", "[]"))
    except ValueError:
        return []
    return datos if isinstance(datos, list) else []


def guardar(armario: Armario, objetivos: list[dict]) -> None:
    armario.poner_ajuste("objetivos", json.dumps(objetivos, ensure_ascii=False))


def obtener(armario: Armario, id: str) -> dict | None:
    return next((o for o in leer(armario) if o["id"] == id), None)


def _cambiar(armario: Armario, id: str, **campos) -> dict | None:
    objetivos = leer(armario)
    o = next((o for o in objetivos if o["id"] == id), None)
    if o:
        o.update(campos)
        guardar(armario, objetivos)
    return o


def crear(armario: Armario, imagenes: list[bytes], descripcion: str = "", fuente: str = "",
          origen: str = "web") -> dict:
    """Guarda el look (las fotos, ya normalizadas en JPEG) para analizarlo; ValueError si no hay nada que mirar.
    Si pasa de MAX_OBJETIVOS, se borra el más viejo."""
    descripcion = str(descripcion or "").strip()[:MAX_DESCRIPCION]
    if not imagenes and not descripcion:
        raise ValueError("Sube una foto del look o cuenta cómo es")
    if len(imagenes) > MAX_FOTOS:
        raise ValueError(f"Como mucho {MAX_FOTOS} fotos por look")
    ids = []
    for img in imagenes:
        ids.append(secrets.token_hex(16))
        (carpeta(armario) / f"{ids[-1]}.jpg").write_bytes(img)
    o = {"id": secrets.token_hex(16), "creado": ahora(), "origen": origen if origen in ORIGENES else "web",
         "fuente": str(fuente or "").strip()[:500], "descripcion": descripcion, "fotos": ids,
         "estado": "analizando", "error": "", "resultado": None}
    objetivos = [o] + leer(armario)
    for viejo in objetivos[MAX_OBJETIVOS:]:
        _borrar_fotos(armario, viejo)
    guardar(armario, objetivos[:MAX_OBJETIVOS])
    return o


def empezar(armario: Armario, id: str) -> dict:
    """Lo deja listo para volver a analizarlo (con el armario de ahora). KeyError si no existe; ValueError si ya se
    está analizando."""
    o = obtener(armario, id)
    if not o:
        raise KeyError(id)
    if o["estado"] == "analizando":
        raise ValueError("Ya se está mirando")
    return _cambiar(armario, id, estado="analizando", error="")


def _piezas(respuesta: dict, prendas: list[dict]) -> list[dict]:
    por_ref = compras._refs(prendas)
    piezas = []
    for p in respuesta.get("piezas") or []:
        if not isinstance(p, dict) or not str(p.get("pieza") or "").strip():
            continue
        tiene = compras._ids(p.get("tiene"), por_ref)[:2]
        nombre = str(p["pieza"]).strip()[:80]
        parecido = (p.get("parecido") if p.get("parecido") in PARECIDOS else "igual") if tiene else ""
        # Lo que le falta y lo que solo tiene parecido se busca en las tiendas (la parecida, para que quede igual)
        busqueda = "" if parecido == "igual" else " ".join(str(p.get("busqueda") or nombre).split()[:4])[:60]
        piezas.append({"pieza": nombre, "tiene": tiene, "parecido": parecido,
                       "diferencia": compras.sin_referencias(p.get("diferencia"), 200) if tiene else "",
                       "busqueda": busqueda,
                       "productos": []})
    return piezas[:MAX_PIEZAS]


async def analizar(armario: Armario, id: str, perfil: str = "", hoy: date | None = None, transport=None) -> dict:
    """Mira el look con el armario de ahora, busca lo que falta y guarda el resultado. Si falla, lo deja con error
    (y lo vuelve a lanzar)."""
    o = obtener(armario, id)
    if not o:
        raise KeyError(id)
    try:
        prendas = armario.vestibles()
        if len(prendas) < 2:
            raise ValueError("Aprueba al menos dos prendas para poder compararlo con tu armario")
        hoy = hoy or date.today()
        bloque_perfil = looks.PERFIL.format(perfil) if perfil else ""
        imagenes = [fotos.para_ia((carpeta(armario) / f"{f}.jpg").read_bytes())
                    for f in o["fotos"] if (carpeta(armario) / f"{f}.jpg").is_file()]
        respuesta = await ia._preguntar(imagenes or None, INSTRUCCION.format(
            fotos=FOTOS if imagenes else SIN_FOTOS,
            descripcion=DESCRIPCION.format(o["descripcion"]) if o["descripcion"] else "",
            prendas=compras._lineas(prendas), hoy=hoy.isoformat(), temporada=looks.temporada(hoy),
            perfil=bloque_perfil, max_piezas=MAX_PIEZAS))
        piezas = _piezas(respuesta, prendas)
        if not piezas:
            raise ia.IAError("Claude no ha sabido sacar las piezas de este look; prueba con otra foto")
        titulo = str(respuesta.get("titulo") or "").strip()[:60] or "Un look"
        faltan = [{"que": p["pieza"], "por_que": f"para el look «{titulo}»", "busqueda": p["busqueda"],
                   "productos": p["productos"]} for p in piezas if p["busqueda"]]
        await compras.poner_productos(faltan, prendas, bloque_perfil, transport)   # rellena p["productos"]
        resultado = {"fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"), "titulo": titulo,
                     "claves": compras.sin_referencias(respuesta.get("claves"), 400),
                     "como": compras.sin_referencias(respuesta.get("como"), 400),
                     "encaje": respuesta.get("encaje") if respuesta.get("encaje") in compras.ENCAJES else "neutra",
                     "encaje_por_que": compras.sin_referencias(respuesta.get("encaje_por_que"), 200),
                     "piezas": piezas}
    except Exception as e:
        _cambiar(armario, id, estado="error",
                 error=str(e) if isinstance(e, (ia.IAError, ValueError)) else "Ha fallado algo; prueba otra vez")
        raise
    return _cambiar(armario, id, estado="listo", error="", resultado=resultado)


def _borrar_fotos(armario: Armario, o: dict) -> None:
    for f in o.get("fotos") or []:
        (carpeta(armario) / f"{f}.jpg").unlink(missing_ok=True)


def borrar(armario: Armario, id: str) -> bool:
    objetivos = leer(armario)
    o = next((o for o in objetivos if o["id"] == id), None)
    if not o:
        return False
    _borrar_fotos(armario, o)
    guardar(armario, [x for x in objetivos if x["id"] != id])
    return True


def recuperar(armario: Armario) -> None:
    """Al arrancar: el look que se estaba mirando cuando se paró la app queda con error, para repetirlo."""
    objetivos = leer(armario)
    if any(o["estado"] == "analizando" for o in objetivos):
        for o in objetivos:
            if o["estado"] == "analizando":
                o["estado"], o["error"] = "error", "Se interrumpió: vuelve a intentarlo"
        guardar(armario, objetivos)
