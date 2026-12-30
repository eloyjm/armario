"""Plan de renovación: cuánto del armario va con el estilo al que Eloy quiere ir, qué comprar y qué retirar.

Tres pasos: (1) Claude mira las prendas aprobadas y el perfil (con «Hacia dónde quieres ir») y dice, de cada prenda,
si va con ese estilo, es neutra o le aleja; las piezas clave del estilo y cuáles ya tiene; qué comprar, de más a menos
impacto (con los looks nuevos que abre y una búsqueda corta para las tiendas), y qué retirar (vender, donar o guardar);
(2) se busca cada compra en las cuatro tiendas (tiendas.py); (3) Claude elige, de lo encontrado, lo que mejor va con lo
que ya tiene. El resultado se guarda (ajustes, clave «compras») con el recuento de cada análisis (`historial`), para
ver cómo avanza el armario; el análisis tarda unos minutos.
"""
import asyncio
import json
import re
from datetime import date, datetime, timezone

from . import ia, looks, tiendas
from .datos import Armario

MAX_FALTAN = 5
MAX_RETIRAR = 6
MAX_CLAVE = 8
MAX_HISTORIAL = 24
ENCAJES = ("va", "neutra", "aleja")
ACCIONES = ("vender", "donar", "guardar")
MAX_PRODUCTOS = 6   # con 3 se quedaban fuera cosas que le gustaban (30/12/2026)
# Las referencias internas (p28, c3) que a veces se le escapan a Claude en los textos
REFERENCIA = re.compile(r"\s*\((?:[pc]\d+(?:,\s*)?)+\)|\b[pc]\d+\b", re.IGNORECASE)

INSTRUCCION_ANALISIS = """\
Eres un estilista personal y vas a hacerle a este hombre un plan para renovar su armario. Esto es lo que tiene:
{prendas}
Hoy es {hoy} ({temporada}).
{perfil}
Háblale de tú, con sinceridad. El objetivo no es solo combinar lo que ya tiene, sino acercar su armario al estilo \
hacia el que quiere ir (si su perfil lo dice; si no, a su estilo de ahora, mejorado).
1. De CADA prenda suya, di si va con ese estilo («va»), si es un básico neutro que vale para todo («neutra») o si le \
aleja de él («aleja»). No la castigues por un detalle menor, como un logo pequeño.
2. Las piezas clave de ese estilo (de 5 a {max_clave}) y qué prendas suyas ya cubren cada una (ninguna si le falta).
3. Qué comprar, de más a menos impacto: primero lo que más le acerque al estilo y más looks nuevos le abra con lo que \
ya tiene; nada de caprichos sueltos. Ten en cuenta la época que viene.
4. Qué retirar: prendas concretas suyas que le alejan del estilo o repiten otra que va mejor, y si venderla (está bien \
y alguien pagaría por ella), donarla o guardarla para un uso concreto (deporte, estar por casa). Si no sobra nada, ninguna.

Devuelve SOLO este JSON:
{{"resumen": "dos o tres frases, hablándole de tú: cómo está su armario respecto a ese estilo y por dónde empezar",
 "encaje": [{{"ref": "p1", "encaje": "va|neutra|aleja", "por_que": "una frase corta (vacía si es neutra)"}}],
 "clave": [{{"pieza": "la pieza clave (p. ej. «Cargo oliva»)", "tiene": ["p3"]}}],
 "faltan": [{{"que": "la prenda concreta (p. ej. «Cargo oliva de pernera recta»)", "por_que": "una frase: cómo le \
acerca al estilo y qué looks le abre", "looks_nuevos": 6, "busqueda": "2 o 3 palabras para buscarla en Zara, \
Pull&Bear, Bershka y H&M, como lo llaman ellos (p. ej. «cargo oliva», «chaqueta workwear», «chino recto»)", \
"combina": ["p3", "p7"]}}],
 "retirar": [{{"ref": "p5", "accion": "vender|donar|guardar", "por_que": "una frase"}}]}}
En «encaje», todas sus prendas. En «looks_nuevos», cuántos conjuntos nuevos y buenos le abre con lo que ya tiene \
(aproximado). En los textos, nombra sus prendas por lo que son, nunca por la referencia (p1…). Como mucho \
{max_faltan} en «faltan», de más a menos impacto, y {max_retirar} en «retirar». En «combina», las referencias de 2 a 4 \
prendas suyas con las que iría.\
"""

INSTRUCCION_ELEGIR = """\
Eres un estilista personal. Para cada cosa que le falta a este hombre, estos son los productos de hombre que hay ahora \\
en Zara, Pull&Bear, Bershka y H&M (referencia: tienda · nombre · colores · precio en euros):
{faltas}
Su armario:
{prendas}
{perfil}
Elige para cada una hasta {maximo} productos (en «por_que», háblale de tú) que de verdad sean eso, también en el color (si pide una camisa negra, solo negras; descarta lo que no lo sea aunque haya salido en la \\
búsqueda), que vayan con su estilo y combinen con su ropa. Si su perfil dice «Lo que pagas como mucho», nada por \
encima de ese precio para ese tipo de prenda: mejor menos productos que pasarse. Varía tiendas y precios si puedes. Si \
de una no hay nada que valga, déjala sin productos. En «por_que», nombra sus prendas por lo que son (p. ej. «tu abrigo largo negro»), nunca por la referencia (p1…, c1…).

Devuelve SOLO este JSON:
{{"elecciones": [{{"falta": 1, "productos": [{{"ref": "c3", "color": "el color del producto que le propones, tal \\
cual sale en la lista", "por_que": "una frase corta: por qué este y con qué de su armario lo combinaría"}}]}}]}}\\
"""


def sin_referencias(texto, maximo: int | None = None) -> str:
    """El texto sin «(p28)» ni «c3» sueltos y, con `maximo`, cortado por una palabra entera y con «…»."""
    texto = " ".join(REFERENCIA.sub("", str(texto or "")).split())
    if maximo is None or len(texto) <= maximo:
        return texto
    return texto[:maximo - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def leer(armario: Armario) -> dict | None:
    try:
        return json.loads(armario.ajuste("compras")) or None
    except ValueError:
        return None


def para_looks(armario: Armario) -> list[dict]:
    """Las faltas del último plan que tienen algún producto: las candidatas al look «un paso más» (looks.py)."""
    return [f for f in (leer(armario) or {}).get("faltan") or [] if f.get("productos")]


def _lineas(prendas: list[dict]) -> str:
    return "\n".join(looks._linea_prenda(f"p{i}", p) for i, p in enumerate(prendas, 1))


def _refs(prendas: list[dict]) -> dict:
    return {f"p{i}": p["id"] for i, p in enumerate(prendas, 1)}


def _ids(lista, por_ref: dict) -> list[str]:
    return list(dict.fromkeys(por_ref[r] for r in (str(x).strip().lower() for x in lista or []) if r in por_ref))


def _entero(x, maximo: int = 50) -> int | None:
    try:
        return max(0, min(maximo, int(x)))
    except (TypeError, ValueError):
        return None


def _encaje(respuesta: dict, prendas: list[dict]) -> dict:
    """{id: {encaje, por_que}} de todas las prendas; las que Claude se deja, neutras."""
    por_ref, encaje = _refs(prendas), {}
    for e in respuesta.get("encaje") or []:
        ref = str(e.get("ref") or "").strip().lower() if isinstance(e, dict) else ""
        if ref in por_ref and e.get("encaje") in ENCAJES:
            encaje[por_ref[ref]] = {"encaje": e["encaje"],
                                    "por_que": "" if e["encaje"] == "neutra" else sin_referencias(e.get("por_que"), 200)}
    return {p["id"]: encaje.get(p["id"], {"encaje": "neutra", "por_que": ""}) for p in prendas}


def _clave(respuesta: dict, prendas: list[dict]) -> list[dict]:
    por_ref = _refs(prendas)
    return [{"pieza": str(c["pieza"]).strip()[:60], "tiene": _ids(c.get("tiene"), por_ref)[:4]}
            for c in respuesta.get("clave") or [] if isinstance(c, dict) and str(c.get("pieza") or "").strip()][:MAX_CLAVE]


def _retirar(respuesta: dict, prendas: list[dict]) -> list[dict]:
    por_ref, vistas, retirar = _refs(prendas), set(), []
    for r in respuesta.get("retirar") or []:
        ref = str(r.get("ref") or "").strip().lower() if isinstance(r, dict) else ""
        if ref not in por_ref or por_ref[ref] in vistas:
            continue
        vistas.add(por_ref[ref])
        retirar.append({"id": por_ref[ref], "accion": r.get("accion") if r.get("accion") in ACCIONES else "donar",
                        "por_que": sin_referencias(r.get("por_que"), 300)})
    return retirar[:MAX_RETIRAR]


def _faltas(respuesta: dict, prendas: list[dict]) -> list[dict]:
    por_ref = _refs(prendas)
    faltan = []
    for f in respuesta.get("faltan") or []:
        if not isinstance(f, dict) or not str(f.get("que") or "").strip():
            continue
        combina = _ids(f.get("combina"), por_ref)
        faltan.append({"que": str(f["que"]).strip()[:80], "por_que": sin_referencias(f.get("por_que"), 300),
                       "looks_nuevos": _entero(f.get("looks_nuevos")),
                       "busqueda": " ".join(str(f.get("busqueda") or f["que"]).split()[:4])[:60],
                       "combina": combina[:4], "productos": []})
    return faltan[:MAX_FALTAN]


def _linea_producto(ref: str, p: dict) -> str:
    precio = f"{p['precio']:.2f}".replace(".", ",") if p.get("precio") is not None else "?"
    return f"{ref}: {tiendas.TIENDAS[p['tienda']]['nombre']} · {p['nombre']} · {p.get('color') or '?'} · {precio}"


def comprobar(armario: Armario) -> None:
    """ValueError si no hay bastante armario que analizar."""
    if len(armario.vestibles()) < 3:
        raise ValueError("Aprueba al menos tres prendas para que haya algo que analizar")


async def poner_productos(faltan: list[dict], prendas: list[dict], bloque_perfil: str, transport=None,
                          excluir: set[str] = frozenset()) -> None:
    """Busca cada falta ({que, por_que, busqueda, productos: []}) en las cuatro tiendas y Claude elige, de lo encontrado,
    lo que mejor va con su armario; lo deja en su «productos». También lo usa «Quiero este look» (objetivos.py).
    `excluir`: enlaces que ha descartado en las tarjetas (tarjetas.py): ni se le enseñan a Claude."""
    # De dos en dos faltas para no lanzar treinta peticiones a la vez
    encontrados = []
    for i in range(0, len(faltan), 2):
        encontrados += await asyncio.gather(*(tiendas.buscar(f["busqueda"], transport) for f in faltan[i:i + 2]))
    candidatos, bloques = {}, []
    for n, (f, productos) in enumerate(zip(faltan, encontrados), 1):
        lineas = []
        for p in productos:
            if p.get("url") in excluir:
                continue
            ref = f"c{len(candidatos) + 1}"
            candidatos[ref] = (n, p)
            lineas.append(_linea_producto(ref, p))
        bloques.append(f"{n}. {f['que']} ({f['por_que']})\n" + ("\n".join(lineas) or "(no se ha encontrado nada)"))
    if not candidatos:
        return
    eleccion = await ia._preguntar(None, INSTRUCCION_ELEGIR.format(
        faltas="\n\n".join(bloques), prendas=_lineas(prendas), perfil=bloque_perfil, maximo=MAX_PRODUCTOS))
    for e in eleccion.get("elecciones") or []:
        for x in (e.get("productos") or []) if isinstance(e, dict) else []:
            ref = str(x.get("ref") or "").strip().lower() if isinstance(x, dict) else ""
            if ref not in candidatos:
                continue
            n, p = candidatos[ref]
            destino = faltan[n - 1]["productos"]
            if len(destino) < MAX_PRODUCTOS and all(d["url"] != p["url"] for d in destino):
                fotos = p.get("fotos") or {}
                elegido = {k: v for k, v in p.items() if k != "fotos"}
                if x.get("color") in fotos:   # la foto del color que propone, no la del primero
                    elegido["foto"] = fotos[x["color"]]
                destino.append({**elegido, "por_que": sin_referencias(x.get("por_que"), 200)})


async def analizar(armario: Armario, perfil: str = "", hoy: date | None = None, transport=None,
                   excluir: set[str] = frozenset()) -> dict:
    """Hace los tres pasos, guarda el resultado y lo devuelve. IAError/Saturado si Claude no contesta."""
    comprobar(armario)
    prendas = armario.vestibles()
    hoy = hoy or date.today()
    bloque_perfil = looks.PERFIL.format(perfil) if perfil else ""
    respuesta = await ia._preguntar(None, INSTRUCCION_ANALISIS.format(
        prendas=_lineas(prendas), hoy=hoy.isoformat(), temporada=looks.temporada(hoy), perfil=bloque_perfil,
        max_faltan=MAX_FALTAN, max_retirar=MAX_RETIRAR, max_clave=MAX_CLAVE))
    faltan = _faltas(respuesta, prendas)
    encaje = _encaje(respuesta, prendas)

    await poner_productos(faltan, prendas, bloque_perfil, transport, excluir)

    fecha = datetime.now(timezone.utc).isoformat(timespec="seconds")
    recuento = {k: sum(1 for e in encaje.values() if e["encaje"] == k) for k in ENCAJES}
    antes = (leer(armario) or {}).get("historial") or []
    resultado = {"fecha": fecha, "resumen": sin_referencias(respuesta.get("resumen"), 500),
                 "encaje": encaje, "recuento": recuento, "clave": _clave(respuesta, prendas),
                 "faltan": faltan, "retirar": _retirar(respuesta, prendas),
                 "historial": (antes + [{"fecha": fecha, **recuento}])[-MAX_HISTORIAL:]}
    armario.poner_ajuste("compras", json.dumps(resultado, ensure_ascii=False))
    return resultado
