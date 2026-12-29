"""Buscar ropa de hombre en Zara, Pull&Bear, Bershka y H&M (tienda de España), para los consejos de compra.

No hay API pública: se usa la misma búsqueda que usan sus webs. Las tres de Inditex (`itxrest`): Zara da todo
en una llamada; Pull&Bear y Bershka devuelven solo ids y los detalles (nombre, precio, foto, enlace) van en una
segunda llamada. H&M (`api.hm.com/search-services`, el buscador de su web; la web en sí rechaza peticiones que no
son de navegador): una llamada con todo; mezcla mujer, niño y hombre, así que se piden más y se quedan los de
hombre (mainCatCode `men_…`). Pocas peticiones y solo cuando Eloy pide el análisis. Si una tienda falla o cambia su web, esa
tienda sale vacía y el resto sigue: nunca rompe el análisis.
"""
import asyncio
import logging
import re

import httpx

log = logging.getLogger("armario")
POR_TIENDA = 6
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
      "Version/18.0 Mobile/15E148 Safari/604.1")
CABECERAS = {"User-Agent": UA, "Accept": "application/json", "Accept-Language": "es-ES,es;q=0.9"}
TIENDAS = {
    "zara": {"nombre": "Zara", "web": "https://www.zara.com", "tienda": 10701},
    "pullandbear": {"nombre": "Pull&Bear", "web": "https://www.pullandbear.com", "tienda": 24009400, "catalogo": 20309422},
    "bershka": {"nombre": "Bershka", "web": "https://www.bershka.com", "tienda": 44009500, "catalogo": 40259535},
    "hm": {"nombre": "H&M", "web": "https://www2.hm.com",
           "busqueda": "https://api.hm.com/search-services/v1/es_es/search/resultpage"},
}
# Las fotos de H&M y de sus marcas que salen en su buscador (ARKET, Weekday, COS, & Other Stories): la web las pide a
# /tienda/foto (main.py), porque sus servidores de imágenes rechazan algunos navegadores
FOTOS_POR_EL_ARMARIO = tuple(f"https://{h}/" for h in ("image.hm.com", "media.arket.com", "media.weekday.com",
                                                         "media.cos.com", "media.stories.com"))
HM_PEDIDOS = 60   # de una búsqueda de H&M, la mayoría son de mujer


def _euros(centimos) -> float | None:
    try:
        return round(int(centimos) / 100, 2)
    except (TypeError, ValueError):
        return None


async def _zara(c: httpx.AsyncClient, consulta: str) -> list[dict]:
    t = TIENDAS["zara"]
    r = await c.get(f"{t['web']}/itxrest/1/search/store/{t['tienda']}/query",
                    params={"query": consulta, "locale": "es_ES", "section": "MAN", "scope": "default",
                            "origin": "default"})
    r.raise_for_status()
    productos = []
    for res in r.json().get("results") or []:
        x = res.get("content") or {}
        seo, medios = x.get("seo") or {}, x.get("xmedia") or []
        if x.get("type") != "Product" or not seo.get("keyword") or not medios:
            continue
        productos.append({
            "tienda": "zara", "nombre": str(x.get("name") or "").capitalize(), "precio": _euros(x.get("price")),
            "color": ", ".join(c.get("colorName", "") for c in x.get("availableColors") or []),
            "foto": medios[0].get("url", "").replace("{width}", "500"),
            "url": f"{t['web']}/es/es/{seo['keyword']}-p{seo['seoProductId']}.html?v1={seo.get('discernProductId', '')}",
        })
        if len(productos) == POR_TIENDA:
            break
    return productos


def _detalle_inditex(clave: str, p: dict) -> dict | None:
    """Un producto de Pull&Bear o Bershka (productsArray): solo si es de hombre y tiene precio, foto y enlace."""
    t = TIENDAS[clave]
    s = (p.get("bundleProductSummaries") or [p])[0]
    detalle = s.get("detail") or {}
    if "MEN" not in (s.get("sectionNameEN"), p.get("sectionNameEN"), s.get("sectionName"), p.get("sectionName")):
        return None
    colores = detalle.get("colors") or []
    precios = [size.get("price") for col in colores for size in col.get("sizes") or [] if size.get("price")]
    # Las fotos van por color (colorCode = id del color): la primera de cada uno, para enseñar el que se elija
    nombres = {str(c.get("id")): c.get("name", "") for c in colores}
    fotos = {}
    for x in detalle.get("xmedia") or []:
        for item in x.get("xmediaItems") or []:
            for m in item.get("medias") or []:
                url = (m.get("extraInfo") or {}).get("deliveryUrl", "")
                color = nombres.get(str(x.get("colorCode")), "")
                if url and color not in fotos:
                    fotos[color] = url
    foto = next(iter(fotos.values()), "")
    slug = re.sub(r"-l\d+$", "", str(s.get("productUrl") or p.get("productUrl") or ""))
    if not (precios and foto and slug):
        return None
    return {"tienda": clave, "nombre": str(p.get("name") or ""), "precio": _euros(min(int(x) for x in precios)),
            "color": ", ".join(c.get("name", "") for c in colores),
            "foto": foto, "fotos": {c: u for c, u in fotos.items() if c},
            "url": f"{t['web']}/es/{slug}-c0p{p['id']}.html"}


async def _inditex(c: httpx.AsyncClient, clave: str, consulta: str) -> list[dict]:
    t = TIENDAS[clave]
    r = await c.get(f"{t['web']}/itxrest/1/search/store/{t['tienda']}/query",
                    params={"query": f"{consulta} hombre", "locale": "es_ES", "section": "MEN"})
    r.raise_for_status()
    ids = list(dict.fromkeys(str(x.get("id")) for x in r.json().get("results") or [] if x.get("id")))[:POR_TIENDA * 3]
    if not ids:
        return []
    r = await c.get(f"{t['web']}/itxrest/3/catalog/store/{t['tienda']}/{t['catalogo']}/productsArray",
                    params={"productIds": ",".join(ids), "languageId": "-5", "appId": "1"})
    r.raise_for_status()
    productos, vistos = [], set()
    for p in r.json().get("products") or []:
        d = _detalle_inditex(clave, p)
        if d and d["nombre"] not in vistos:   # el mismo producto en varios colores sale repetido
            vistos.add(d["nombre"])
            productos.append(d)
        if len(productos) == POR_TIENDA:
            break
    return productos


def _foto_hm(url: str) -> str:
    """La foto de H&M en 768 px de ancho (la original pesa ~1 MB; así, ~40 KB)."""
    return f"{url}?imwidth=768" if url.startswith("https://") and "?" not in url else url


def _detalle_hm(p: dict) -> dict | None:
    """Un producto de H&M: solo si es de hombre y tiene precio, foto y enlace. Precio: el más bajo (el rebajado)."""
    t = TIENDAS["hm"]
    if not str(p.get("mainCatCode") or "").startswith("men_") or p.get("removed") or p.get("isOnline") is False:
        return None
    precios = [x.get("price") for x in p.get("prices") or [] if isinstance(x.get("price"), (int, float))]
    fotos = {s.get("colorName", ""): _foto_hm(s.get("productImage", "")) for s in p.get("swatches") or []
             if s.get("colorName") and s.get("productImage")}
    foto = fotos.get(p.get("colorName") or "") or _foto_hm(p.get("productImage") or "") or next(iter(fotos.values()), "")
    ruta = str(p.get("url") or "")
    if not (precios and foto and ruta.startswith("/")):
        return None
    return {"tienda": "hm", "nombre": str(p.get("productName") or ""), "precio": round(min(precios), 2),
            "color": ", ".join(fotos) or str(p.get("colorName") or ""), "foto": foto, "fotos": fotos,
            "url": t["web"] + ruta}


async def _hm(c: httpx.AsyncClient, consulta: str) -> list[dict]:
    r = await c.get(TIENDAS["hm"]["busqueda"], params={"query": f"{consulta} hombre", "touchPoint": "desktop",
                                                       "page": 1, "pageSize": HM_PEDIDOS})
    r.raise_for_status()
    productos, vistos = [], set()
    for p in (r.json().get("searchHits") or {}).get("productList") or []:
        d = _detalle_hm(p)
        if d and d["url"] not in vistos:
            vistos.add(d["url"])
            productos.append(d)
        if len(productos) == POR_TIENDA:
            break
    return productos


async def _con_menos_palabras(buscador, consulta: str) -> list[dict]:
    """Si no sale nada, se repite quitando palabras del final («zapatos derby piel negro» → «zapatos derby piel»…):
    la búsqueda de Pull&Bear y Bershka no encuentra nada con consultas largas."""
    palabras = consulta.split()
    while palabras:
        productos = await buscador(" ".join(palabras))
        if productos or len(palabras) == 1:
            return productos
        palabras.pop()
    return []


async def buscar(consulta: str, transport: httpx.AsyncBaseTransport | None = None) -> list[dict]:
    """Productos de hombre de las cuatro tiendas para `consulta` (p. ej. «zapatos derby piel negro»)."""
    async with httpx.AsyncClient(timeout=20, headers=CABECERAS, transport=transport, follow_redirects=True) as c:
        trabajos = [_con_menos_palabras(lambda q: _zara(c, q), consulta),
                    _con_menos_palabras(lambda q: _inditex(c, "pullandbear", q), consulta),
                    _con_menos_palabras(lambda q: _inditex(c, "bershka", q), consulta),
                    _con_menos_palabras(lambda q: _hm(c, q), consulta)]
        resultados = await asyncio.gather(*trabajos, return_exceptions=True)
    productos = []
    for clave, r in zip(TIENDAS, resultados):
        if isinstance(r, Exception):
            log.warning("Tienda %s: no he podido buscar «%s» (%s)", clave, consulta, type(r).__name__)
            continue
        productos += r
    return productos
