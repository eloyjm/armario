"""Las dos IA del armario: Gemini describe la prenda (gratis) y OpenAI la redibuja como foto de catálogo (de pago).

Gemini mira la foto tal cual llega y devuelve la ficha: cuánto hay que girarla para que quede derecha, tipo, colores,
corte, textos literales y una descripción en inglés de dónde está cada elemento. Esa descripción va dentro de las
instrucciones de la imagen: sin ella, gpt-image-2 dibujó una franja al revés en la primera prueba (la foto venía de
lado) e inventó el texto de un escudo.
"""
import base64
import json

import httpx

MODELO_FICHA = "gemini-3.5-flash"
# Si el principal está saturado o sin cuota (la clave gratuita tiene un cupo diario por modelo), los de reserva
MODELOS_RESERVA = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
MODELO_IMAGEN = "gpt-image-2"
URL_GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"
URL_OPENAI = "https://api.openai.com/v1/images/edits"

TIPOS = ["camiseta", "polo", "camisa", "sudadera", "jersey", "chaqueta", "abrigo", "chaleco", "pantalón", "vaqueros",
         "pantalón corto", "chándal", "ropa de deporte", "bañador", "zapatillas", "zapatos", "botas", "sandalias",
         "cinturón", "gorra", "gafas", "bolso", "bufanda", "otro"]
CATEGORIAS = ["arriba", "abajo", "capa", "calzado", "accesorio", "conjunto"]
TEMPORADAS = ["verano", "entretiempo", "invierno", "todo el año"]

INSTRUCCION_GIRO = """\
Mira esta foto de una prenda (o calzado o accesorio). Devuelve SOLO un objeto JSON {"rotacion": N}, donde N son los \
grados en sentido horario que hay que girar la foto para que la prenda quede derecha (cuello o cintura arriba; \
calzado con la suela abajo): 0, 90, 180 o 270.\
"""

INSTRUCCION_FICHA = f"""\
Eres el catalogador de un armario personal. Esta foto de una prenda (o calzado o accesorio) ya está derecha. \
Devuelve SOLO un objeto JSON con estas claves:
- "nombre": nombre corto en español para reconocerla, con tipo, color y lo que la distingue (p. ej. «Polo rojo Brave \
Soul», «Vaqueros azul claro rectos»).
- "tipo": uno de {json.dumps(TIPOS, ensure_ascii=False)}.
- "categoria": una de {json.dumps(CATEGORIAS, ensure_ascii=False)} (capa = lo que va encima: chaqueta, abrigo, \
chaleco, sudadera abierta).
- "color_principal": en español, preciso (rojo, azul marino, gris jaspeado, beige…).
- "colores_secundarios": lista en español.
- "estampado": liso, rayas, cuadros, logo, gráfico, letras, estampado floral, camuflaje, otro.
- "tejido": algodón, piqué, punto, vaquero, lino, lana, poliéster técnico, cuero, ante… (lo que se aprecie).
- "corte": la silueta como se ve en la foto, sin suponer la habitual de ese tipo de prenda: compara el ancho del \
cuerpo con su largo y el largo de las mangas (p. ej. «corto y holgado: el cuerpo es más ancho que largo», «oversize», \
«slim», «recto», «pernera ancha»).
- "formalidad": 1 (deporte o casa) a 5 (traje).
- "abrigo": 1 (muy fresco) a 5 (muy abrigado).
- "proporcion": solo para prendas de arriba y capas, el ancho del cuerpo (de costado a costado, sin mangas) dividido \
por su largo (del hombro al bajo), medido en la foto, con un decimal (p. ej. 0.8 una camiseta normal, 1.2 una corta \
y ancha); para el resto, null.
- "temporada": una de {json.dumps(TEMPORADAS, ensure_ascii=False)}.
- "textos": lista con todos los textos visibles, copiados literalmente (respeta mayúsculas y números).
- "descripcion_en": en inglés, una descripción precisa para que un modelo de imagen la redibuje sin inventar nada: \
tipo de prenda; silueta y proporciones medidas en la foto, sin suponer las habituales de ese tipo de prenda (p. ej. \
«cropped boxy fit: the body is about 1.3 times wider than it is long; sleeves reach the elbow»); color exacto, tejido, y la \
posición de cada elemento (franjas y su dirección, logos, escudos, bordados, bolsillos, botones, cremalleras, textos) \
tal como se ve en esta foto, desde el punto de vista de quien mira («viewer's left/right»).
Si algo no se distingue, dilo en lugar de inventarlo.\
"""

INSTRUCCION_IMAGEN = """\
Turn this photo into a clean e-commerce catalog product photo of this exact item: {presentacion}, centered, on a \
pure white background (#FFFFFF) with a soft natural shadow. No person, no mannequin, no hanger, no props.
Item description, follow it exactly: {descripcion}
{textos}Match the silhouette and proportions of the item in the photo exactly, even if they are unusual (cropped, \
boxy, oversized, very wide or very long): do not make it look like a standard fit. Keep the exact colour, fabric and \
every detail. Do not add, remove or invent any text, logo or detail.\
"""
PRESENTACION_ROPA = "perfectly ironed and smooth, front view, flat lay"
PRESENTACION_ESPALDA = "perfectly ironed and smooth, back view (the back of the item facing the camera), flat lay"
PRESENTACION_OBJETO = "clean and neatly arranged, in the angle that shows it best (for shoes, the pair side by side)"


class IAError(Exception):
    """La IA no ha podido contestar; el mensaje se enseña tal cual en la web."""


class Saturado(IAError):
    """Límite de uso o servicio saturado: se reintenta más tarde."""


class SinSaldo(IAError):
    """OpenAI sin saldo o con la clave mal: no tiene sentido seguir con la cola hasta que se arregle."""


def _json(texto: str) -> dict:
    texto = texto.strip()
    if texto.startswith("```"):
        texto = texto.strip("`").removeprefix("json").strip()
    try:
        datos = json.loads(texto)
    except ValueError:
        raise IAError("Gemini no ha devuelto una respuesta válida.") from None
    if not isinstance(datos, dict):
        raise IAError("Gemini no ha devuelto una respuesta válida.")
    return datos


def _proporcion(v) -> float | None:
    try:
        v = round(float(v), 1)
    except (TypeError, ValueError):
        return None
    return v if 0.3 <= v <= 3 else None


def _limpiar_ficha(d: dict) -> dict:
    """Deja la ficha con valores de las listas cerradas y números en su rango (lo que no encaja, a «otro» o nada)."""
    def entero(v, defecto):
        try:
            return min(5, max(1, int(v)))
        except (TypeError, ValueError):
            return defecto
    lista = lambda v: [str(x).strip() for x in v if str(x).strip()] if isinstance(v, list) else []
    return {
        "nombre": str(d.get("nombre") or "Prenda sin nombre").strip()[:80],
        "tipo": d.get("tipo") if d.get("tipo") in TIPOS else "otro",
        "categoria": d.get("categoria") if d.get("categoria") in CATEGORIAS else "arriba",
        "color_principal": str(d.get("color_principal") or "").strip()[:40],
        "colores_secundarios": lista(d.get("colores_secundarios"))[:6],
        "estampado": str(d.get("estampado") or "").strip()[:40],
        "tejido": str(d.get("tejido") or "").strip()[:40],
        "corte": str(d.get("corte") or "").strip()[:60],
        "formalidad": entero(d.get("formalidad"), 2),
        "abrigo": entero(d.get("abrigo"), 2),
        "proporcion": _proporcion(d.get("proporcion")),
        "temporada": d.get("temporada") if d.get("temporada") in TEMPORADAS else "todo el año",
        "textos": lista(d.get("textos"))[:10],
        "descripcion_en": str(d.get("descripcion_en") or "").strip()[:2000],
    }


async def _gemini(foto: bytes | None, instruccion: str, clave: str, modelo: str, transport,
                  temperatura: float = 0) -> dict:
    partes = [{"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(foto).decode()}}] if foto else []
    cuerpo = {"contents": [{"role": "user", "parts": [*partes, {"text": instruccion}]}],
              "generationConfig": {"temperature": temperatura, "responseMimeType": "application/json"}}
    try:
        async with httpx.AsyncClient(timeout=120, transport=transport) as c:
            r = await c.post(URL_GEMINI.format(modelo=modelo), headers={"x-goog-api-key": clave}, json=cuerpo)
    except httpx.HTTPError as e:
        raise Saturado(f"No se ha podido contactar con Gemini ({type(e).__name__}).") from None
    if r.status_code in (429, 500, 503):
        raise Saturado(f"Gemini no está disponible ahora mismo ({r.status_code}).")
    if r.status_code in (401, 403) or (r.status_code == 400 and "API_KEY" in r.text):
        raise IAError("Gemini rechaza la clave (ARMARIO_GEMINI_CLAVE).")
    if r.status_code != 200:
        raise IAError(f"Gemini ha respondido con un error ({r.status_code}).")
    partes = ((r.json().get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    return _json("".join(p.get("text", "") for p in partes))


async def _preguntar(foto: bytes | None, instruccion: str, clave: str, transport, temperatura: float = 0) -> dict:
    """Con el modelo principal saturado, prueba con los de reserva, en orden. Sin `foto`, la pregunta es solo de
    texto."""
    if not clave:
        raise IAError("Falta la clave de Gemini (ARMARIO_GEMINI_CLAVE).")
    modelos = [MODELO_FICHA, *MODELOS_RESERVA]
    for modelo in modelos:
        try:
            return await _gemini(foto, instruccion, clave, modelo, transport, temperatura)
        except Saturado:
            if modelo == modelos[-1]:
                raise


async def girar(foto: bytes, clave: str, transport: httpx.AsyncBaseTransport | None = None) -> int:
    """Grados en sentido horario para poner la prenda derecha. Va aparte de la ficha: describiendo una foto de lado,
    Gemini confundía la izquierda y la derecha de la prenda."""
    rot = (await _preguntar(foto, INSTRUCCION_GIRO, clave, transport)).get("rotacion")
    return rot if rot in (0, 90, 180, 270) else 0


async def describir(foto: bytes, clave: str, transport: httpx.AsyncBaseTransport | None = None) -> dict:
    """Ficha de la prenda (ver INSTRUCCION_FICHA). `foto`: ya derecha."""
    return _limpiar_ficha(await _preguntar(foto, INSTRUCCION_FICHA, clave, transport))


def instrucciones(ficha: dict, indicacion: str = "", espalda: bool = False) -> str:
    """`espalda`: la foto es de la parte de atrás y `ficha` es la descripción de esa foto (ver proceso)."""
    objeto = ficha.get("categoria") in ("calzado", "accesorio")
    textos = ficha.get("textos") or []
    linea_textos = ("Copy these texts literally, with the same spelling and in the same places: "
                    + "; ".join(f'"{t}"' for t in textos) + ".\n") if textos else ""
    descripcion = ficha.get("descripcion_en") or ficha.get("nombre", "")
    if ficha.get("proporcion") and ficha.get("categoria") in ("arriba", "capa"):
        descripcion += (f" Proportions: the body (without sleeves) is {ficha['proporcion']} times as wide as it is long"
                        f"{', a cropped boxy fit' if ficha['proporcion'] >= 1 else ''}.")
    presentacion = PRESENTACION_ESPALDA if espalda else PRESENTACION_OBJETO if objeto else PRESENTACION_ROPA
    texto = INSTRUCCION_IMAGEN.format(presentacion=presentacion,
                                      descripcion=descripcion,
                                      textos=linea_textos)
    if indicacion.strip():
        texto += f"\nCorrection requested by the owner (in Spanish), apply it: {indicacion.strip()}"
    return texto


def tamano(ficha: dict) -> str:
    return "1024x1024" if ficha.get("categoria") in ("calzado", "accesorio") else "1024x1536"


async def planchar(foto: bytes, ficha: dict, clave: str, indicacion: str = "",
                   transport: httpx.AsyncBaseTransport | None = None, espalda: bool = False) -> tuple[bytes, dict]:
    """Foto de catálogo (PNG) y el uso de tokens que ha cobrado OpenAI. `foto`: JPEG ya derecho."""
    if not clave:
        raise SinSaldo("Falta la clave de OpenAI (ARMARIO_OPENAI_CLAVE).")
    datos = {"model": MODELO_IMAGEN, "prompt": instrucciones(ficha, indicacion, espalda), "size": tamano(ficha),
             "quality": "medium", "n": "1"}
    try:
        async with httpx.AsyncClient(timeout=300, transport=transport) as c:
            r = await c.post(URL_OPENAI, headers={"Authorization": f"Bearer {clave}"}, data=datos,
                             files={"image": ("prenda.jpg", foto, "image/jpeg")})
    except httpx.HTTPError as e:
        raise Saturado(f"No se ha podido contactar con OpenAI ({type(e).__name__}).") from None
    error = (r.json().get("error") or {}) if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code == 401 or error.get("code") == "invalid_api_key":
        raise SinSaldo("OpenAI rechaza la clave (ARMARIO_OPENAI_CLAVE).")
    if error.get("code") in ("insufficient_quota", "billing_hard_limit_reached"):
        raise SinSaldo("La cuenta de OpenAI no tiene saldo: recárgala en platform.openai.com → Billing.")
    if r.status_code in (429, 500, 502, 503):
        raise Saturado(f"OpenAI no está disponible ahora mismo ({r.status_code}).")
    if r.status_code == 400 and error.get("code") == "moderation_blocked":
        raise IAError("OpenAI ha rechazado la foto por su filtro de contenido.")
    if r.status_code != 200:
        raise IAError(f"OpenAI ha respondido con un error ({r.status_code}): {error.get('message', '')[:200]}")
    cuerpo = r.json()
    try:
        imagen = base64.b64decode(cuerpo["data"][0]["b64_json"])
    except (KeyError, IndexError, TypeError, ValueError):
        raise IAError("OpenAI no ha devuelto ninguna imagen.") from None
    return imagen, cuerpo.get("usage") or {}
