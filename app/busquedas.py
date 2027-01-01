"""Búsquedas: Eloy pide algo concreto («un jersey negro de punto, como mucho 40 €», «pack de calzoncillos negros») y
Claude lo busca por él en las cuatro tiendas, lo compara y le recomienda.

Dos preguntas a Claude: (1) con la petición, su perfil y su armario, cómo buscarlo (varias búsquedas, como lo llaman
las tiendas) y el precio máximo (el que diga, o el de su perfil); (2) de todo lo encontrado en Zara, Pull&Bear, Bershka
y H&M (tiendas.py), lo que de verdad es eso, de mejor a peor para él: el primero es su recomendación. Lo que pasa del
precio máximo no entra aunque Claude lo elija. Se pide desde la web (Compras) o desde Jarvis (herramienta
`armario_buscar`), y se queda guardado para verlo en la web.

El estado va en el ajuste «busquedas», lo último primero:
[{"id", "creado", "origen": "web|jarvis", "peticion", "estado": "buscando|listo|error", "error",
  "resultado": {"fecha", "titulo", "resumen", "precio_max", "productos": [{tienda, nombre, color, precio, url, foto,
                por_que}]}}]
"""
import asyncio
import json
import re
import secrets
from datetime import date, datetime, timezone

from . import compras, ia, looks, tiendas
from .datos import Armario, ahora

ID = re.compile(r"^[0-9a-f]{32}$")
MAX_BUSQUEDAS = 30
MAX_PETICION = 300
MAX_TERMINOS = 4
MAX_PRODUCTOS = 8
ORIGENES = ("web", "jarvis")

INSTRUCCION_PLAN = """\
Eres un estilista personal y vas a buscarle a este hombre, en Zara, Pull&Bear, Bershka y H&M, lo que quiere comprarse:
«{peticion}»
Hoy es {hoy} ({temporada}).
{perfil}
Su armario:
{prendas}

Prepara la búsqueda: de 2 a {max_terminos} búsquedas distintas de 2 o 3 palabras, como lo llaman las tiendas en su web \
(p. ej. para «un jersey negro de punto»: «jersey punto negro», «jersey cuello redondo negro», «jersey canalé negro»). \
Si la petición dice un precio, ese es el máximo; si no, el que diga su perfil para ese tipo de prenda; si tampoco, null.

Devuelve SOLO este JSON:
{{"titulo": "lo que busca, de 2 a 5 palabras", "busquedas": ["…", "…"], "precio_max": 40}}\
"""

INSTRUCCION_ELEGIR = """\
Eres un estilista personal. Este hombre quiere comprarse esto: «{peticion}»{presupuesto}.
Esto es lo que hay ahora en Zara, Pull&Bear, Bershka y H&M (referencia: tienda · nombre · colores · precio en euros):
{productos}

Su armario:
{prendas}
{perfil}
Elige hasta {maximo} productos que de verdad sean lo que pide: el tipo de prenda, el color, el material y, si lo dice, \
cuántas unidades (descarta lo que no lo sea aunque haya salido en la búsqueda, y nada por encima del precio máximo). \
Ordénalos de mejor a peor para él (lo que pide, su estilo, lo que combina con su ropa y el precio; en los packs, el \
precio por unidad): el primero es tu recomendación. Varía tiendas si puedes. Si no hay nada que valga, ninguno.
Háblale de tú. En «por_que», una frase corta y concreta (si es un pack, el precio por unidad). En «resumen», dos o \
tres frases: qué has encontrado, cuál le recomiendas y por qué, y si algo no has encontrado. Nombra sus prendas por \
lo que son, nunca por la referencia (c1…, p1…).

Devuelve SOLO este JSON:
{{"resumen": "…", "productos": [{{"ref": "c3", "color": "el color del producto que le propones, tal cual sale en la \
lista", "por_que": "…"}}]}}\
"""


def leer(armario: Armario) -> list[dict]:
    try:
        datos = json.loads(armario.ajuste("busquedas", "[]"))
    except ValueError:
        return []
    return datos if isinstance(datos, list) else []


def guardar(armario: Armario, busquedas: list[dict]) -> None:
    armario.poner_ajuste("busquedas", json.dumps(busquedas, ensure_ascii=False))


def obtener(armario: Armario, id: str) -> dict | None:
    return next((b for b in leer(armario) if b["id"] == id), None)


def _cambiar(armario: Armario, id: str, **campos) -> dict | None:
    busquedas = leer(armario)
    b = next((b for b in busquedas if b["id"] == id), None)
    if b:
        b.update(campos)
        guardar(armario, busquedas)
    return b


def crear(armario: Armario, peticion: str, origen: str = "web") -> dict:
    """La guarda para buscarla (estado «buscando»); ValueError si no dice nada. Pasadas MAX_BUSQUEDAS, se quita la
    más vieja."""
    peticion = " ".join(str(peticion or "").split())[:MAX_PETICION]
    if not peticion:
        raise ValueError("Di qué quieres que te busque")
    b = {"id": secrets.token_hex(16), "creado": ahora(), "origen": origen if origen in ORIGENES else "web",
         "peticion": peticion, "estado": "buscando", "error": "", "resultado": None}
    guardar(armario, ([b] + leer(armario))[:MAX_BUSQUEDAS])
    return b


def empezar(armario: Armario, id: str) -> dict:
    """La deja lista para buscarla otra vez (precios y existencias de ahora). KeyError si no existe; ValueError si ya
    se está buscando."""
    b = obtener(armario, id)
    if not b:
        raise KeyError(id)
    if b["estado"] == "buscando":
        raise ValueError("Ya se está buscando")
    return _cambiar(armario, id, estado="buscando", error="")


def _precio(v) -> float | None:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return round(v, 2) if v > 0 else None


def _terminos(respuesta: dict, peticion: str) -> list[str]:
    terminos = []
    for t in respuesta.get("busquedas") or []:
        t = " ".join(str(t).split()[:4])[:60]
        if t and t.lower() not in (x.lower() for x in terminos):
            terminos.append(t)
    return terminos[:MAX_TERMINOS] or [" ".join(peticion.split()[:4])]


async def _encontrar(terminos: list[str], transport=None) -> list[dict]:
    """Lo de las cuatro tiendas para cada búsqueda, sin repetir producto. De dos en dos búsquedas, como el plan."""
    vistos, productos = set(), []
    for i in range(0, len(terminos), 2):
        for lista in await asyncio.gather(*(tiendas.buscar(t, transport) for t in terminos[i:i + 2])):
            for p in lista:
                if p.get("url") and p["url"] not in vistos:
                    vistos.add(p["url"])
                    productos.append(p)
    return productos


def _elegidos(respuesta: dict, candidatos: dict, precio_max: float | None) -> list[dict]:
    salida = []
    for x in respuesta.get("productos") or []:
        ref = str(x.get("ref") or "").strip().lower() if isinstance(x, dict) else ""
        p = candidatos.get(ref)
        if not p or any(s["url"] == p["url"] for s in salida):
            continue
        if precio_max is not None and p.get("precio") is not None and p["precio"] > precio_max:
            continue
        fotos = p.get("fotos") or {}
        elegido = {k: v for k, v in p.items() if k != "fotos"}
        if x.get("color") in fotos:   # la foto del color que propone, no la del primero
            elegido["foto"] = fotos[x["color"]]
            elegido["color"] = x["color"]
        salida.append({**elegido, "por_que": compras.sin_referencias(x.get("por_que"), 200)})
        if len(salida) == MAX_PRODUCTOS:
            break
    return salida


async def buscar(armario: Armario, id: str, perfil: str = "", hoy: date | None = None, transport=None) -> dict:
    """Busca, compara y guarda el resultado. Si falla, la deja con error (y lo vuelve a lanzar)."""
    b = obtener(armario, id)
    if not b:
        raise KeyError(id)
    try:
        prendas = armario.vestibles()
        hoy = hoy or date.today()
        bloque_perfil = looks.PERFIL.format(perfil) if perfil else ""
        plan = await ia._preguntar(None, INSTRUCCION_PLAN.format(
            peticion=b["peticion"], hoy=hoy.isoformat(), temporada=looks.temporada(hoy), perfil=bloque_perfil,
            prendas=compras._lineas(prendas) or "(todavía nada)", max_terminos=MAX_TERMINOS))
        precio_max = _precio(plan.get("precio_max"))
        encontrados = await _encontrar(_terminos(plan, b["peticion"]), transport)
        candidatos = {f"c{i}": p for i, p in enumerate(encontrados, 1)
                      if precio_max is None or p.get("precio") is None or p["precio"] <= precio_max}
        productos, resumen = [], ""
        if candidatos:
            eleccion = await ia._preguntar(None, INSTRUCCION_ELEGIR.format(
                peticion=b["peticion"],
                presupuesto=f" (como mucho {precio_max:g} €)".replace(".", ",") if precio_max else "",
                productos="\n".join(compras._linea_producto(r, p) for r, p in candidatos.items()),
                prendas=compras._lineas(prendas) or "(todavía nada)", perfil=bloque_perfil, maximo=MAX_PRODUCTOS))
            productos = _elegidos(eleccion, candidatos, precio_max)
            resumen = compras.sin_referencias(eleccion.get("resumen"), 600)
        if not productos:
            resumen = ("No he encontrado nada que valga ahora en Zara, Pull&Bear, Bershka ni H&M"
                       + (f" por menos de {precio_max:g} €".replace(".", ",") if precio_max else "") + ".")
        resultado = {"fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     "titulo": str(plan.get("titulo") or "").strip()[:60] or b["peticion"][:60],
                     "resumen": resumen, "precio_max": precio_max, "productos": productos}
    except Exception as e:
        _cambiar(armario, id, estado="error",
                 error=str(e) if isinstance(e, (ia.IAError, ValueError)) else "Ha fallado algo; prueba otra vez")
        raise
    return _cambiar(armario, id, estado="listo", error="", resultado=resultado)


def borrar(armario: Armario, id: str) -> bool:
    busquedas = leer(armario)
    if not any(b["id"] == id for b in busquedas):
        return False
    guardar(armario, [b for b in busquedas if b["id"] != id])
    return True


def recuperar(armario: Armario) -> None:
    """Al arrancar: la que se estaba buscando cuando se paró la app queda con error, para repetirla."""
    busquedas = leer(armario)
    if any(b["estado"] == "buscando" for b in busquedas):
        for b in busquedas:
            if b["estado"] == "buscando":
                b["estado"], b["error"] = "error", "Se interrumpió: vuelve a intentarlo"
        guardar(armario, busquedas)
