"""Looks a partir de una petición («cena un poco formal») con las prendas aprobadas y un reloj de la colección.

Una sola pregunta de texto a Claude (con la suscripción, ver claude.py): no se genera ninguna imagen, el look se
enseña con las fotos de catálogo que ya hay. A Claude se le pasan las prendas y los relojes con referencias cortas (p1, r1…) y lo que
devuelve se comprueba: solo vale lo que existe. De los relojes solo entran los de pulsera que están disponibles para
ponérselos (relojes.para_looks).

En cada tanda va también un look «un paso más» (`paso`) con una prenda que no tiene, para que vea cómo le quedaría
antes de comprarla. Si hay plan de renovación (compras.py) con productos, Claude elige en la misma pregunta una de sus
faltas y va con su producto; si no, Claude describe la pieza que más le acerca a su estilo y se busca y elige en las
tiendas como en el plan (compras.poner_productos). Ese look se guarda el último, con `paso`: {que, categoria,
producto: {tienda, nombre, color, precio, foto, url}}; si no sale bien, la tanda va sin él.
"""
import logging
from collections import Counter
from datetime import date

from . import compras, ia

log = logging.getLogger("armario")
MAX_LOOKS = 3
DESTINOS = {"uso": "de diario", "coleccion": "de colección (para ocasiones)", "decidir": "por decidir"}

SILUETAS = """\
- Siluetas que casen (lo más importante; usa el corte y la proporción de cada prenda):
  · Pantalón ancho (pernera ancha, cargo, baggy): solo con prendas de arriba holgadas, boxy u oversize (camisetas oversize, sudaderas, polos cortos y holgados, jerséis holgados). Nunca con una camisa clásica recta o slim ni con nada de vestir.
  · Camisa (recta o slim) y polos clásicos: con pantalón recto (de vestir, chino o vaquero recto), nunca con uno ancho.
  · Lo de vestir (formalidad 4-5) no se mezcla con lo urbano o deportivo (formalidad 1-2): entre las prendas de un look, como mucho dos puntos de diferencia de formalidad.
"""

INSTRUCCION = """\
Eres un estilista personal. Monta looks con las prendas de este armario (y solo con ellas) para esta petición:
«{peticion}»
{fija}Hoy es {hoy} ({temporada}); si la petición no dice otra cosa, viste para esta época.
{perfil}
Prendas (referencia: nombre · tipo · categoría · color · estampado · tejido · corte · proporción del cuerpo ancho/largo \
(más de 1: boxy u oversize) · formalidad 1-5 · abrigo 1-5 · temporada):
{prendas}

Relojes:
{relojes}

Reglas:
- Hasta {maximo} looks, distintos entre sí de verdad (no cambies solo una prenda). Si el armario no da para tantos \
buenos, devuelve menos.
- Cada look: una prenda de categoría «arriba» (o un conjunto) y una de abajo, calzado si hay alguno que encaje, capas \
si hace falta por el frío o el estilo, y accesorios solo si suman. Nunca dos prendas de abajo ni dos calzados.
- Las sudaderas, los jerséis y las chaquetas son «capa»: van encima de una prenda de «arriba» (camiseta, camisa o \
polo), nunca en su lugar. Como mucho dos capas (p. ej. sudadera y abrigo encima), siempre con su prenda de arriba debajo.
{siluetas}- Varía: si dos prendas encajan parecido, elige la que menos ha salido en sus últimos looks (lo dice cada \
línea), para que use todo su armario y no se repitan siempre las mismas.
- Ajusta la formalidad y el abrigo a la ocasión y a la época; cuida que los colores combinen.
- Reloj: el que mejor vaya con cada look (referencia r…), o null si no hay relojes. Los de colección, solo para \
ocasiones que lo merezcan.
- «porque»: una o dos frases concretas en español (colores, formalidad, por qué el reloj), sin adornos. De cada \
reloj, di solo lo que cuenta su línea (no ves las fotos): no le atribuyas un tamaño, un color o un estilo que no ponga.
- Antes de contestar, repasa cada look con estas reglas y descarta el que no las cumpla: mejor menos looks que uno que no pega.
- «aviso»: si al armario le falta algo para esta petición (p. ej. no hay calzado formal), dilo en una frase; si no, "". \
Va una sola vez, fuera de los looks.
- En «porque» y «aviso», nombra las prendas y los relojes por lo que son, nunca por su referencia (p1, r2…).
{paso}
Devuelve SOLO este JSON:
{{"looks": [{{"titulo": "2 a 4 palabras", "prendas": ["p1", "p7"], "reloj": "r2", "porque": "…"}}], "aviso": ""\
{paso_json}}}\
"""

PASO = """
Además, aparte de esos looks, uno «un paso más» con UNA prenda que no tiene, para que vea cómo le quedaría antes de \
comprarla. {cual} Combínala con prendas suyas con las mismas reglas que los demás (la nueva cuenta como una más: si \
es de abajo, no lleva otra de abajo). En «prendas», solo las suyas; la nueva va en «nueva» y su categoría en \
«categoria». En su «porque», di qué le aporta la prenda nueva y con qué de lo suyo la llevas.{nulo}
"""
PASO_PLAN = """Elige de su plan de renovación la que mejor vaya con la petición (referencia n…):
{faltan}
"""
PASO_RUMBO = """La que más le acerque al estilo hacia el que quiere ir (si su perfil lo dice; si no, a su estilo, \
mejorado) y vaya con la petición; se buscará en Zara, Pull&Bear, Bershka y H&M."""
PASO_JSON = (', "paso": {{"titulo": "2 a 4 palabras", "nueva": {nueva}, "categoria": "arriba|capa|abajo|calzado|accesorio", '
             '"prendas": ["p2", "p5"], "reloj": "r1", "porque": "…"}}')
NUEVA_PLAN = '"n1"'
NUEVA_RUMBO = ('{"que": "la prenda concreta (p. ej. «Cargo oliva de pernera recta»)", "busqueda": "2 o 3 palabras para '
               'buscarla en las tiendas, como lo llaman ellas (p. ej. «cargo oliva»)"}')
CATEGORIAS_NUEVA = ("arriba", "capa", "abajo", "calzado", "accesorio")
UNICAS = ("abajo", "calzado")   # de estas, una por look


def temporada(hoy: date) -> str:
    return {12: "invierno", 1: "invierno", 2: "invierno", 6: "verano", 7: "verano", 8: "verano",
            9: "verano"}.get(hoy.month, "entretiempo")


def _linea_prenda(ref: str, p: dict) -> str:
    """Una línea por prenda; con `ref` vacía, como viñeta («- …»)."""
    f = p["ficha"]
    color = f.get("color_principal", "")
    if f.get("colores_secundarios"):
        color += f" ({', '.join(f['colores_secundarios'])})"
    calzado = f.get("categoria") in ("calzado", "accesorio")   # el corte y la proporción no aplican
    partes = [f.get("nombre", ""), f.get("tipo", ""), f.get("categoria", ""), color, f.get("estampado", ""),
              f.get("tejido", ""), "" if calzado else f.get("corte", ""),
              f"proporción {f['proporcion']}" if f.get("proporcion") and not calzado else "",
              f"formalidad {f.get('formalidad', '?')}",
              f"abrigo {f.get('abrigo', '?')}", f.get("temporada", "")]
    return (f"{ref}: " if ref else "- ") + " · ".join(x for x in partes if x)


def _linea_reloj(ref: str, r: dict) -> str:
    partes = [r["nombre"], r["modelo"], r["material"], DESTINOS.get(r["destino"], ""),
              f"aspecto: {r['aspecto']}" if r.get("aspecto") else "", r["resumen"]]
    return f"{ref}: " + " · ".join(x for x in partes if x)


PERFIL = """
Quién lo lleva (tenlo en cuenta: elige lo que va con su estilo, con los colores que le favorecen y con los cortes que \
le sientan bien, y nunca le propongas lo que dice que no se pone; si dice hacia dónde quiere ir, acércale a ese estilo \
con lo que tiene, como una dirección y no como reglas: no descartes ni critiques una prenda suya por un detalle menor, \
como un logo pequeño; sus reglas de estilo, en cambio, síguelas al combinar colores y volúmenes y, cuando una explique \
por qué funciona un look, cítala):
{}
"""


def usos(guardados: list[dict]) -> dict[str, int]:
    """En cuántos de estos looks guardados sale cada prenda (para que Claude varíe)."""
    return dict(Counter(i for t in guardados for l in t["resultado"].get("looks") or [] for i in l.get("prendas") or []))


def _linea_uso(n: int) -> str:
    return f" · en {n} de sus últimos looks" if n else " · no ha salido en sus últimos looks"


def _linea_falta(ref: str, f: dict) -> str:
    p = f["productos"][0]
    return f"{ref}: {f['que']} (en la tienda: {p['nombre']}, {p.get('color') or 'color sin indicar'})"


def instruccion(prendas: list[dict], relojes_: list[dict], peticion: str, fija: dict | None, hoy: date,
                perfil: str = "", usadas: dict[str, int] | None = None, faltan: list[dict] | None = None) -> str:
    """`faltan`: las faltas del plan de renovación con algún producto; sin ellas, el «paso más» lo propone Claude."""
    usadas = usadas or {}
    cual = (PASO_PLAN.format(faltan="\n".join(_linea_falta(f"n{i}", f) for i, f in enumerate(faltan, 1)))
            if faltan else PASO_RUMBO)
    return INSTRUCCION.format(
        paso=PASO.format(cual=cual, nulo=' Si ninguna encaja con la petición, "paso": null.' if faltan else ""), paso_json=PASO_JSON.format(nueva=NUEVA_PLAN if faltan else NUEVA_RUMBO),
        perfil=PERFIL.format(perfil) if perfil else "",
        peticion=peticion or "un look que vaya bien con la prenda indicada",
        fija=f"Todos los looks tienen que llevar esta prenda: {fija['ficha'].get('nombre')} "
             f"(referencia p{prendas.index(fija) + 1}).\n" if fija else "",
        hoy=hoy.isoformat(), temporada=temporada(hoy),
        prendas="\n".join(_linea_prenda(f"p{i}", p) + _linea_uso(usadas.get(p["id"], 0))
                           for i, p in enumerate(prendas, 1)),
        relojes="\n".join(_linea_reloj(f"r{i}", r) for i, r in enumerate(relojes_, 1)) or "(ninguno)",
        maximo=MAX_LOOKS, siluetas=SILUETAS)


def _ids(l: dict, por_ref: dict, fija: dict | None) -> list[str]:
    ids = []
    for ref in l.get("prendas") or []:
        p = por_ref.get(str(ref).strip().lower())
        if p and p["id"] not in ids:
            ids.append(p["id"])
    if fija and fija["id"] not in ids:
        ids.insert(0, fija["id"])
    return ids


def _reloj(l: dict, reloj_ref: dict) -> dict | None:
    r = reloj_ref.get(str(l.get("reloj") or "").strip().lower())
    return _foto_reloj(r) if r else None


def _paso(x, prendas: list[dict], por_ref: dict, reloj_ref: dict, fija: dict | None,
          faltan: list[dict] | None) -> dict | None:
    """El look «un paso más» si vale: la prenda nueva existe (del plan, con su producto, o descrita con su búsqueda) y,
    con ella, el look tiene prenda de arriba y al menos otra suya. Sin plan, queda con «busqueda» y sin producto."""
    if not isinstance(x, dict) or x.get("categoria") not in CATEGORIAS_NUEVA:
        return None
    categoria, nueva = x["categoria"], x.get("nueva")
    if faltan:
        f = {f"n{i}": f for i, f in enumerate(faltan, 1)}.get(str(nueva or "").strip().lower())
        if not f:
            return None
        paso = {"que": f["que"], "categoria": categoria, "producto": f["productos"][0]}
    else:
        if not isinstance(nueva, dict) or not str(nueva.get("que") or "").strip():
            return None
        que = str(nueva["que"]).strip()[:80]
        paso = {"que": que, "categoria": categoria, "producto": None,
                "busqueda": " ".join(str(nueva.get("busqueda") or que).split()[:4])[:60]}
    categoria_de = {p["id"]: p["ficha"].get("categoria") for p in prendas}
    ids = _ids(x, por_ref, fija)
    if categoria in UNICAS:   # la nueva sustituye a la suya de esa categoría
        if fija and categoria_de[fija["id"]] == categoria:
            return None
        ids = [i for i in ids if categoria_de[i] != categoria]
    if not ids or not ({"arriba", "conjunto"} & {categoria, *(categoria_de[i] for i in ids)}):
        return None
    return {"titulo": str(x.get("titulo") or "Un paso más").strip()[:60], "prendas": ids,
            "reloj": _reloj(x, reloj_ref), "porque": str(x.get("porque") or "").strip()[:500], "paso": paso}


def limpiar(respuesta: dict, prendas: list[dict], relojes_: list[dict], fija: dict | None,
            faltan: list[dict] | None = None) -> dict:
    """Solo lo que existe: prendas y relojes por su referencia, sin repetir; la prenda fija siempre dentro; un look
    con menos de dos prendas o sin prenda de arriba (ni conjunto), solo con capas, no vale. Ninguno válido es un error.
    El «paso más», si vale, va detrás de los demás."""
    por_ref = {f"p{i}": p for i, p in enumerate(prendas, 1)}
    reloj_ref = {f"r{i}": r for i, r in enumerate(relojes_, 1)}
    looks, crudos = [], respuesta.get("looks") or []
    for l in crudos:
        if not isinstance(l, dict):
            continue
        ids = _ids(l, por_ref, fija)
        categorias = [next(p for p in prendas if p["id"] == i)["ficha"].get("categoria") for i in ids]
        if len(ids) < 2 or not ({"arriba", "conjunto"} & set(categorias)):   # sin nada debajo de las capas: no vale
            continue
        looks.append({"titulo": str(l.get("titulo") or "Look").strip()[:60], "prendas": ids,
                      "reloj": _reloj(l, reloj_ref), "porque": str(l.get("porque") or "").strip()[:500]})
        if len(looks) == MAX_LOOKS:
            break
    if not looks:
        raise ia.IAError("Claude no ha devuelto ningún look que se pueda montar con tu armario. Prueba otra vez.")
    paso = _paso(respuesta.get("paso"), prendas, por_ref, reloj_ref, fija, faltan)
    # A veces el aviso viene dentro de un look en lugar de arriba
    aviso = respuesta.get("aviso") or next((l["aviso"] for l in crudos if isinstance(l, dict) and l.get("aviso")), "")
    return {"looks": looks + ([paso] if paso else []), "aviso": str(aviso).strip()[:300]}


async def _producto_del_paso(look: dict, prendas: list[dict], perfil: str, transport) -> bool:
    """Sin plan de renovación: busca la prenda nueva en las tiendas y Claude elige (lo mismo que el plan). False si no
    hay nada que valga o Claude no contesta: la tanda va sin el «paso más»."""
    paso = look["paso"]
    falta = {"que": paso["que"], "por_que": look["porque"], "busqueda": paso.pop("busqueda"), "productos": []}
    try:
        await compras.poner_productos([falta], prendas, PERFIL.format(perfil) if perfil else "", transport)
    except ia.IAError as e:
        log.warning("Un paso más: %s", e)
        return False
    if not falta["productos"]:
        return False
    paso["producto"] = falta["productos"][0]
    return True


async def montar(prendas: list[dict], relojes_: list[dict], peticion: str, fija: dict | None,
                 hoy: date | None = None, perfil: str = "", usadas: dict[str, int] | None = None,
                 faltan: list[dict] | None = None, transport=None) -> dict:
    """Los looks para la petición. `prendas`: las aprobadas; `fija`: una de ellas que tiene que ir en todos;
    `faltan`: las del plan de renovación con producto (compras.para_looks), para el «paso más»."""
    texto = instruccion(prendas, relojes_, peticion, fija, hoy or date.today(), perfil, usadas, faltan)
    respuesta = await ia._preguntar(None, texto)
    resultado = limpiar(respuesta, prendas, relojes_, fija, faltan)
    ultimo = resultado["looks"][-1]
    if "paso" in ultimo and not ultimo["paso"]["producto"] and not await _producto_del_paso(ultimo, prendas, perfil, transport):
        resultado["looks"].pop()
    return resultado


INSTRUCCION_OPINION = """\
Eres un estilista personal. Quien lleva este armario ha empezado su propio conjunto, «{titulo}», con estas prendas \
(se quedan todas):
{elegidas}
{reloj}
Hoy es {hoy} ({temporada}).
{perfil}
Si al conjunto le falta algo, complétalo con prendas de su armario (referencias p…): una prenda de categoría «arriba» \
(o un conjunto) si no la tiene, calzado si no lo tiene, y capas si hacen falta por el frío o el estilo. No añadas lo \
que ya tiene (nunca dos prendas de abajo ni dos calzados) y, si ya está completo, no añadas nada. Para elegir y para \
juzgarlo:
- Las sudaderas, los jerséis y las chaquetas son capas: debajo tiene que ir una prenda de arriba.
{siluetas}- Que la formalidad, el abrigo y los colores casen entre sí y con la época.
Su armario (lo que no ha elegido):
{armario}

Luego dale tu opinión sincera del conjunto completo, como un amigo que sabe de ropa: qué has añadido y por qué, qué \
funciona y, si algo de lo suyo no pega, qué cambiarías (con algo de su armario). Explícalo con tus palabras (sin \
hablar de reglas ni de referencias) y con nombres de prenda cortos.

Devuelve SOLO este JSON:
{{"anadir": ["p3"], "opinion": "dos o tres frases cortas en español, concretas y sin adornos", \
"reloj": {formato_reloj}}}\
"""


def instruccion_opinion(prendas: list[dict], relojes_: list[dict], titulo: str, ids: list[str], reloj: dict | None,
                        hoy: date, perfil: str = "") -> str:
    por_id = {p["id"]: p for p in prendas}
    if reloj:
        linea_reloj = f"Reloj: {_linea_reloj('', reloj)[2:]}. De él, di solo lo que cuenta esta línea."
        formato = "null"
    else:
        linea_reloj = ("No ha elegido reloj: propón el que mejor le vaya (referencia r…), o null.\nRelojes:\n"
                       + ("\n".join(_linea_reloj(f"r{i}", r) for i, r in enumerate(relojes_, 1)) or "(ninguno)"))
        formato = '"r1"'
    return INSTRUCCION_OPINION.format(
        titulo=titulo, elegidas="\n".join(_linea_prenda("", por_id[i]) for i in ids), reloj=linea_reloj,
        hoy=hoy.isoformat(), temporada=temporada(hoy), perfil=PERFIL.format(perfil) if perfil else "",
        siluetas=SILUETAS, armario="\n".join(_linea_prenda(f"p{i}", p) for i, p in enumerate(prendas, 1)
                                             if p["id"] not in ids) or "(nada más)",
        formato_reloj=formato)


INSTRUCCION_RELOJES = """\
Eres un estilista personal. Estos looks guardados llevan un reloj que ya no se puede poner. Para cada uno, elige el \
reloj que mejor le vaya de los disponibles y reescribe su explicación con el reloj nuevo (lo demás, igual). Del \
reloj, di solo lo que cuenta su línea (no ves las fotos).
{perfil}
Relojes disponibles:
{relojes}

Looks:
{looks}

Devuelve SOLO este JSON, con un elemento por look (por su número):
{{"looks": [{{"n": 1, "reloj": "r2", "porque": "la explicación del look con el reloj nuevo, una o dos frases"}}]}}\
"""


async def cambiar_relojes(prendas: list[dict], relojes_: list[dict], pendientes: list[dict],
                          perfil: str = "") -> list[dict | None]:
    """A cada look de `pendientes` (con su reloj ya no disponible), el reloj disponible que mejor le va y su
    explicación reescrita: {"reloj", "porque"} por look, o None si Claude no da uno válido. Una sola pregunta."""
    if not pendientes or not relojes_:
        return [None] * len(pendientes)
    por_id = {p["id"]: p for p in prendas}
    texto = INSTRUCCION_RELOJES.format(
        perfil=PERFIL.format(perfil) if perfil else "",
        relojes="\n".join(_linea_reloj(f"r{i}", r) for i, r in enumerate(relojes_, 1)),
        looks="\n\n".join(f"{n}. «{l.get('titulo', '')}» (antes con {(l.get('reloj') or {}).get('nombre', '')})\n"
                           + "\n".join(_linea_prenda("", por_id[i]) for i in l.get("prendas", []) if i in por_id)
                           + f"\nExplicación de antes: {l.get('porque', '')}" for n, l in enumerate(pendientes, 1)))
    respuesta = await ia._preguntar(None, texto)
    reloj_ref = {f"r{i}": r for i, r in enumerate(relojes_, 1)}
    salida = [None] * len(pendientes)
    for x in respuesta.get("looks") or []:
        if not isinstance(x, dict):
            continue
        try:
            n = int(x.get("n")) - 1
        except (TypeError, ValueError):
            continue
        r = reloj_ref.get(str(x.get("reloj") or "").strip().lower())
        if 0 <= n < len(pendientes) and r:
            antes = pendientes[n].get("porque", "")   # sin explicación (un conjunto propio sin opinión): sigue sin ella
            salida[n] = {"reloj": _foto_reloj(r), "porque": (str(x.get("porque") or "").strip()[:600] or antes) if antes else ""}
    return salida


def _completar(ids: list[str], refs, prendas: list[dict]) -> list[str]:
    """Las prendas que Claude añade a un conjunto propio, si existen y caben: sin repetir y sin una segunda prenda de
    abajo o un segundo calzado (ni nada de abajo si ya lleva un conjunto)."""
    por_ref = {f"p{i}": p for i, p in enumerate(prendas, 1)}
    categoria = {p["id"]: p["ficha"].get("categoria") for p in prendas}
    tiene = {categoria[i] for i in ids}
    nuevas = []
    for ref in refs if isinstance(refs, list) else []:
        p = por_ref.get(str(ref).strip().lower())
        if not p or p["id"] in ids or p["id"] in nuevas:
            continue
        c = categoria[p["id"]]
        if c in (*UNICAS, "conjunto") and c in tiene or c in ("abajo", "conjunto") and {"abajo", "conjunto"} & tiene:
            continue
        nuevas.append(p["id"])
        tiene.add(c)
    return nuevas


ORDEN = ("arriba", "abajo", "capa", "calzado", "accesorio", "conjunto")   # el de CATEGORIAS en la web


def _ordenar(ids: list[str], prendas: list[dict]) -> list[str]:
    categoria = {p["id"]: p["ficha"].get("categoria") for p in prendas}
    return sorted(ids, key=lambda i: ORDEN.index(categoria[i]) if categoria[i] in ORDEN else len(ORDEN))


def _foto_reloj(r: dict) -> dict:
    return {"id": r["id"], "nombre": r["nombre"], "foto": r["foto"]}


async def propio(prendas: list[dict], relojes_: list[dict], titulo: str, ids: list[str], reloj_id: str | None,
                 opinar: bool, hoy: date | None = None, perfil: str = "") -> dict:
    """Un conjunto montado a mano. `prendas`: las aprobadas (las de `ids` tienen que estar ahí: al menos dos, o una si
    opina Claude). Con `opinar`, Claude lo completa con lo que le falte (arriba, calzado, capas), da su opinión y, si no
    hay reloj, propone uno. ValueError si algo no existe."""
    aprobadas = {p["id"] for p in prendas}
    ids = list(dict.fromkeys(ids))
    if any(i not in aprobadas for i in ids):
        raise ValueError("Esa prenda no está en tu armario")
    if len(ids) < (1 if opinar else 2):
        raise ValueError("Elige al menos una prenda" if opinar else "Elige al menos dos prendas, o que Claude lo complete")
    reloj = next((r for r in relojes_ if r["id"] == reloj_id), None) if reloj_id else None
    if reloj_id and not reloj:
        raise ValueError("Ese reloj no está disponible")
    titulo = (titulo or "").strip()[:60] or "Mi conjunto"
    look = {"titulo": titulo, "prendas": ids, "reloj": _foto_reloj(reloj) if reloj else None, "porque": "",
            "propio": True}
    if opinar:
        texto = instruccion_opinion(prendas, relojes_, titulo, ids, reloj, hoy or date.today(), perfil)
        respuesta = await ia._preguntar(None, texto)
        look["prendas"] = _ordenar(ids + _completar(ids, respuesta.get("anadir"), prendas), prendas)
        look["porque"] = str(respuesta.get("opinion") or "").strip()[:600]
        if not reloj:
            r = {f"r{i}": r for i, r in enumerate(relojes_, 1)}.get(str(respuesta.get("reloj") or "").strip().lower())
            look["reloj"] = _foto_reloj(r) if r else None
    return {"looks": [look], "aviso": ""}
