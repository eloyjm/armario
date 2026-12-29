"""Otras correas para un reloj: Claude propone unas cuantas que le irían bien y OpenAI redibuja la foto de catálogo
con cada una, sin tocar la caja ni la esfera.

Se pide desde la ficha del reloj (de pulsera y con foto de catálogo) y se hace en segundo plano: primero las
propuestas (Claude, con la suscripción; no cuesta nada) y después las imágenes de una en una (OpenAI, unos céntimos
cada una), guardando cada una en cuanto está para que la web la enseñe. Todo va en la ficha del reloj, en `correas`:
{"estado": "procesando" | "lista" | "error", "error", "propuestas": [{"nombre", "material", "color", "porque",
"ancho_mm", "precio", "descripcion_en", "foto" (id de la imagen en datos/relojes/ o "") , "error"}]}. Al repetir, las
imágenes anteriores se borran. Desde una propuesta se puede apuntar la correa en la lista de deseos, con su imagen.
"""
import asyncio
import logging

import httpx

from . import deseos, fotos, ia, perfil
from .datos import Armario
from .relojes import ID_FOTO

log = logging.getLogger("armario")
CUANTAS = 4
LADO_FOTO = 1024

INSTRUCCION = """\
Eres el asesor de estilo de Eloy. La foto es su reloj {nombre}{ficha}. Propón {n} correas o brazaletes distintos de \
los que lleva ahora que le quedarían mejor o que le darían otro aire, variados (p. ej. una de piel, una metálica o \
de malla, una de tela o caucho…, según lo que pida el reloj), pensando en la caja, la esfera y el estilo del reloj y \
en cómo viste Eloy:
{perfil}
Devuelve SOLO un objeto JSON {{"propuestas": [...]}} con {n} objetos, cada uno con:
- "nombre": la correa en pocas palabras, en español (p. ej. «Piel marrón tabaco con poco relleno»).
- "material": piel, ante, acero, malla milanesa, NATO, caucho, tela…
- "color": el color, en español.
- "porque": una frase de por qué le queda bien a este reloj (y, si viene al caso, con qué ropa).
- "ancho_mm": el ancho entre asas en mm si se conoce el modelo con seguridad; si no, null.
- "precio": cuánto cuesta más o menos una correa así de buena calidad, en texto (p. ej. «20–40 €»).
- "descripcion_en": the strap described in English for an image editor, precise about material, colour, texture, \
stitching, thickness, tapering and buckle or clasp (e.g. "tobacco-brown smooth calf leather strap, low padding, \
tone-on-tone stitching, slight taper, polished steel pin buckle").
"""

INSTRUCCION_IMAGEN = """\
Edit this product photo of a wristwatch: replace ONLY the strap or bracelet with this one: {descripcion}. \
Keep everything else exactly identical: the case, bezel, crown, lugs, dial, hands, indices, every printed text and \
logo on the dial, the crystal, the lighting, the white background, the framing and the size and position of the watch. \
The new strap attaches naturally to the same lugs, with a realistic width for this case, and runs straight up and \
down out of the top and bottom edges of the image like the current one. Photorealistic catalog photo, no text added.\
"""


def _texto(d: dict, k: str, n: int) -> str:
    return str(d.get(k) or "").strip()[:n]


def limpiar(respuesta: dict) -> list[dict]:
    """Las propuestas de Claude con los tipos en su sitio. ia.IAError si no hay ninguna que valga."""
    salida = []
    for p in (respuesta.get("propuestas") or [])[:CUANTAS]:
        if not isinstance(p, dict) or not _texto(p, "nombre", 80) or not _texto(p, "descripcion_en", 600):
            continue
        ancho = p.get("ancho_mm")
        ancho = int(ancho) if isinstance(ancho, (int, float)) and 8 <= ancho <= 30 else None
        salida.append({"nombre": _texto(p, "nombre", 80), "material": _texto(p, "material", 40),
                       "color": _texto(p, "color", 40), "porque": _texto(p, "porque", 300), "ancho_mm": ancho,
                       "precio": _texto(p, "precio", 40), "descripcion_en": _texto(p, "descripcion_en", 600),
                       "foto": "", "error": ""})
    if not salida:
        raise ia.IAError("Claude no ha propuesto ninguna correa; prueba otra vez")
    return salida


def instruccion(reloj: dict, perfil_texto: str) -> str:
    datos = [f"{k}: {reloj[c]}" for c, k in (("marca", "marca"), ("modelo", "modelo"), ("material", "caja y correa"),
                                             ("aspecto", "aspecto")) if reloj.get(c)]
    return INSTRUCCION.format(nombre=f"«{reloj.get('nombre') or reloj.get('modelo') or ''}»",
                              ficha=f" ({'; '.join(datos)})" if datos else "", n=CUANTAS,
                              perfil=perfil_texto or "- (sin perfil)")


def disponible(reloj: dict | None) -> bool:
    return bool(reloj) and reloj.get("alta") == "aprobado" and reloj.get("tipo") == "pulsera" \
        and isinstance(reloj.get("catalogo"), str) and bool(ID_FOTO.match(reloj["catalogo"]))


def borrar_fotos(armario: Armario, correas: dict | None) -> None:
    for p in (correas or {}).get("propuestas") or []:
        if isinstance(p.get("foto"), str) and ID_FOTO.match(p["foto"]):
            (armario.fotos_relojes / p["foto"]).unlink(missing_ok=True)


def pedir(armario: Armario, id: str) -> dict:
    """Marca el reloj como «procesando» (borrando las propuestas anteriores). KeyError si no existe o no vale;
    ValueError si ya se están haciendo."""
    r = armario.reloj(id)
    if not disponible(r):
        raise KeyError(id)
    if (r.get("correas") or {}).get("estado") == "procesando":
        raise ValueError("Ya se están preparando")
    borrar_fotos(armario, r.get("correas"))
    armario.cambiar_reloj(id, correas={"estado": "procesando", "error": "", "propuestas": []})
    return armario.reloj(id)


async def generar(armario: Armario, id: str, clave: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Las propuestas y luego sus imágenes, guardando cada paso. No lanza: los fallos quedan en la ficha."""
    def poner(**cambios):
        r = armario.reloj(id)
        if r is None:   # lo han borrado mientras
            return False
        armario.cambiar_reloj(id, correas={**(r.get("correas") or {}), **cambios})
        return True

    try:
        r = armario.reloj(id)
        foto = await asyncio.to_thread(fotos.para_ia, (armario.fotos_relojes / r["catalogo"]).read_bytes())
        propuestas = limpiar(await ia._preguntar(foto, instruccion(r, perfil.texto(perfil.leer(armario)))))
        if not poner(propuestas=propuestas):
            return
        for n, p in enumerate(propuestas):
            datos = {"model": ia.MODELO_IMAGEN, "prompt": INSTRUCCION_IMAGEN.format(descripcion=p["descripcion_en"]),
                     "size": "1024x1024", "quality": "medium", "n": "1"}
            try:
                png, uso = await ia.imagen(datos, [("image", ("reloj.jpg", foto, "image/jpeg"))], clave, transport)
                p["foto"] = armario.foto_reloj(await asyncio.to_thread(fotos.catalogo, png))
                log.info("Correa «%s» para %s (%s tokens)", p["nombre"], id, uso.get("total_tokens"))
            except ia.SinSaldo:
                raise
            except ia.IAError as e:
                p["error"] = str(e)
            if not poner(propuestas=propuestas):
                borrar_fotos(armario, {"propuestas": propuestas})
                return
        poner(estado="lista")
    except ia.IAError as e:
        poner(estado="error", error=str(e))
    except Exception:   # noqa: BLE001 — que no se quede «procesando» para siempre
        log.exception("Correas de %s", id)
        poner(estado="error", error="Ha fallado algo; prueba otra vez")


def a_deseos(armario: Armario, id: str, n: int) -> dict:
    """Apunta la correa `n` en la lista de deseos (entre los relojes), con su imagen. KeyError si no existe."""
    r = armario.reloj(id)
    propuestas = ((r or {}).get("correas") or {}).get("propuestas") or []
    if not 0 <= n < len(propuestas):
        raise KeyError(n)
    p = propuestas[n]
    ruta = armario.fotos_relojes / p["foto"] if ID_FOTO.match(p.get("foto") or "") else None
    detalle = " · ".join(x for x in (p.get("porque"), f"{p['ancho_mm']} mm entre asas" if p.get("ancho_mm") else "",
                                     p.get("precio")) if x)
    return deseos.anadir(armario, {"tipo": "reloj", "titulo": f"Correa: {p['nombre']}", "detalle": detalle,
                                   "nota": f"Para el {r.get('nombre') or r.get('modelo') or 'reloj'}"},
                         ruta.read_bytes() if ruta and ruta.is_file() else None)


def recuperar(armario: Armario) -> None:
    """Al arrancar: lo que se estaba haciendo cuando se paró la app queda como error, para poder repetirlo."""
    for r in armario.relojes():
        c = r.get("correas") or {}
        if c.get("estado") == "procesando":
            armario.cambiar_reloj(r["id"], correas={**c, "estado": "error", "error": "Se interrumpió: vuelve a pedirlas"})

