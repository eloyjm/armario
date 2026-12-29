"""«Cómo me queda»: una foto de Eloy con un look puesto, hecha por OpenAI con sus fotos de referencia y las fotos de
catálogo de las prendas y del reloj.

Las fotos de referencia (una de cuerpo entero y hasta tres de la cara) se suben desde el perfil y se guardan en
`datos/probador/` (cuerpo.jpg, cara-1.jpg…), ya reducidas. Mejor caras con expresión tranquila: el modelo copia (y
exagera) la sonrisa de las referencias. Cada look sale con una pose distinta (POSES, elegida por el título). Cada foto generada se guarda también ahí
(`<id de 32 hex>.jpg`) y su id va en el look (`probador`: {estado, foto, error}), así se paga una sola vez (unos 10
céntimos en calidad media). Se genera en segundo plano: el look pasa a «procesando» y la web lo vuelve a pedir.

En el look «un paso más» (looks.py) la prenda que no tiene va con la foto de su producto, que se descarga de la tienda
al hacer la foto: se le dice que coja solo esa prenda y no al modelo que la lleva ni lo demás de la foto.
"""
import asyncio
import hashlib
import logging
import re
import secrets
from pathlib import Path

import httpx

from . import fotos, ia, tiendas
from .datos import Armario

log = logging.getLogger("armario")
CARAS = ("cara-1", "cara-2", "cara-3")
REFERENCIAS = ("cuerpo", *CARAS)
ID_FOTO = re.compile(r"^[0-9a-f]{32}$")
LADO_REFERENCIA = 1024
LADO_PRENDA = 768
POSES = [
    "standing relaxed with both hands in his trouser pockets, weight on one leg",
    "walking towards the camera mid-step, arms swinging naturally",
    "body turned three-quarters, looking off to one side, one hand in a pocket",
    "adjusting the cuff of his sleeve, looking down at his wrist",
    "standing with arms relaxed at his sides, shoulders slightly angled to the camera",
    "one hand in a pocket and the other hanging loose, head slightly tilted",
]
ORDEN = {"arriba": 0, "conjunto": 0, "capa": 1, "abajo": 2, "calzado": 3, "accesorio": 4}

INSTRUCCION = """\
Photorealistic full-body photo of the man shown in the first {n_personales} images (same face, hairstyle, beard, skin \
tone and build; image 1 shows his body{caras}). {medidas}Keep his real proportions from image 1 (head size, torso and \
leg length): he is about 7 heads tall (an average-height man, not a fashion model of 8 heads), so a proportionally \
larger head, a longer torso and shorter legs than a catalogue model; do not elongate his legs. Pose: {pose}. NOT \
holding a phone, NOT a mirror selfie. Skin: {piel}keep exactly the skin tone of his face photos, with its warmth and \
light tan; never paler, whiter or cooler than in them. Expression: relaxed and natural, neutral or a slight closed-mouth smile, never a \
big toothy grin. Plain light-grey studio background, soft warm-neutral light (not cold or bluish), the whole body visible with free space above \
his head and below his shoes.

He wears exactly these clothes, shown in the next reference images in this order, keeping their colours, prints, \
logos, fabric and fit (oversize items look loose, wide trousers look wide):
{prendas}
{reloj}
Ignore the clothes he wears and any sunglasses, earphones or phone in images 1 to {n_personales}. Do not add any other \
garment, accessory, bag or jewellery that is not listed (his small earring may stay)."""


def carpeta(armario: Armario) -> Path:
    c = armario.carpeta / "probador"
    c.mkdir(parents=True, exist_ok=True)
    return c


def referencias(armario: Armario) -> dict[str, bool]:
    return {r: (carpeta(armario) / f"{r}.jpg").is_file() for r in REFERENCIAS}


def poner_referencias(armario: Armario, cuerpo: bytes | None, caras: list[bytes]) -> dict[str, bool]:
    """Guarda las fotos de referencia que lleguen (reducidas; las caras sustituyen a todas las anteriores).
    fotos.FotoError si alguna no es una foto."""
    listas = {}
    if cuerpo is not None:
        listas["cuerpo"] = fotos.para_ia(fotos.normalizar(cuerpo), lado=LADO_REFERENCIA)
    for i, cara in enumerate(caras[:len(CARAS)], 1):
        listas[f"cara-{i}"] = fotos.para_ia(fotos.normalizar(cara), lado=LADO_REFERENCIA)
    if caras:
        for sobra in CARAS[len(caras):]:
            (carpeta(armario) / f"{sobra}.jpg").unlink(missing_ok=True)
    for nombre, datos in listas.items():
        (carpeta(armario) / f"{nombre}.jpg").write_bytes(datos)
    return referencias(armario)


def pose(titulo: str) -> str:
    """La pose de un look: siempre la misma para el mismo look (al repetir la foto no cambia de golpe)."""
    return POSES[int(hashlib.md5(titulo.encode()).hexdigest(), 16) % len(POSES)]


def instruccion(prendas: list[dict], reloj: dict | None, perfil: dict, n_caras: int, titulo: str = "") -> str:
    """`prendas`: ya en orden (de dentro afuera y de arriba abajo); la imagen de cada una va detrás de las de Eloy."""
    n_personales = 1 + n_caras
    lineas = []
    for n, p in enumerate(prendas, n_personales + 1):
        f = p["ficha"]
        capa = (" (worn over the top layer exactly as in its picture: same neckline, closure and zip or no zip, never "
                "opened into a jacket if it is a pullover; the item below peeks out at the collar or hem)"
                if f.get("categoria") == "capa" else "")
        tienda = (", the garment as shown in this shop photo (take only that garment: ignore the model wearing it and "
                  "anything else in the picture)" if p.get("nueva") else "")
        lineas.append(f"- Image {n}: {f.get('nombre', '')} ({f.get('categoria', '')}){tienda}{capa}")
    linea_reloj = ""
    if reloj:
        linea_reloj = (f"- Image {n_personales + len(prendas) + 1}: the wristwatch, on his left wrist"
                       + (f" ({reloj['aspecto']})" if reloj.get("aspecto") else "") + ".")
    altura = perfil.get("altura", "").replace(",", ".").replace("m", "").strip()
    medidas = " ".join(x for x in [f"He is {altura} m tall." if altura else "",
                                   f"Build: {perfil['complexion']}." if perfil.get("complexion") else ""] if x)
    return INSTRUCCION.format(n_personales=n_personales,
                              caras=(f", image 2 his face up close" if n_caras == 1 else
                                     f", images 2 to {n_personales} his face up close" if n_caras else ""),
                              medidas=f"{medidas} " if medidas else "", pose=pose(titulo),
                              piel=f"as described by his stylist (in Spanish): «{perfil['piel']}»; " if perfil.get("piel") else "",
                              prendas="\n".join(lineas), reloj=linea_reloj)


async def _foto_tienda(url: str, transport: httpx.AsyncBaseTransport | None) -> bytes:
    """La foto del producto de la tienda (la prenda nueva del «paso más»), ya reducida. ValueError si no se puede
    descargar o no es una foto."""
    if not url.startswith("https://"):
        raise ValueError("Esta prenda no tiene una foto de la tienda que se pueda usar")
    try:
        async with httpx.AsyncClient(timeout=20, headers={"User-Agent": tiendas.UA}, transport=transport,
                                     follow_redirects=True) as c:
            r = await c.get(url)
            r.raise_for_status()
        return await asyncio.to_thread(fotos.para_ia, r.content, lado=LADO_PRENDA)
    except (httpx.HTTPError, fotos.FotoError):
        raise ValueError("No he podido descargar la foto de la tienda; prueba otra vez") from None


async def generar(armario: Armario, look: dict, perfil: dict, clave: str,
                  transport: httpx.AsyncBaseTransport | None = None) -> str:
    """Saca la foto del look puesto y devuelve su id. ValueError si faltan fotos de referencia o prendas."""
    refs = referencias(armario)
    if not refs["cuerpo"]:
        raise ValueError("Sube primero tu foto de cuerpo entero (en tu perfil)")
    por_id = {p["id"]: p for p in armario.listar(("aprobada",))}
    prendas = sorted([por_id[i] for i in look.get("prendas", []) if i in por_id and armario.ruta(i, "catalogo").is_file()],
                     key=lambda p: ORDEN.get(p["ficha"].get("categoria"), 5))
    if not prendas:
        raise ValueError("Las prendas de este look ya no están en el armario")
    paso, foto_nueva = look.get("paso"), None
    if paso:
        foto_nueva = await _foto_tienda((paso.get("producto") or {}).get("foto") or "", transport)
        nueva = {"nueva": True, "ficha": {"nombre": paso["producto"].get("nombre") or paso["que"],
                                          "categoria": paso.get("categoria", "")}}
        prendas = sorted([*prendas, nueva], key=lambda p: ORDEN.get(p["ficha"].get("categoria"), 5))
    reloj = armario.reloj((look.get("reloj") or {}).get("id") or "")
    if reloj and not (isinstance(reloj.get("catalogo"), str) and ID_FOTO.match(reloj["catalogo"])
                      and (armario.fotos_relojes / reloj["catalogo"]).is_file()):
        reloj = None
    caras = [r for r in CARAS if refs[r]]

    def preparar():
        imagenes = [(carpeta(armario) / f"{r}.jpg").read_bytes() for r in ["cuerpo", *caras]]
        imagenes += [foto_nueva if p.get("nueva") else
                     fotos.para_ia(armario.ruta(p["id"], "catalogo").read_bytes(), lado=LADO_PRENDA) for p in prendas]
        if reloj:
            imagenes.append(fotos.para_ia((armario.fotos_relojes / reloj["catalogo"]).read_bytes(), lado=LADO_PRENDA))
        return imagenes

    imagenes = await asyncio.to_thread(preparar)
    datos = {"model": ia.MODELO_IMAGEN, "prompt": instruccion(prendas, reloj, perfil, len(caras), look.get("titulo", "")),
             "size": "1024x1536", "quality": "medium", "n": "1"}
    png, uso = await ia.imagen(datos, [("image[]", (f"{n}.jpg", d, "image/jpeg")) for n, d in enumerate(imagenes, 1)],
                               clave, transport)
    id = secrets.token_hex(16)
    (carpeta(armario) / f"{id}.jpg").write_bytes(await asyncio.to_thread(fotos.catalogo, png))
    log.info("Cómo me queda: %s (%s tokens)", look.get("titulo"), uso.get("total_tokens"))
    return id


def borrar_foto(armario: Armario, look: dict) -> None:
    foto = (look.get("probador") or {}).get("foto")
    if isinstance(foto, str) and ID_FOTO.match(foto):
        (carpeta(armario) / f"{foto}.jpg").unlink(missing_ok=True)


def recuperar(armario: Armario) -> None:
    """Al arrancar: lo que se estaba generando cuando se paró la app se marca como error, para poder repetirlo."""
    for g in armario.listar_looks(limite=200):
        tocado = False
        for l in g["resultado"].get("looks") or []:
            if (l.get("probador") or {}).get("estado") == "procesando":
                l["probador"] = {**l["probador"], "estado": "error", "error": "Se interrumpió: vuelve a pedirla"}
                tocado = True
        if tocado:
            armario.cambiar_look(g["id"], g["resultado"])
