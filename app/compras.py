"""Consejos de compra: qué le falta al armario (y de qué hay de más) y qué comprar en Zara, Pull&Bear y Bershka.

Tres pasos: (1) Claude mira las prendas aprobadas y el perfil y dice qué falta, con una búsqueda corta para las
tiendas, y qué sobra; (2) se busca cada falta en las tres tiendas (tiendas.py); (3) Claude elige, de lo encontrado,
lo que mejor va con lo que ya tiene. El resultado se guarda (ajustes, clave «compras») para volver a verlo sin
repetir el análisis, que tarda ~1 min.
"""
import asyncio
import json
from datetime import date, datetime, timezone

from . import ia, looks, tiendas
from .datos import Armario

MAX_FALTAN = 5
MAX_SOBRAN = 3
MAX_PRODUCTOS = 3

INSTRUCCION_ANALISIS = """\
Eres un estilista personal. Este es el armario de un hombre (solo lo que ya tiene):
{prendas}
Hoy es {hoy} ({temporada}).
{perfil}
Háblale de tú. Dile, con sinceridad, qué le falta para vestir bien en su día a día y en las ocasiones normales (con su estilo, sus \\
colores y la época que viene), y de qué tiene de más o repetido. Piensa en prendas que combinen con muchas de las que \\
ya tiene y que le abran looks nuevos, no en caprichos sueltos. Si su perfil dice hacia dónde quiere ir, da prioridad a \
lo que más le acerque a ese estilo.

Devuelve SOLO este JSON:
{{"resumen": "dos frases sobre tu armario, hablándole de tú: qué tiene de fuerte y qué cojea",
 "faltan": [{{"que": "la prenda concreta (p. ej. «Zapatos de piel negros»)", "por_que": "una frase: para qué le sirve y \\
qué looks le abre", "busqueda": "2 o 3 palabras para buscarla en Zara, Pull&Bear y Bershka, como lo llaman ellos \\
(p. ej. «zapatos piel negro», «blazer», «chino recto»)", "combina": ["p3", "p7"]}}],
 "sobran": [{{"que": "qué tiene de más (p. ej. «Camisetas negras con texto»)", "por_que": "una frase"}}]}}
En los textos, nombra sus prendas por lo que son, nunca por la referencia (p1…). Como mucho {max_faltan} en «faltan», de más a menos importante, y {max_sobran} en «sobran» (o ninguna). En \\
«combina», las referencias de 2 a 4 prendas suyas con las que iría.\\
"""

INSTRUCCION_ELEGIR = """\
Eres un estilista personal. Para cada cosa que le falta a este hombre, estos son los productos de hombre que hay ahora \\
en Zara, Pull&Bear y Bershka (referencia: tienda · nombre · colores · precio en euros):
{faltas}
Su armario:
{prendas}
{perfil}
Elige para cada una hasta {maximo} productos (en «por_que», háblale de tú) que de verdad sean eso (descarta lo que no lo sea aunque haya salido en la \\
búsqueda), que vayan con su estilo y combinen con su ropa. Si de una no hay nada que valga, déjala sin productos.

Devuelve SOLO este JSON:
{{"elecciones": [{{"falta": 1, "productos": [{{"ref": "c3", "por_que": "una frase corta: por qué este y con qué de su \\
armario lo combinaría"}}]}}]}}\\
"""


def leer(armario: Armario) -> dict | None:
    try:
        return json.loads(armario.ajuste("compras")) or None
    except ValueError:
        return None


def _lineas(prendas: list[dict]) -> str:
    return "\n".join(looks._linea_prenda(f"p{i}", p) for i, p in enumerate(prendas, 1))


def _faltas(respuesta: dict, prendas: list[dict]) -> list[dict]:
    por_ref = {f"p{i}": p["id"] for i, p in enumerate(prendas, 1)}
    faltan = []
    for f in respuesta.get("faltan") or []:
        if not isinstance(f, dict) or not str(f.get("que") or "").strip():
            continue
        combina = list(dict.fromkeys(por_ref[r] for r in (str(x).strip().lower() for x in f.get("combina") or [])
                                     if r in por_ref))
        faltan.append({"que": str(f["que"]).strip()[:80], "por_que": str(f.get("por_que") or "").strip()[:300],
                       "busqueda": " ".join(str(f.get("busqueda") or f["que"]).split()[:4])[:60],
                       "combina": combina[:4], "productos": []})
    return faltan[:MAX_FALTAN]


def _linea_producto(ref: str, p: dict) -> str:
    precio = f"{p['precio']:.2f}".replace(".", ",") if p.get("precio") is not None else "?"
    return f"{ref}: {tiendas.TIENDAS[p['tienda']]['nombre']} · {p['nombre']} · {p.get('color') or '?'} · {precio}"


def comprobar(armario: Armario) -> None:
    """ValueError si no hay bastante armario que analizar."""
    if len(armario.listar(("aprobada",))) < 3:
        raise ValueError("Aprueba al menos tres prendas para que haya algo que analizar")


async def analizar(armario: Armario, perfil: str = "", hoy: date | None = None, transport=None) -> dict:
    """Hace los tres pasos, guarda el resultado y lo devuelve. IAError/Saturado si Claude no contesta."""
    comprobar(armario)
    prendas = armario.listar(("aprobada",))
    hoy = hoy or date.today()
    bloque_perfil = looks.PERFIL.format(perfil) if perfil else ""
    respuesta = await ia._preguntar(None, INSTRUCCION_ANALISIS.format(
        prendas=_lineas(prendas), hoy=hoy.isoformat(), temporada=looks.temporada(hoy), perfil=bloque_perfil,
        max_faltan=MAX_FALTAN, max_sobran=MAX_SOBRAN))
    faltan = _faltas(respuesta, prendas)
    sobran = [{"que": str(s.get("que")).strip()[:80], "por_que": str(s.get("por_que") or "").strip()[:300]}
              for s in respuesta.get("sobran") or [] if isinstance(s, dict) and s.get("que")][:MAX_SOBRAN]

    # Las tiendas, de dos en dos faltas para no lanzar treinta peticiones a la vez
    encontrados = []
    for i in range(0, len(faltan), 2):
        encontrados += await asyncio.gather(*(tiendas.buscar(f["busqueda"], transport) for f in faltan[i:i + 2]))
    candidatos, bloques = {}, []
    for n, (f, productos) in enumerate(zip(faltan, encontrados), 1):
        lineas = []
        for p in productos:
            ref = f"c{len(candidatos) + 1}"
            candidatos[ref] = (n, p)
            lineas.append(_linea_producto(ref, p))
        bloques.append(f"{n}. {f['que']} ({f['por_que']})\n" + ("\n".join(lineas) or "(no se ha encontrado nada)"))

    if candidatos:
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
                    destino.append({**p, "por_que": str(x.get("por_que") or "").strip()[:200]})

    resultado = {"fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 "resumen": str(respuesta.get("resumen") or "").strip()[:400], "faltan": faltan, "sobran": sobran}
    armario.poner_ajuste("compras", json.dumps(resultado, ensure_ascii=False))
    return resultado
