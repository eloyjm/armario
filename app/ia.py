"""Las dos IA del armario: Claude describe la prenda o identifica el reloj (con la suscripción, ver claude.py) y
OpenAI lo redibuja como foto de catálogo (de pago).

Claude mira la foto tal cual llega y devuelve la ficha: cuánto hay que girarla para que quede derecha, tipo, colores,
corte, textos literales y una descripción en inglés de dónde está cada elemento. Esa descripción va dentro de las
instrucciones de la imagen: sin ella, gpt-image-2 dibujó una franja al revés en la primera prueba (la foto venía de
lado) e inventó el texto de un escudo.
"""
import base64
import json
import logging

import httpx

log = logging.getLogger("armario")

MODELO_IMAGEN = "gpt-image-2"
URL_OPENAI = "https://api.openai.com/v1/images/edits"
URL_OPENAI_NUEVA = "https://api.openai.com/v1/images/generations"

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

INSTRUCCION_GIRO_RELOJ = """\
Mira esta foto de un reloj. Devuelve SOLO un objeto JSON {"rotacion": N}, donde N son los grados en sentido horario \
que hay que girar la foto para que la esfera quede derecha (las 12 arriba): 0, 90, 180 o 270.\
"""

TIPOS_RELOJ = ["pulsera", "bolsillo", "sobremesa"]
MOVIMIENTOS = ["manual", "automatico", "cuarzo", "desconocido"]
CATEGORIAS_RELOJ = ["vestir", "deportivo", "cronografo", "buceo", "militar", "bolsillo", "joya", "sobremesa", "otro"]
ESTADOS_RELOJ = ["parado", "mal", "anda", "sin_revisar"]
DESTINOS_RELOJ = ["coleccion", "uso", "vender", "decidir"]
INTERES = ["alto", "medio", "bajo"]

# Lo que lee el estilista de los looks para elegir reloj (no ve las fotos): sin esto se inventaba cómo era
ASPECTO = ("en español, una frase corta (25 palabras como mucho) de cómo se ve puesto para combinarlo con ropa, solo "
           "con lo que se ve. Empieza por si resulta discreto, elegante, deportivo o llamativo, y sigue con el tamaño "
           "aparente de la caja, los colores de la caja, la esfera y la correa o el brazalete, y lo que destaque "
           "(p. ej. «Deportivo y llamativo: caja grande de acero, esfera negra con subesferas y toques rojos, brazalete "
           "de acero»).")

INSTRUCCION_RELOJ = f"""\
Eres un relojero tasador. Estas fotos son de un mismo reloj de la colección familiar de Eloy (la primera es la \
principal; puede haber otras de la trasera, el movimiento o el cierre). Identifícalo y valóralo con lo que se ve, sin \
inventar: si algo no se distingue, dilo. Devuelve SOLO un objeto JSON con estas claves:
- "nombre": cómo reconocerlo en una lista, corto (p. ej. «Seiko Kinetic negro», «Omega dorado de cuerda»).
- "marca", "modelo", "referencia", "calibre": lo que se lea o se deduzca (con «probable» si no es seguro; "" si no).
- "tipo": uno de {json.dumps(TIPOS_RELOJ)}.
- "movimiento": uno de {json.dumps(MOVIMIENTOS)}.
- "anio": época o año aproximado (p. ej. «años 70», «actual»).
- "material": la caja y la correa o brazalete (p. ej. «Acero con brazalete de acero»).
- "categoria": una de {json.dumps(CATEGORIAS_RELOJ)}.
- "interes": interés para un coleccionista, uno de {json.dumps(INTERES)}.
- "estado": uno de {json.dumps(ESTADOS_RELOJ)} (desde una foto casi siempre «sin_revisar»; «anda» solo si es evidente).
- "destino": uno de {json.dumps(DESTINOS_RELOJ)}: colección si tiene valor o historia, uso si es para diario, decidir \
si no está claro.
- "resumen": una o dos frases: qué es y qué lo hace especial.
- "aspecto": {ASPECTO}
- "estado_visible": cómo se ve (esfera, cristal, caja, correa).
- "razon_destino": una frase sobre el destino.
- "valor_min", "valor_max": euros que vale hoy, tal como está, en el mercado de segunda mano en España (números).
- "valor_revisado_min", "valor_revisado_max": lo que valdría revisado y a punto.
- "coste_min", "coste_max": euros que costaría ponerlo a punto en un relojero.
- "razon_valor": de dónde sale el valor (a qué precios se venden modelos así).
- "tareas": lista de lo que hay que hacerle (pila, revisión, cristal, correa, limpieza…), cada una en una frase.
- "alertas": lo que hay que comprobar antes de nada (autenticidad, no pulir la caja, oro o chapado…); lista, puede \
estar vacía.
- "pistas": en qué te basas para identificarlo (textos de la esfera, forma, calibre…).
- "confianza": "alta", "media" o "baja".
- "fotos_que_faltan": qué fotos ayudarían a afinar (p. ej. «Trasera», «Movimiento»); lista.
- "textos": los textos de la esfera, copiados literalmente (marca, modelo, «AUTOMATIC», «SWISS MADE»…).
- "descripcion_en": en inglés, una descripción precisa de la primera foto para que un modelo de imagen lo redibuje \
sin inventar nada: forma y color de la caja y el bisel, color y acabado de la esfera, índices, agujas, ventanas de \
fecha o subesferas, corona y pulsadores, y la correa o el brazalete (material, color, eslabones o costuras).\
"""

EQUIPACIONES = ["local", "visitante", "tercera", "portero", "entrenamiento", "otra"]
VERSIONES = ["jugador", "aficionado", "desconocida"]

INSTRUCCION_CAMISETA = f"""\
Eres un experto en camisetas de fútbol. Estas fotos son de una camiseta original de la colección de Eloy (la primera, \
el delantero; si hay otra, la espalda). Identifícala con lo que se ve (escudo, patrocinador, marca, diseño, parches, \
dorsal) y lo que sepas de las equipaciones de cada temporada, sin inventar: si algo no es seguro, dilo con «probable» \
o déjalo vacío. Devuelve SOLO un objeto JSON con estas claves:
- "club": el equipo o la selección, con su nombre habitual en España (p. ej. «Sevilla FC», «España», «Boca Juniors»).
- "seleccion": true si es de una selección nacional; false si es de un club.
- "temporada": la temporada (p. ej. «2005/06») o el año del torneo en selecciones (p. ej. «2010»).
- "equipacion": una de {json.dumps(EQUIPACIONES)}.
- "version": una de {json.dumps(VERSIONES)} (la de jugador es la de partido, más ajustada y con tejido técnico).
- "marca": el fabricante (Adidas, Nike, Kappa, Joma…).
- "patrocinador": el del pecho, literal.
- "dorsal": el número de la espalda, como texto ("" si no se ve o no lleva).
- "jugador": el nombre de la espalda, literal ("" si no lleva).
- "competicion": la que indiquen los parches (Liga, Champions, UEFA, Mundial…), o "".
- "resumen": una o dos frases: qué camiseta es y qué la hace especial (un título, un jugador, un diseño recordado).
- "valor_min", "valor_max": euros que vale hoy en el mercado de segunda mano en España, en buen estado (números).
- "razon_valor": de dónde sale el valor (a qué precios se venden camisetas así).
- "confianza": "alta", "media" o "baja".\
"""

INSTRUCCION_ASPECTO = f"""\
Mira esta foto de un reloj. Devuelve SOLO un objeto JSON {{"aspecto": "…"}}, donde aspecto es {ASPECTO}\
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
PRESENTACION_RELOJ = ("front view of the watch, dial facing the camera and perfectly straight (12 o'clock at the top), "
                      "close-up framing whatever the framing of the photo: the case large and centred, about 55% of the "
                      "image width, and the strap or bracelet running straight up and down out of the top and bottom "
                      "edges of the image, so its full length, buckle and ends are not shown; clean and well "
                      "lit, without dust, smudges or reflections on the crystal, but keeping its real design and finish")
PRESENTACION_BOLSILLO = ("front view of the pocket watch, dial facing the camera and perfectly straight (12 o'clock at "
                         "the top, the crown and bow at the top), with its chain or lid only if the photo shows them; it "
                         "has no strap or bracelet, do not add one; clean and well lit, without dust, smudges or "
                         "reflections on the crystal, but keeping its real design and finish")


class IAError(Exception):
    """La IA no ha podido contestar; el mensaje se enseña tal cual en la web."""


class Saturado(IAError):
    """Límite de uso o servicio saturado: se reintenta más tarde."""


class SinSaldo(IAError):
    """OpenAI sin saldo o con la clave mal: no tiene sentido seguir con la cola hasta que se arregle."""


def _json(texto: str) -> dict:
    """El objeto JSON de la respuesta, aunque venga entre comillas de código o con alguna frase alrededor."""
    inicio, fin = texto.find("{"), texto.rfind("}")
    try:
        datos = json.loads(texto[inicio:fin + 1] if 0 <= inicio < fin else texto)
    except ValueError:
        log.warning("Respuesta de Claude que no es JSON: %.300s", texto)
        raise IAError("Claude no ha devuelto una respuesta válida.") from None
    if not isinstance(datos, dict):
        raise IAError("Claude no ha devuelto una respuesta válida.")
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
        "corte": _corto(str(d.get("corte") or ""), 120),
        "formalidad": entero(d.get("formalidad"), 2),
        "abrigo": entero(d.get("abrigo"), 2),
        "proporcion": _proporcion(d.get("proporcion")),
        "temporada": d.get("temporada") if d.get("temporada") in TEMPORADAS else "todo el año",
        "textos": lista(d.get("textos"))[:10],
        "descripcion_en": str(d.get("descripcion_en") or "").strip()[:2000],
    }


async def _preguntar(foto: bytes | list[bytes] | None, instruccion: str) -> dict:
    """Sin `foto`, la pregunta es solo de texto."""
    from . import claude
    return _json(await claude.preguntar(instruccion, foto))


async def girar(foto: bytes, reloj: bool = False) -> int:
    """Grados en sentido horario para poner la prenda (o la esfera del reloj) derecha. Va aparte de la ficha:
    describiendo una foto de lado, la IA confundía la izquierda y la derecha de la prenda."""
    rot = (await _preguntar(foto, INSTRUCCION_GIRO_RELOJ if reloj else INSTRUCCION_GIRO)).get("rotacion")
    return rot if rot in (0, 90, 180, 270) else 0


async def describir(foto: bytes) -> dict:
    """Ficha de la prenda (ver INSTRUCCION_FICHA). `foto`: ya derecha."""
    return _limpiar_ficha(await _preguntar(foto, INSTRUCCION_FICHA))


def _limpiar_reloj(d: dict) -> dict:
    """La ficha del reloj: lo de la colección arriba y el análisis entero en `ia` (como estaban los de pelucos)."""
    texto = lambda k, n=200: str(d.get(k) or "").strip()[:n]
    lista = lambda k: [str(x).strip()[:300] for x in d.get(k) or [] if str(x).strip()][:10] \
        if isinstance(d.get(k), list) else []
    def euros(k):
        try:
            v = round(float(d.get(k)))
        except (TypeError, ValueError):
            return None
        return v if v >= 0 else None
    de = lambda k, opciones, defecto: d.get(k) if d.get(k) in opciones else defecto
    ficha = {"nombre": texto("nombre", 80) or "Reloj sin nombre", "marca": texto("marca", 60), "modelo": texto("modelo"),
             "referencia": texto("referencia"), "calibre": texto("calibre", 80), "tipo": de("tipo", TIPOS_RELOJ, "pulsera"),
             "movimiento": de("movimiento", MOVIMIENTOS, "desconocido"), "anio": texto("anio", 60),
             "material": texto("material"), "categoria": de("categoria", CATEGORIAS_RELOJ, "otro"),
             "interes": de("interes", INTERES, ""), "estado": de("estado", ESTADOS_RELOJ, "sin_revisar"),
             "destino": de("destino", DESTINOS_RELOJ, "decidir")}
    ficha["aspecto"] = texto("aspecto", 400)
    ia = {"resumen": texto("resumen", 400), "estado_visible": texto("estado_visible", 400),
          "razon_destino": texto("razon_destino", 300), "razon_valor": texto("razon_valor", 400),
          "alertas": lista("alertas"), "pistas": lista("pistas"), "fotos_que_faltan": lista("fotos_que_faltan"),
          "confianza": de("confianza", ["alta", "media", "baja"], "baja"),
          **{k: euros(k) for k in ("valor_min", "valor_max", "valor_revisado_min", "valor_revisado_max", "coste_min",
                                   "coste_max")}}
    return {**ficha, "ia": ia, "tareas": [{"t": t, "hecho": False} for t in lista("tareas")],
            "textos": lista("textos"), "descripcion_en": texto("descripcion_en", 2000)}


async def identificar_reloj(fotos: list[bytes]) -> dict:
    """Ficha y análisis del reloj (ver INSTRUCCION_RELOJ). `fotos`: ya derechas, la principal primero."""
    return _limpiar_reloj(await _preguntar(fotos, INSTRUCCION_RELOJ))


async def aspecto_reloj(foto: bytes) -> str:
    """Cómo se ve el reloj (ver ASPECTO), para los que ya tienen ficha. `foto`: ya derecha."""
    return str((await _preguntar(foto, INSTRUCCION_ASPECTO)).get("aspecto") or "").strip()[:400]


def _euros(v) -> int | None:
    try:
        v = round(float(v))
    except (TypeError, ValueError):
        return None
    return v if v >= 0 else None


def _corto(texto: str, maximo: int) -> str:
    """El texto hasta `maximo` letras sin dejar una palabra a medias (si hay que cortar, hasta la última coma o
    palabra entera)."""
    texto = " ".join(texto.split())
    if len(texto) <= maximo:
        return texto
    texto = texto[:maximo + 1].rsplit(" ", 1)[0]
    return (texto.rsplit(",", 1)[0] if "," in texto else texto).rstrip(" ,;:")


def limpiar_camiseta(d: dict) -> dict:
    """Los datos de colección de una camiseta de fútbol (ver INSTRUCCION_CAMISETA), con los tipos en su sitio. También
    vale para lo que cambia Eloy a mano: lo que no viene no se toca (ver main)."""
    texto = lambda k, n=80: str(d.get(k) or "").strip()[:n]
    salida = {"club": texto("club"), "seleccion": d.get("seleccion") is True, "temporada": texto("temporada", 20),
              "equipacion": d.get("equipacion") if d.get("equipacion") in EQUIPACIONES else "otra",
              "version": d.get("version") if d.get("version") in VERSIONES else "desconocida",
              "marca": texto("marca", 40), "patrocinador": texto("patrocinador"), "dorsal": texto("dorsal", 4),
              "jugador": texto("jugador", 40), "competicion": texto("competicion"), "resumen": texto("resumen", 400),
              "valor_min": _euros(d.get("valor_min")), "valor_max": _euros(d.get("valor_max")),
              "razon_valor": texto("razon_valor", 400),
              "confianza": d.get("confianza") if d.get("confianza") in ("alta", "media", "baja") else "baja"}
    return salida


def nombre_camiseta(f: dict) -> str:
    """«Sevilla FC 2005/06 · local»: como se reconoce en las listas (y en los looks)."""
    base = " ".join(x for x in (f.get("club"), f.get("temporada")) if x) or "Camiseta de fútbol"
    return f"{base} · {f['equipacion']}" if f.get("equipacion") not in (None, "", "otra") else base


async def identificar_camiseta(fotos: list[bytes]) -> dict:
    """Club, temporada, dorsal, valor… (ver INSTRUCCION_CAMISETA). `fotos`: ya derechas, el delantero primero."""
    return limpiar_camiseta(await _preguntar(fotos, INSTRUCCION_CAMISETA))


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
    presentacion = ((PRESENTACION_BOLSILLO if ficha.get("tipo") == "bolsillo" else PRESENTACION_RELOJ)
                    if ficha.get("categoria") == "reloj" else PRESENTACION_ESPALDA if espalda
                    else PRESENTACION_OBJETO if objeto else PRESENTACION_ROPA)
    texto = INSTRUCCION_IMAGEN.format(presentacion=presentacion,
                                      descripcion=descripcion,
                                      textos=linea_textos)
    if indicacion.strip():
        texto += f"\nCorrection requested by the owner (in Spanish), apply it: {indicacion.strip()}"
    return texto


def tamano(ficha: dict) -> str:
    return "1024x1024" if ficha.get("categoria") in ("calzado", "accesorio", "reloj") else "1024x1536"


async def planchar(foto: bytes, ficha: dict, clave: str, indicacion: str = "",
                   transport: httpx.AsyncBaseTransport | None = None, espalda: bool = False) -> tuple[bytes, dict]:
    """Foto de catálogo (PNG) y el uso de tokens que ha cobrado OpenAI. `foto`: JPEG ya derecho."""
    datos = {"model": MODELO_IMAGEN, "prompt": instrucciones(ficha, indicacion, espalda), "size": tamano(ficha),
             "quality": "medium", "n": "1"}
    return await imagen(datos, [("image", ("prenda.jpg", foto, "image/jpeg"))], clave, transport)


async def imagen(datos: dict, ficheros: list, clave: str,
                 transport: httpx.AsyncBaseTransport | None = None) -> tuple[bytes, dict]:
    """Una imagen de OpenAI y el uso de tokens que ha cobrado. `ficheros`: las fotos de referencia como los acepta
    httpx («image» si es una, «image[]» si son varias; images/edits); sin ninguna, se crea de cero (images/generations)."""
    if not clave:
        raise SinSaldo("Falta la clave de OpenAI (ARMARIO_OPENAI_CLAVE).")
    try:
        async with httpx.AsyncClient(timeout=300, transport=transport) as c:
            cabeceras = {"Authorization": f"Bearer {clave}"}
            r = (await c.post(URL_OPENAI, headers=cabeceras, data=datos, files=ficheros) if ficheros
                 else await c.post(URL_OPENAI_NUEVA, headers=cabeceras, json=datos))
    except httpx.HTTPError as e:
        raise Saturado(f"No se ha podido contactar con OpenAI ({type(e).__name__}).") from None
    error = (r.json().get("error") or {}) if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code == 401 or error.get("code") == "invalid_api_key":
        raise SinSaldo("OpenAI rechaza la clave (ARMARIO_OPENAI_CLAVE).")
    if error.get("code") in ("insufficient_quota", "billing_hard_limit_reached", "credit_balance_exhausted") \
            or error.get("type") == "insufficient_quota":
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
