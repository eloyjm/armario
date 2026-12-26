"""«Encuentra tu estilo»: un cuestionario con fotos para saber hacia dónde quiere ir Eloy.

Ronda 1: doce estilos muy distintos (ESTILOS). Eloy vota cada foto (sí, regular, no) y, si quiere, dice qué le gusta o
no (MOTIVOS y una nota). Con los votos, Claude prepara la ronda siguiente, más cerrada, con lo que va entendiendo; y
al final escribe «Hacia dónde quieres ir» en el perfil (campo `rumbo`), que usan los looks y «Qué te falta».

Las fotos las genera OpenAI sin fotos de referencia (images/generations, calidad baja, menos de 1 céntimo cada una), con un
modelo de su complexión; se guardan en `datos/estilo/`. El estado va en el ajuste «estilo»:
{"rondas": [{"estado": "pensando|generando|lista|error", "error": "", "lectura": "lo que Claude va entendiendo",
             "tarjetas": [{"id", "nombre", "descripcion", "prompt", "foto", "voto", "motivos", "nota"}]}]}
"""
import asyncio
import json
import logging
import re
import secrets
from pathlib import Path

import httpx

from . import fotos, ia
from .datos import Armario

log = logging.getLogger("armario.estilo")

ID_FOTO = re.compile(r"^[0-9a-f]{32}$")
VOTOS = ("si", "regular", "no")
MOTIVOS = ["Los colores", "El corte", "Una prenda", "Lo arreglado", "Lo llamativo", "Todo"]
POR_RONDA = 8
A_LA_VEZ = 4
MAX_NOTA = 200
MAX_RUMBO = 800

# (nombre, descripción para Eloy, prendas en inglés para el modelo de imagen)
ESTILOS = [
    ("Urbano oversize", "Sudadera ancha, vaquero baggy y zapatillas gordas",
     "an oversized washed grey hoodie, baggy light-blue jeans and chunky white sneakers"),
    ("Old money", "Jersey de punto fino, chino claro y mocasines",
     "a cream fine-knit polo sweater, pleated beige chinos, brown suede loafers and a slim leather belt"),
    ("Minimalista", "Básicos neutros, cortes limpios, sin logos",
     "a plain black crew-neck t-shirt, a charcoal unstructured overshirt, straight grey trousers and minimal white "
     "leather sneakers, no logos"),
    ("Workwear", "Chaqueta de trabajo, pantalón recio y botas",
     "a tan canvas chore jacket over a white tee, dark brown carpenter trousers and brown leather work boots"),
    ("Preppy", "Camisa oxford, jersey de pico y chinos",
     "a light-blue oxford shirt under a navy v-neck sweater, stone chinos and brown boat shoes"),
    ("Skater", "Camiseta ancha, pantalón cargo y zapatillas de skate",
     "a loose graphic t-shirt, olive baggy cargo trousers, a beanie and black suede skate shoes"),
    ("Escandinavo", "Tonos tierra suaves, abrigo largo, capas",
     "a long camel wool coat over an oatmeal knit sweater, wide ecru trousers and white sneakers"),
    ("Smart casual", "Americana sin forro, camiseta y pantalón de vestir",
     "an unstructured mid-grey blazer over a white t-shirt, tailored navy trousers and white leather sneakers"),
    ("Techwear", "Negro técnico, cortavientos y bolsillos",
     "a black technical shell jacket, black tapered cargo trousers with straps, a crossbody bag and black trail "
     "sneakers"),
    ("Años 90", "Chaqueta vaquera, colores vivos, vintage",
     "a vintage colour-block windbreaker in green and purple, a faded band t-shirt, loose stonewashed jeans and retro "
     "running sneakers"),
    ("Mediterráneo", "Lino, camisa abierta y alpargatas",
     "an open-collar white linen shirt with rolled sleeves, light sand linen trousers and navy espadrilles"),
    ("Gorpcore", "Forro polar, ropa de montaña en la ciudad",
     "a green fleece jacket with contrast panels, grey nylon hiking trousers and trail running shoes"),
]

PROMPT = """\
Full-body fashion lookbook photo of a man in his mid twenties, {cuerpo}short dark brown hair and light stubble, \
wearing {prendas}. Natural relaxed standing pose, neutral or slightly smiling closed-mouth expression. Plain \
light-grey studio background, soft warm light, realistic photo, the whole body visible from head to shoes. No text, \
no logos added."""

INSTRUCCION_RONDA = """\
Eres el estilista personal de un hombre joven que quiere encontrar un estilo que le guste más y renovar su armario. \
Le estás enseñando fotos de conjuntos y él dice si le gustan.
{perfil}
Lo que ha votado hasta ahora (sí / regular / no, lo que le pesa y lo que ha escrito):
{votos}

Prepara la ronda siguiente: {n} conjuntos que afinen hacia lo que le gusta. Mezcla variantes de lo que ha votado que \
sí (otro color, otro corte, más o menos arreglado), combinaciones entre esos estilos y uno o dos que tanteen algo \
cercano que aún no ha visto. Nada de lo que ya ha rechazado ni repetir uno igual.

Devuelve SOLO este JSON:
{{"lectura": "dos frases, hablándole de tú: lo que vas entendiendo de su gusto",
 "tarjetas": [{{"nombre": "2 o 4 palabras", "descripcion": "las prendas en una línea corta, en español", \
"prendas": "the same outfit in English for an image model: each garment with colour, fit and material, and the shoes"}}]}}\
"""

INSTRUCCION_RUMBO = """\
Eres el estilista personal de un hombre joven que quiere encontrar un estilo que le guste más y renovar su armario.
{perfil}
Esto es lo que ha votado al ver fotos de conjuntos (sí / regular / no, lo que le pesa y lo que ha escrito):
{votos}

Escribe hacia dónde quiere ir, hablándole de tú, para que otro estilista monte sus looks y le diga qué comprar: el \
estilo en pocas palabras, los colores, los cortes y holguras, las prendas clave y lo que evitar. Concreto, sin \
adornos, 600 caracteres como mucho. Lo que evitar, solo lo que él ha rechazado de verdad (un voto «no», lo que le pesa o lo que ha escrito): que le guste una foto no quiere decir que rechace todo lo que no sale en ella. Nada de reglas absolutas por un detalle (no «sin logos», sí «sin logos grandes» si es lo que ha dicho).

Devuelve SOLO este JSON: {{"rumbo": "el texto"}}\
"""


def carpeta(armario: Armario) -> Path:
    c = armario.carpeta / "estilo"
    c.mkdir(parents=True, exist_ok=True)
    return c


def leer(armario: Armario) -> dict:
    try:
        datos = json.loads(armario.ajuste("estilo", "{}"))
    except ValueError:
        datos = {}
    if not isinstance(datos, dict) or not isinstance(datos.get("rondas"), list):
        datos = {"rondas": []}
    return datos


def guardar(armario: Armario, estado: dict) -> None:
    armario.poner_ajuste("estilo", json.dumps(estado, ensure_ascii=False))


def _tarjeta(nombre: str, descripcion: str, prendas: str) -> dict:
    return {"id": secrets.token_hex(8), "nombre": nombre[:60], "descripcion": descripcion[:160], "prompt": prendas[:600],
            "foto": "", "voto": "", "motivos": [], "nota": ""}


def ronda_inicial() -> dict:
    return {"estado": "generando", "error": "", "lectura": "", "tarjetas": [_tarjeta(*e) for e in ESTILOS]}


def votar(armario: Armario, ronda: int, id: str, voto: str, motivos: list, nota: str) -> dict:
    """KeyError si no existe esa tarjeta."""
    estado = leer(armario)
    try:
        tarjeta = next(t for t in estado["rondas"][ronda]["tarjetas"] if t["id"] == id)
    except (IndexError, StopIteration):
        raise KeyError(id) from None
    tarjeta["voto"] = voto if voto in VOTOS else ""
    tarjeta["motivos"] = [m for m in MOTIVOS if m in (motivos or [])]
    tarjeta["nota"] = str(nota or "").strip()[:MAX_NOTA]
    guardar(armario, estado)
    return estado


def texto_votos(estado: dict) -> str:
    lineas = []
    for t in (t for r in estado["rondas"] for t in r["tarjetas"]):
        if t.get("voto"):
            extra = ", ".join(t.get("motivos") or [])
            lineas.append(f"- {t['nombre']} ({t['descripcion']}): {t['voto']}" + (f" · le pesa: {extra}" if extra else "")
                          + (f" · «{t['nota']}»" if t.get("nota") else ""))
    return "\n".join(lineas)


def hay_votos(estado: dict) -> bool:
    return any(t.get("voto") for r in estado["rondas"] for t in r["tarjetas"])


async def siguiente_ronda(estado: dict, perfil: str) -> dict:
    """Claude prepara la ronda siguiente con los votos. ia.IAError si no responde bien."""
    respuesta = await ia._preguntar(None, INSTRUCCION_RONDA.format(
        perfil=f"Su perfil:\n{perfil}\n" if perfil else "", votos=texto_votos(estado), n=POR_RONDA))
    tarjetas = [_tarjeta(str(t.get("nombre") or ""), str(t.get("descripcion") or ""), str(t.get("prendas") or ""))
                for t in respuesta.get("tarjetas") or [] if isinstance(t, dict) and t.get("prendas") and t.get("nombre")]
    if not tarjetas:
        raise ia.IAError("Claude no ha preparado la ronda; prueba otra vez.")
    return {"estado": "generando", "error": "", "lectura": str(respuesta.get("lectura") or "")[:400],
            "tarjetas": tarjetas[:POR_RONDA]}


async def rumbo(estado: dict, perfil: str) -> str:
    respuesta = await ia._preguntar(None, INSTRUCCION_RUMBO.format(
        perfil=f"Su perfil:\n{perfil}\n" if perfil else "", votos=texto_votos(estado)))
    texto = str(respuesta.get("rumbo") or "").strip()[:MAX_RUMBO]
    if not texto:
        raise ia.IAError("Claude no ha sabido resumir tu estilo; prueba otra vez.")
    return texto


def prompt(tarjeta: dict, perfil: dict) -> str:
    cuerpo = f"{perfil['complexion']} build (as described in Spanish), " if perfil.get("complexion") else ""
    return PROMPT.format(cuerpo=cuerpo, prendas=tarjeta["prompt"])


async def foto(armario: Armario, tarjeta: dict, perfil: dict, clave: str,
               transport: httpx.AsyncBaseTransport | None = None) -> str:
    """Genera la foto de una tarjeta y devuelve su id."""
    datos = {"model": ia.MODELO_IMAGEN, "prompt": prompt(tarjeta, perfil), "size": "1024x1536", "quality": "low",
             "n": 1}
    png, uso = await ia.imagen(datos, [], clave, transport)
    id = secrets.token_hex(16)
    (carpeta(armario) / f"{id}.jpg").write_bytes(await asyncio.to_thread(fotos.catalogo, png))
    log.info("Estilo: %s (%s tokens)", tarjeta["nombre"], uso.get("total_tokens"))
    return id


async def generar_fotos(armario: Armario, n: int, perfil: dict, clave: str,
                        transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Las fotos que le falten a la ronda `n`, de A_LA_VEZ en A_LA_VEZ; cada una se guarda en cuanto llega."""
    pendientes = [t for t in leer(armario)["rondas"][n]["tarjetas"] if not t["foto"]]
    turno, errores = asyncio.Semaphore(A_LA_VEZ), []

    async def una(tarjeta):
        async with turno:
            try:
                id = await foto(armario, tarjeta, perfil, clave, transport)
            except ia.IAError as e:
                errores.append(str(e))
                return
            estado = leer(armario)
            if n < len(estado["rondas"]):
                for t in estado["rondas"][n]["tarjetas"]:
                    if t["id"] == tarjeta["id"]:
                        t["foto"] = id
                guardar(armario, estado)

    await asyncio.gather(*(una(t) for t in pendientes))
    estado = leer(armario)
    if n < len(estado["rondas"]):
        ronda = estado["rondas"][n]
        falta = any(not t["foto"] for t in ronda["tarjetas"])
        ronda["estado"], ronda["error"] = ("error", errores[0] if errores else "Faltan fotos") if falta else ("lista", "")
        guardar(armario, estado)


def borrar(armario: Armario) -> None:
    for f in carpeta(armario).glob("*.jpg"):
        f.unlink()
    guardar(armario, {"rondas": []})


def recuperar(armario: Armario) -> None:
    """Al arrancar: la ronda que se estaba preparando cuando se paró la app queda con error, para repetirla."""
    estado = leer(armario)
    tocado = False
    for r in estado["rondas"]:
        if r.get("estado") in ("pensando", "generando"):
            r["estado"], r["error"] = "error", "Se interrumpió: vuelve a intentarlo"
            tocado = True
    if tocado:
        guardar(armario, estado)
