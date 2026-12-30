"""«¿Te lo pondrías?»: tarjetas que se deslizan a un lado (sí) o al otro (no), para que el armario aprenda su gusto.

Dos mazos:
- **Conjuntos de su ropa.** Claude monta MAZO conjuntos variados con las prendas aprobadas, cada uno para una ocasión, y
  se enseñan con las fotos de catálogo. El «sí» se guarda además como look (pestaña Looks); el «no» puede llevar un
  motivo (MOTIVOS).
- **Ropa de tienda** del último plan de renovación (compras.py). El «sí» la apunta en la lista de deseos (deseos.py) y
  el «no» la descarta: no vuelve a salir en el mazo ni en los planes siguientes (compras.poner_productos, `excluir`).

Las respuestas se guardan en `ajustes` (clave «tarjetas»): {"mazo": [conjuntos sin contestar], "fecha",
"respuestas": [{id, titulo, ocasion, prendas, si, motivo, fecha}], "descartados": [{url, nombre, color, tienda, que}]}.
`texto` las resume para Claude: los looks, el plan y el mazo siguiente las tienen en cuenta.
"""
import json
import secrets
from datetime import date, datetime, timezone

from . import compras, deseos, ia, looks
from .datos import Armario

CLAVE = "tarjetas"
MAZO = 12
MAX_RESPUESTAS = 80
MAX_DESCARTADOS = 300
EN_TEXTO = 15   # de cada tipo, las últimas que ve Claude
MOTIVOS = ["Los colores", "La mezcla", "La ocasión", "No me veo"]

INSTRUCCION = """\
Eres un estilista personal. Quiero aprender qué le gusta ponerse a este hombre: le voy a enseñar conjuntos de su \
propia ropa, uno a uno, y él dirá si se lo pondría o no. Monta {n} conjuntos con las prendas de este armario (y solo \
con ellas).
Hoy es {hoy} ({temporada}).
{perfil}
Prendas (referencia: nombre · tipo · categoría · color · estampado · tejido · corte · proporción del cuerpo ancho/largo \
(más de 1: boxy u oversize) · formalidad 1-5 · abrigo 1-5 · temporada):
{prendas}

Reglas:
- Variados de verdad, para aprender: reparte entre las ocasiones para las que se viste (si su perfil las dice; si no: \
diario, trabajo, salir, fin de semana) y mezcla conjuntos seguros con otros que prueben combinaciones que no ha \
visto. Usa sobre todo las prendas que menos han salido.
- Si ya ha dicho qué conjuntos se pondría y cuáles no, aprende de eso: más de lo que le gusta y nada parecido a lo que \
no; no repitas ninguno.
- Cada conjunto: una prenda de «arriba» (o un conjunto) y una de abajo, calzado si hay alguno que encaje y capas si \
hacen falta. Las sudaderas, los jerséis y las chaquetas son capa: van encima de una prenda de arriba. Nunca dos de \
abajo ni dos calzados.
{siluetas}- Que la formalidad, el abrigo y los colores casen entre sí y con la época.

Devuelve SOLO este JSON:
{{"conjuntos": [{{"titulo": "2 a 4 palabras", "ocasion": "para qué es, 1 a 3 palabras (p. ej. «salir», «oficina»)", \
"prendas": ["p1", "p7", "p9"], "porque": "una frase corta: qué tiene de bueno, nombrando las prendas por lo que son"}}]}}\
"""


def leer(armario: Armario) -> dict:
    try:
        d = json.loads(armario.ajuste(CLAVE, "{}"))
    except ValueError:
        d = {}
    d = d if isinstance(d, dict) else {}
    return {"mazo": d.get("mazo") or [], "fecha": d.get("fecha") or "", "respuestas": d.get("respuestas") or [],
            "descartados": d.get("descartados") or []}


def _guardar(armario: Armario, d: dict) -> None:
    armario.poner_ajuste(CLAVE, json.dumps(d, ensure_ascii=False))


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def descartados(armario: Armario) -> set[str]:
    """Los enlaces de la ropa de tienda que ha descartado: no vuelven a proponerse."""
    return {x["url"] for x in leer(armario)["descartados"] if x.get("url")}


def texto(armario: Armario, prendas: list[dict]) -> str:
    """Lo que ha contestado, para el bloque del perfil que ve Claude (vacío si nada)."""
    d, nombre = leer(armario), {p["id"]: p["ficha"].get("nombre", "") for p in prendas}

    def conjunto(r: dict) -> str:
        ps = [nombre[i] for i in r.get("prendas") or [] if i in nombre]
        motivo = f" (no le gusta: {r['motivo'].lower()})" if r.get("motivo") else ""
        ocasion = f" — para {r['ocasion']}" if r.get("ocasion") else ""
        return f"  · {' + '.join(ps)}{ocasion}{motivo}" if len(ps) > 1 else ""

    si = [x for x in (conjunto(r) for r in d["respuestas"] if r.get("si")) if x][-EN_TEXTO:]
    no = [x for x in (conjunto(r) for r in d["respuestas"] if not r.get("si")) if x][-EN_TEXTO:]
    fuera = [f"  · {x.get('nombre', '')} ({x.get('color') or 'sin color'}, {x.get('tienda', '')})"
             for x in d["descartados"][-EN_TEXTO:]]
    lineas = []
    if si:
        lineas += ["- Conjuntos de su ropa que ha dicho que se pondría (le gustan; más de esto):"] + si
    if no:
        lineas += ["- Conjuntos de su ropa que ha dicho que NO se pondría (nada parecido):"] + no
    if fuera:
        lineas += ["- Ropa de tienda que ha descartado (no le gusta; nada parecido):"] + fuera
    return "\n".join(lineas)


def instruccion(prendas: list[dict], perfil: str, usadas: dict[str, int], hoy: date) -> str:
    return INSTRUCCION.format(
        n=MAZO, hoy=hoy.isoformat(), temporada=looks.temporada(hoy),
        perfil=looks.PERFIL.format(perfil) if perfil else "", siluetas=looks.SILUETAS,
        prendas="\n".join(looks._linea_prenda(f"p{i}", p) + looks._linea_uso(usadas.get(p["id"], 0))
                          for i, p in enumerate(prendas, 1)))


def limpiar(respuesta: dict, prendas: list[dict]) -> list[dict]:
    """Solo los conjuntos que se pueden montar: prendas que existen, al menos dos, con prenda de arriba (o conjunto) y
    como mucho una de abajo y un calzado. Ninguno válido es un error."""
    por_ref = {f"p{i}": p for i, p in enumerate(prendas, 1)}
    categoria = {p["id"]: p["ficha"].get("categoria") for p in prendas}
    mazo, vistos = [], set()
    for c in respuesta.get("conjuntos") or []:
        if not isinstance(c, dict):
            continue
        ids = looks._ids(c, por_ref, None)
        cats = [categoria[i] for i in ids]
        if (len(ids) < 2 or not {"arriba", "conjunto"} & set(cats) or any(cats.count(u) > 1 for u in looks.UNICAS)
                or frozenset(ids) in vistos):
            continue
        vistos.add(frozenset(ids))
        mazo.append({"id": secrets.token_hex(8), "titulo": str(c.get("titulo") or "Conjunto").strip()[:60],
                     "ocasion": str(c.get("ocasion") or "").strip()[:30], "prendas": ids,
                     "porque": compras.sin_referencias(c.get("porque"), 300)})
    if not mazo:
        raise ia.IAError("Claude no ha devuelto ningún conjunto que se pueda montar con tu armario. Prueba otra vez.")
    return mazo[:MAZO]


async def nuevo_mazo(armario: Armario, perfil: str, usadas: dict[str, int], hoy: date | None = None) -> list[dict]:
    """Monta y guarda un mazo nuevo (sustituye a lo que quedara sin contestar). `perfil` ya lleva `texto`."""
    prendas = armario.vestibles()
    if len(prendas) < 3:
        raise ValueError("Aprueba al menos tres prendas para montar conjuntos")
    respuesta = await ia._preguntar(None, instruccion(prendas, perfil, usadas, hoy or date.today()))
    mazo = limpiar(respuesta, prendas)
    d = leer(armario)
    _guardar(armario, {**d, "mazo": mazo, "fecha": _ahora()})
    return mazo


def responder(armario: Armario, id: str, si: bool, motivo: str = "") -> dict | None:
    """Contesta una tarjeta del mazo (o cambia el motivo de una ya contestada). Con «sí», devuelve el look que hay que
    guardar ({"titulo", "ocasion", "prendas", "porque"}); si no, None. KeyError si no existe."""
    d = leer(armario)
    motivo = motivo if motivo in MOTIVOS else ""
    ya = next((r for r in d["respuestas"] if r["id"] == id), None)
    if ya:
        ya.update(si=si, motivo="" if si else motivo)
        _guardar(armario, d)
        return None
    tarjeta = next((t for t in d["mazo"] if t["id"] == id), None)
    if not tarjeta:
        raise KeyError(id)
    d["mazo"] = [t for t in d["mazo"] if t["id"] != id]
    d["respuestas"] = (d["respuestas"] + [{"id": id, "titulo": tarjeta["titulo"], "ocasion": tarjeta["ocasion"],
                                           "prendas": tarjeta["prendas"], "si": si, "motivo": "" if si else motivo,
                                           "fecha": _ahora()}])[-MAX_RESPUESTAS:]
    _guardar(armario, d)
    return tarjeta if si else None


def productos(armario: Armario) -> list[dict]:
    """El mazo de ropa de tienda: los productos del último plan que ni están en la lista de deseos ni ha descartado,
    cada uno con su «que» (la falta del plan). Va alternando faltas para que no salgan seis iguales seguidos."""
    fuera = descartados(armario) | {x.get("enlace") for x in deseos.leer(armario) if x.get("tipo") == "ropa"}
    grupos = [[{**p, "que": f["que"]} for p in f.get("productos") or [] if p.get("url") not in fuera]
              for f in (compras.leer(armario) or {}).get("faltan") or []]
    salida = []
    for i in range(max((len(g) for g in grupos), default=0)):
        salida += [g[i] for g in grupos if i < len(g)]
    return salida


def responder_producto(armario: Armario, url: str, si: bool) -> dict | None:
    """«Sí»: a la lista de deseos (devuelve el deseo). «No»: descartado. KeyError si no está en el plan."""
    p = next((x for f in (compras.leer(armario) or {}).get("faltan") or [] for x in f.get("productos") or []
              if x.get("url") == url), None)
    que = next((f["que"] for f in (compras.leer(armario) or {}).get("faltan") or []
                if any(x.get("url") == url for x in f.get("productos") or [])), "")
    if not p:
        raise KeyError(url)
    if si:
        return deseos.anadir_producto(armario, {**p, "detalle": que})
    d = leer(armario)
    if url not in {x.get("url") for x in d["descartados"]}:
        d["descartados"] = (d["descartados"] + [{"url": url, "nombre": p.get("nombre", ""), "color": p.get("color", ""),
                                                 "tienda": p.get("tienda", ""), "que": que}])[-MAX_DESCARTADOS:]
        _guardar(armario, d)
    return None
