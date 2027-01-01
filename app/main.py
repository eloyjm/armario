"""Armario: la web del catálogo de la ropa y su API.

Las fotos llegan por la web, por la carpeta de entrada (`datos/entrada`, a mano o con FileBrowser) o desde Jarvis
(`POST /api/prendas`). La cola (`app/proceso.py`) saca la foto de catálogo y la ficha de cada una y la deja
pendiente de revisión; aprobada, pasa al armario.
"""
import asyncio
import json
import logging
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles


from . import busquedas, compras, correas, deseos, estilo, fotos, ia, looks, objetivos, perfil, probador, proceso, relojes, tarjetas, tiendas
from .datos import COLECCIONES, ESTADOS, FOTOS, Armario

RAIZ = Path(__file__).resolve().parent.parent
ESTATICOS = RAIZ / "static"
DATOS = Path(os.environ.get("ARMARIO_DATOS", RAIZ / "datos"))
CLAVE_OPENAI = os.environ.get("ARMARIO_OPENAI_CLAVE", "")
COLA = os.environ.get("ARMARIO_COLA", "1") == "1"   # los tests la apagan
MAX_FOTO = 30 * 1024 * 1024
ID = re.compile(r"^[0-9a-f]{32}$")
EDITABLES = {"nombre": str, "tipo": str, "categoria": str, "color_principal": str, "colores_secundarios": list,
             "estampado": str, "tejido": str, "corte": str, "formalidad": int, "abrigo": int, "temporada": str,
             "textos": list, "descripcion_en": str}

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("armario")


@asynccontextmanager
async def vida(app: FastAPI):
    app.state.armario = Armario(DATOS)
    probador.recuperar(app.state.armario)
    correas.recuperar(app.state.armario)
    estilo.recuperar(app.state.armario)
    objetivos.recuperar(app.state.armario)
    busquedas.recuperar(app.state.armario)
    tarea = asyncio.create_task(proceso.bucle(app.state.armario, CLAVE_OPENAI)) if COLA else None
    yield
    if tarea:
        tarea.cancel()


app = FastAPI(title="Armario", docs_url=None, redoc_url=None, openapi_url=None, lifespan=vida)
app.mount("/estaticos", StaticFiles(directory=ESTATICOS), name="estaticos")   # logo, iconos y manifest


def _armario(request: Request) -> Armario:
    return request.app.state.armario


def _prenda(request: Request, id: str) -> dict:
    p = _armario(request).obtener(id) if ID.match(id) else None
    if not p:
        raise HTTPException(404, "No existe esa prenda")
    return p


async def _json(request: Request) -> dict:
    try:
        datos = await request.json()
    except ValueError:
        raise HTTPException(400, "El cuerpo no es JSON")
    if not isinstance(datos, dict):
        raise HTTPException(400, "El cuerpo tiene que ser un objeto")
    return datos


@app.get("/")
def pagina():
    return FileResponse(ESTATICOS / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/salud")
def salud(request: Request):
    _armario(request).recuento()
    return {"ok": True}


@app.get("/api/estado")
def estado(request: Request):
    a = _armario(request)
    return {**a.recuento(), "pausa": proceso.en_pausa(a), "carpeta_entrada": str(a.entrada)}


@app.get("/api/opciones")
def opciones():
    """Las listas cerradas de la ficha, para los desplegables de la web."""
    return {"tipos": ia.TIPOS, "categorias": ia.CATEGORIAS, "temporadas": ia.TEMPORADAS,
            "equipaciones": ia.EQUIPACIONES, "versiones": ia.VERSIONES, "estados_camiseta": ESTADOS_CAMISETA}


@app.get("/api/prendas")
def listar(request: Request, estado: str = ""):
    estados = tuple(e for e in estado.split(",") if e)
    if any(e not in ESTADOS for e in estados):
        raise HTTPException(400, f"Estados válidos: {', '.join(ESTADOS)}")
    return _armario(request).listar(estados or None)


@app.get("/api/prendas/{id}")
def ver(request: Request, id: str):
    return _prenda(request, id)


@app.post("/api/prendas", status_code=201)
async def subir(request: Request, foto: UploadFile = File(...), nota: str = Form(""), origen: str = Form("web"),
                coleccion: str = Form("")):
    """Una prenda nueva a la cola. `coleccion`: «futbol» si es una camiseta de la colección (su espalda, con el
    dorsal, se sube después con POST /api/prendas/{id}/espalda)."""
    if coleccion and coleccion not in COLECCIONES:
        raise HTTPException(400, f"Colecciones: {', '.join(COLECCIONES)}")
    datos = await foto.read(MAX_FOTO + 1)
    if len(datos) > MAX_FOTO:
        raise HTTPException(413, "La foto pesa más de 30 MB")
    try:
        original = await asyncio.to_thread(fotos.normalizar, datos)
    except fotos.FotoError as e:
        raise HTTPException(400, str(e))
    origen = origen if origen in ("web", "jarvis", "carpeta") else "web"
    return {"id": _armario(request).crear(original, origen=origen, nota=nota, coleccion=coleccion)}


@app.patch("/api/prendas/{id}")
async def cambiar(request: Request, id: str):
    p = _prenda(request, id)
    cambios = (await _json(request)).get("ficha")
    if not isinstance(cambios, dict):
        raise HTTPException(400, "Falta «ficha» con los campos a cambiar")
    ficha = dict(p["ficha"])
    for k, v in cambios.items():
        if k in ("ponible", "futbol") and ficha.get("coleccion") != "futbol":
            raise HTTPException(400, f"«{k}» solo vale para las camisetas de la colección")
        if k == "ponible":
            if not isinstance(v, bool):
                raise HTTPException(400, "«ponible» tiene que ser verdadero o falso")
            ficha[k] = v
            continue
        if k == "futbol":
            if not isinstance(v, dict):
                raise HTTPException(400, "«futbol» no tiene el formato correcto")
            ficha[k] = _futbol({**(ficha.get("futbol") or {}), **v})
            ficha["nombre"] = ia.nombre_camiseta(ficha[k])
            continue
        tipo = EDITABLES.get(k)
        if not tipo:
            raise HTTPException(400, f"El campo «{k}» no se puede cambiar")
        if tipo is int:
            if not isinstance(v, int) or not 1 <= v <= 5:
                raise HTTPException(400, f"«{k}» tiene que ser un número del 1 al 5")
        elif not isinstance(v, tipo):
            raise HTTPException(400, f"«{k}» no tiene el formato correcto")
        if k == "tipo" and v not in ia.TIPOS or k == "categoria" and v not in ia.CATEGORIAS \
                or k == "temporada" and v not in ia.TEMPORADAS:
            raise HTTPException(400, f"Valor no válido para «{k}»")
        if k == "nombre" and not v.strip():
            raise HTTPException(400, "El nombre es obligatorio")
        ficha[k] = [str(x).strip() for x in v if str(x).strip()] if tipo is list else (v.strip() if tipo is str else v)
    _armario(request).cambiar(id, ficha=ficha)
    return _prenda(request, id)


def _futbol(d: dict) -> dict:
    """Los datos de una camiseta tras cambiarlos a mano: lo que identifica la IA (ia.limpiar_camiseta) y lo que solo
    sabe Eloy (talla, estado, si está firmada, cómo llegó, lo que pagó y sus notas)."""
    if not str(d.get("club") or "").strip():
        raise HTTPException(400, "El equipo es obligatorio")
    texto = lambda k, n: str(d.get(k) or "").strip()[:n]
    return {**ia.limpiar_camiseta(d), "talla": texto("talla", 10),
            "estado": d.get("estado") if d.get("estado") in ESTADOS_CAMISETA else "",
            "firmada": d.get("firmada") is True, "como_llego": texto("como_llego", 120),
            "pagado": ia._euros(d.get("pagado")), "notas": texto("notas", 1000)}


ESTADOS_CAMISETA = ("nueva", "muy buen estado", "buen estado", "usada")


@app.get("/api/deseos")
def ver_deseos(request: Request):
    """La lista de deseos (relojes, camisetas y ropa de tiendas), en el orden en que se apuntaron."""
    return deseos.leer(_armario(request))


@app.post("/api/deseos", status_code=201)
async def anadir_deseo(request: Request, tipo: str = Form(...), titulo: str = Form(...), detalle: str = Form(""),
                       precio: str = Form(""), enlace: str = Form(""), nota: str = Form(""),
                       foto: UploadFile | None = File(None)):
    original = None
    if foto is not None and foto.filename:
        datos = await foto.read(MAX_FOTO + 1)
        if len(datos) > MAX_FOTO:
            raise HTTPException(413, "La foto pesa más de 30 MB")
        try:
            original = await asyncio.to_thread(fotos.normalizar, datos)
        except fotos.FotoError as e:
            raise HTTPException(400, str(e))
    try:
        return deseos.anadir(_armario(request), {"tipo": tipo, "titulo": titulo, "detalle": detalle, "precio": precio,
                                                  "enlace": enlace, "nota": nota}, original)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/tienda/foto")
async def foto_tienda(url: str):
    """Las fotos de H&M, a través del armario: su servidor de imágenes rechaza algunos navegadores. Solo de
    tiendas.FOTOS_POR_EL_ARMARIO; el navegador las guarda una semana."""
    if not url.startswith(tiendas.FOTOS_POR_EL_ARMARIO):
        raise HTTPException(400, "Esa foto no es de una tienda")
    try:
        async with httpx.AsyncClient(timeout=15, headers={"User-Agent": tiendas.UA}) as c:
            r = await c.get(url)
            r.raise_for_status()
    except httpx.HTTPError:
        raise HTTPException(502, "La tienda no ha dado la foto")
    if not r.headers.get("content-type", "").startswith("image/"):
        raise HTTPException(502, "La tienda no ha dado una foto")
    return Response(r.content, media_type=r.headers["content-type"], headers={"Cache-Control": "public, max-age=604800"})


@app.post("/api/deseos/ropa", status_code=201)
async def ropa_a_deseos(request: Request):
    """El corazón de un producto de tienda: lo apunta en la lista de deseos (si ya estaba, devuelve el que había)."""
    try:
        return deseos.anadir_producto(_armario(request), await _json(request))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/deseos/{id}")
def quitar_deseo(request: Request, id: str):
    if not ID.match(id) or not deseos.quitar(_armario(request), id):
        raise HTTPException(404, "No existe ese deseo")
    return {"ok": True}


@app.get("/deseos/{id}")
def foto_deseo(request: Request, id: str):
    ruta = deseos.carpeta(_armario(request)) / f"{id}.jpg"
    if not ID.match(id) or not ruta.is_file():
        raise HTTPException(404, "No existe esa foto")
    return FileResponse(ruta, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000, immutable"})


@app.post("/api/prendas/{id}/aprobar")
def aprobar(request: Request, id: str):
    p = _prenda(request, id)
    if p["estado"] != "pendiente":
        raise HTTPException(409, "Solo se aprueba una prenda pendiente de revisión")
    _armario(request).cambiar(id, estado="aprobada")
    return _prenda(request, id)


@app.post("/api/prendas/{id}/repetir")
async def repetir(request: Request, id: str):
    """Otra foto de catálogo (cuesta otra imagen), con lo que haya que corregir. También reintenta un error."""
    p = _prenda(request, id)
    if p["estado"] in ("en_cola", "procesando"):
        raise HTTPException(409, "La prenda ya está en la cola")
    indicacion = str((await _json(request)).get("indicacion") or "").strip()[:500]
    _armario(request).cambiar(id, estado="en_cola", indicacion=indicacion, error="")
    return _prenda(request, id)


@app.post("/api/prendas/{id}/espalda")
async def poner_espalda(request: Request, id: str, foto: UploadFile = File(...)):
    """Foto de la espalda (opcional): se saca su foto de catálogo en la cola y no pasa por revisión. Sustituye a la
    que hubiera."""
    p = _prenda(request, id)
    if p["espalda"] in ("en_cola", "procesando"):
        raise HTTPException(409, "La espalda de esta prenda ya está en la cola")
    datos = await foto.read(MAX_FOTO + 1)
    if len(datos) > MAX_FOTO:
        raise HTTPException(413, "La foto pesa más de 30 MB")
    try:
        original = await asyncio.to_thread(fotos.normalizar, datos)
    except fotos.FotoError as e:
        raise HTTPException(400, str(e))
    a = _armario(request)
    a.ruta(id, "espalda-original").write_bytes(original)
    a.ruta(id, "espalda").unlink(missing_ok=True)
    a.cambiar(id, espalda="en_cola", espalda_error="")
    return _prenda(request, id)


@app.post("/api/prendas/{id}/espalda/repetir")
def repetir_espalda(request: Request, id: str):
    """Otra foto de catálogo de la espalda (cuesta otra imagen). También reintenta un error."""
    p = _prenda(request, id)
    if p["espalda"] in ("", "en_cola", "procesando"):
        raise HTTPException(409, "No hay espalda que repetir" if not p["espalda"] else "La espalda ya está en la cola")
    _armario(request).cambiar(id, espalda="en_cola", espalda_error="")
    return _prenda(request, id)


@app.delete("/api/prendas/{id}/espalda")
def quitar_espalda(request: Request, id: str):
    p = _prenda(request, id)
    if p["espalda"] == "procesando":
        raise HTTPException(409, "Se está generando la espalda: espera a que termine")
    a = _armario(request)
    for cual in ("espalda-original", "espalda"):
        a.ruta(id, cual).unlink(missing_ok=True)
    a.cambiar(id, espalda="", espalda_error="")
    return _prenda(request, id)


@app.delete("/api/prendas/{id}")
def borrar(request: Request, id: str):
    _prenda(request, id)
    _armario(request).borrar(id)
    return Response(status_code=204)


# Claude puede tardar más de un minuto en montarlos: va en segundo plano (el móvil corta las peticiones largas) y la
# web pregunta con GET /api/looks
ULTIMAS_TANDAS = 10   # lo que Claude ve de los looks anteriores, para variar las prendas
_looks = {"montando": False, "peticion": "", "prenda": "", "error": ""}


@app.post("/api/looks", status_code=202)
async def montar_looks(request: Request):
    """Looks para una petición («cena un poco formal»), opcionalmente con una prenda que tiene que ir en todos.
    Se montan en segundo plano y se guardan para volver a verlos."""
    datos = await _json(request)
    peticion = str(datos.get("peticion") or "").strip()[:300]
    prenda = str(datos.get("prenda") or "")
    armario = _armario(request)
    aprobadas = armario.vestibles()
    fija = next((p for p in aprobadas if p["id"] == prenda), None) if prenda else None
    if prenda and not fija:
        raise HTTPException(400, "Esa prenda no está en el armario")
    if not peticion and not fija:
        raise HTTPException(400, "Escribe para qué es el look")
    if len(aprobadas) < 2:
        raise HTTPException(409, "Hacen falta al menos dos prendas aprobadas en el armario")
    if _looks["montando"]:
        raise HTTPException(409, "Ya se están montando unos looks")
    _looks.update(montando=True, peticion=peticion, prenda=prenda, error="")
    _en_segundo_plano(_montar_luego(armario, aprobadas, peticion, fija))
    return listar_looks(request)


async def _montar_luego(armario: Armario, aprobadas: list[dict], peticion: str, fija: dict | None) -> None:
    try:
        resultado = await looks.montar(aprobadas, relojes.para_looks(armario), peticion, fija,
                                       perfil=_perfil_y_gustos(armario),
                                       usadas=looks.usos(armario.listar_looks(limite=ULTIMAS_TANDAS)),
                                       faltan=compras.para_looks(armario))
        armario.guardar_look(peticion, fija["id"] if fija else "", resultado)
    except ia.Saturado as e:
        _looks["error"] = f"{e} Prueba en un minuto."
    except ia.IAError as e:
        log.warning("Looks: %s", e)
        _looks["error"] = str(e)
    except Exception:   # noqa: BLE001 — que no se quede montando para siempre
        log.exception("Looks")
        _looks["error"] = "Ha fallado algo; prueba otra vez"
    finally:
        _looks["montando"] = False


async def relojes_de_looks(armario: Armario) -> int:
    """Los looks guardados que llevan un reloj que ya no está disponible pasan a llevar otro (Claude elige el que mejor
    les va y reescribe la explicación). Devuelve cuántos looks ha cambiado. Se lanza al quitar un reloj."""
    disponibles = relojes.para_looks(armario)
    ids = {r["id"] for r in disponibles}
    guardados = armario.listar_looks(limite=200)
    pendientes = [(g, i) for g in guardados for i, l in enumerate(g["resultado"].get("looks") or [])
                  if l.get("reloj") and l["reloj"].get("id") not in ids]
    if not pendientes or not disponibles:
        return 0
    cambios = await looks.cambiar_relojes(armario.listar(("aprobada",)), disponibles,
                                          [g["resultado"]["looks"][i] for g, i in pendientes],
                                          perfil.texto(perfil.leer(armario)))
    tocados = {}
    for (g, i), c in zip(pendientes, cambios):
        if c:
            probador.borrar_foto(armario, g["resultado"]["looks"][i])   # la foto llevaba el reloj de antes
            g["resultado"]["looks"][i].pop("probador", None)
            g["resultado"]["looks"][i].update(c)
            tocados[g["id"]] = g
    for g in tocados.values():
        armario.cambiar_look(g["id"], g["resultado"])
    log.info("Reloj cambiado en %d de %d looks", sum(1 for c in cambios if c), len(pendientes))
    return sum(1 for c in cambios if c)


_fondo: set = set()


def _en_segundo_plano(corrutina) -> None:
    tarea = asyncio.create_task(corrutina)
    _fondo.add(tarea)   # que no se pierda antes de acabar
    tarea.add_done_callback(_fondo.discard)


async def _relojes_de_looks_luego(armario: Armario) -> None:
    try:
        await relojes_de_looks(armario)
    except Exception:   # noqa: BLE001 — en segundo plano: que no tumbe nada; el look sigue marcado como no disponible
        log.exception("No se ha podido cambiar el reloj de los looks")


@app.post("/api/looks/cambiar-relojes")
async def cambiar_relojes_looks(request: Request):
    """Pone otro reloj a los looks guardados cuyo reloj ya no está disponible."""
    try:
        return {"cambiados": await relojes_de_looks(_armario(request))}
    except ia.Saturado as e:
        raise HTTPException(503, f"{e} Prueba en un minuto.")
    except ia.IAError as e:
        raise HTTPException(502, str(e))


def _perfil_y_gustos(armario: Armario) -> str:
    """El perfil para Claude con lo que ha contestado en «¿Te lo pondrías?» (looks, plan y mazo siguiente)."""
    return "\n".join(x for x in (perfil.texto(perfil.leer(armario)), tarjetas.texto(armario, armario.vestibles())) if x)


# «¿Te lo pondrías?»: el mazo de conjuntos lo monta Claude en segundo plano (como los looks)
_mazo = {"montando": False, "error": ""}


@app.get("/api/tarjetas")
def ver_tarjetas(request: Request):
    """Lo que queda del mazo de conjuntos, el de ropa de tienda, cuántas ha contestado y si se está montando otro."""
    armario = _armario(request)
    d = tarjetas.leer(armario)
    return {"mazo": d["mazo"], "productos": tarjetas.productos(armario), "motivos": tarjetas.MOTIVOS,
            "contestadas": {"si": sum(1 for r in d["respuestas"] if r["si"]),
                            "no": sum(1 for r in d["respuestas"] if not r["si"])}, **_mazo}


@app.post("/api/tarjetas", status_code=202)
async def montar_mazo(request: Request):
    """Un mazo nuevo de conjuntos con su ropa (tarda un minuto: en segundo plano)."""
    armario = _armario(request)
    if _mazo["montando"]:
        raise HTTPException(409, "Ya se están montando las tarjetas")
    if len(armario.vestibles()) < 3:
        raise HTTPException(409, "Aprueba al menos tres prendas para montar conjuntos")
    _mazo.update(montando=True, error="")
    _en_segundo_plano(_mazo_luego(armario))
    return ver_tarjetas(request)


async def _mazo_luego(armario: Armario) -> None:
    try:
        await tarjetas.nuevo_mazo(armario, _perfil_y_gustos(armario),
                                  looks.usos(armario.listar_looks(limite=ULTIMAS_TANDAS)))
    except ia.Saturado as e:
        _mazo["error"] = f"{e} Prueba en un minuto."
    except (ValueError, ia.IAError) as e:
        _mazo["error"] = str(e)
    except Exception:   # noqa: BLE001 — que no se quede montando para siempre
        log.exception("Tarjetas")
        _mazo["error"] = "Ha fallado algo; prueba otra vez"
    finally:
        _mazo["montando"] = False


@app.post("/api/tarjetas/producto")
async def contestar_producto(request: Request):
    """{url, si}: «sí» la apunta en la lista de deseos (y la devuelve); «no» la descarta para siempre."""
    datos = await _json(request)
    try:
        deseo = tarjetas.responder_producto(_armario(request), str(datos.get("url") or ""), bool(datos.get("si")))
    except KeyError:
        raise HTTPException(404, "Ese producto ya no está en el plan")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"deseo": deseo}


@app.post("/api/tarjetas/{id}")
async def contestar_tarjeta(request: Request, id: str):
    """{si, motivo}: contesta un conjunto del mazo (o cambia el motivo). Con «sí» se guarda como look."""
    datos = await _json(request)
    armario = _armario(request)
    try:
        t = tarjetas.responder(armario, id, bool(datos.get("si")), str(datos.get("motivo") or ""))
    except KeyError:
        raise HTTPException(404, "Esa tarjeta ya no está")
    look = None
    if t:
        look = armario.guardar_look(f"¿Te lo pondrías? · {t['ocasion']}" if t["ocasion"] else "¿Te lo pondrías?", "",
                                    {"looks": [{"titulo": t["titulo"], "prendas": t["prendas"], "reloj": None,
                                                "porque": t["porque"]}], "aviso": ""})
    return {"look": look}


# El análisis tarda unos minutos: va en segundo plano (el móvil corta las peticiones largas) y la web pregunta
_compras = {"analizando": False, "error": ""}
MAX_LOOKS_WEB = 300   # tandas que ve la web (cada una con sus looks): todas en la práctica


@app.get("/api/compras")
def ver_compras(request: Request):
    """El último análisis de «Qué te falta» (o null si no se ha hecho) y si se está haciendo uno."""
    return {"compras": compras.leer(_armario(request)), **_compras}


@app.post("/api/compras", status_code=202)
async def analizar_compras(request: Request):
    """Qué le falta al armario, qué sobra y qué comprar en Zara, Pull&Bear, Bershka y H&M. Tarda unos minutos."""
    armario = _armario(request)
    if _compras["analizando"]:
        raise HTTPException(409, "Ya se está analizando tu armario")
    try:
        compras.comprobar(armario)
    except ValueError as e:
        raise HTTPException(409, str(e))
    _compras.update(analizando=True, error="")
    _en_segundo_plano(_analizar_luego(armario))
    return ver_compras(request)


async def _analizar_luego(armario: Armario) -> None:
    try:
        await compras.analizar(armario, _perfil_y_gustos(armario), excluir=tarjetas.descartados(armario))
    except ia.Saturado as e:
        _compras["error"] = f"{e} Prueba en un minuto."
    except (ValueError, ia.IAError) as e:
        _compras["error"] = str(e)
    except Exception:   # noqa: BLE001 — que no se quede analizando para siempre
        log.exception("Qué te falta")
        _compras["error"] = "Ha fallado algo; prueba otra vez"
    finally:
        _compras["analizando"] = False


# «Quiero este look»: se mira en segundo plano (Claude y las tiendas tardan uno o dos minutos) y la web pregunta
@app.get("/api/busquedas")
def ver_busquedas(request: Request):
    """Lo que ha pedido que le busquen, lo último primero."""
    return {"busquedas": busquedas.leer(_armario(request))}


@app.get("/api/busquedas/{id}")
def ver_busqueda(request: Request, id: str):
    b = busquedas.obtener(_armario(request), id)
    if not b:
        raise HTTPException(404, "No existe esa búsqueda")
    return b


@app.post("/api/busquedas", status_code=202)
async def crear_busqueda(request: Request):
    """{peticion, origen: web|jarvis}: «un jersey negro de punto, como mucho 40 €». Devuelve la búsqueda, todavía
    «buscando» (un par de minutos); se pregunta con GET /api/busquedas/{id}."""
    datos = await _json(request)
    armario = _armario(request)
    try:
        b = busquedas.crear(armario, str(datos.get("peticion") or ""), str(datos.get("origen") or "web"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    _en_segundo_plano(_busqueda_luego(armario, b["id"]))
    return b


@app.post("/api/busquedas/{id}/repetir", status_code=202)
async def repetir_busqueda(request: Request, id: str):
    """La vuelve a buscar con los precios y existencias de ahora."""
    armario = _armario(request)
    try:
        b = busquedas.empezar(armario, id)
    except KeyError:
        raise HTTPException(404, "No existe esa búsqueda")
    except ValueError as e:
        raise HTTPException(409, str(e))
    _en_segundo_plano(_busqueda_luego(armario, id))
    return b


async def _busqueda_luego(armario: Armario, id: str) -> None:
    try:
        await busquedas.buscar(armario, id, _perfil_y_gustos(armario))
    except (KeyError, ValueError, ia.IAError):
        pass   # ya queda con su error
    except Exception:   # noqa: BLE001
        log.exception("Búsqueda")


@app.delete("/api/busquedas/{id}")
def borrar_busqueda(request: Request, id: str):
    if not busquedas.borrar(_armario(request), id):
        raise HTTPException(404, "No existe esa búsqueda")
    return Response(status_code=204)


@app.get("/api/objetivos")
def ver_objetivos(request: Request):
    """Los looks objetivo, lo último primero."""
    return {"objetivos": objetivos.leer(_armario(request))}


@app.post("/api/objetivos", status_code=202)
async def crear_objetivo(request: Request, fotos_: list[UploadFile] = File([], alias="fotos"),
                         descripcion: str = Form(""), fuente: str = Form(""), origen: str = Form("web")):
    """Un look que le gusta: fotos (o capturas de un reel) y/o lo que se sabe de él (Jarvis manda lo que ha visto en
    el reel, con su portada). Devuelve el look objetivo, todavía «analizando»."""
    if len(fotos_) > objetivos.MAX_FOTOS:
        raise HTTPException(400, f"Como mucho {objetivos.MAX_FOTOS} fotos por look")
    imagenes = []
    for f in fotos_:
        datos = await f.read(MAX_FOTO + 1)
        if len(datos) > MAX_FOTO:
            raise HTTPException(413, "Una foto pesa más de 30 MB")
        try:
            imagenes.append(await asyncio.to_thread(fotos.normalizar, datos))
        except fotos.FotoError as e:
            raise HTTPException(400, str(e))
    armario = _armario(request)
    try:
        o = objetivos.crear(armario, imagenes, descripcion, fuente, origen)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _en_segundo_plano(_objetivo_luego(armario, o["id"]))
    return o


@app.post("/api/objetivos/{id}/repetir", status_code=202)
async def repetir_objetivo(request: Request, id: str):
    """Lo vuelve a mirar con el armario de ahora (p. ej. después de comprar lo que faltaba)."""
    armario = _armario(request)
    try:
        o = objetivos.empezar(armario, id)
    except KeyError:
        raise HTTPException(404, "No existe ese look")
    except ValueError as e:
        raise HTTPException(409, str(e))
    _en_segundo_plano(_objetivo_luego(armario, id))
    return o


async def _objetivo_luego(armario: Armario, id: str) -> None:
    try:
        await objetivos.analizar(armario, id, perfil.texto(perfil.leer(armario)))
    except (KeyError, ValueError, ia.IAError):
        pass   # ya queda con su error
    except Exception:   # noqa: BLE001
        log.exception("Quiero este look")


@app.delete("/api/objetivos/{id}")
def borrar_objetivo(request: Request, id: str):
    if not objetivos.borrar(_armario(request), id):
        raise HTTPException(404, "No existe ese look")
    return Response(status_code=204)


@app.get("/objetivos/foto/{id}")
def foto_objetivo(request: Request, id: str):
    ruta = objetivos.carpeta(_armario(request)) / f"{id}.jpg"
    if not objetivos.ID.match(id) or not ruta.is_file():
        raise HTTPException(404, "No existe esa foto")
    return FileResponse(ruta, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000, immutable"})


@app.get("/api/perfil")
def ver_perfil(request: Request):
    return {"perfil": perfil.leer(_armario(request)),
            "campos": [{"clave": k, "etiqueta": e, "ayuda": a, "grupo": g} for k, e, a, g in perfil.CAMPOS]}


@app.put("/api/perfil")
async def cambiar_perfil(request: Request):
    return {"perfil": perfil.guardar(_armario(request), await _json(request))}


@app.post("/api/perfil/foto")
async def foto_perfil(request: Request, foto: UploadFile = File(...), tipo: str = Form(...)):
    """Claude mira la foto (cara o cuerpo entero) y rellena esa parte del perfil. La foto no se guarda."""
    if tipo not in perfil.INSTRUCCIONES:
        raise HTTPException(400, "La foto es de la cara o de cuerpo entero")
    datos = await foto.read(MAX_FOTO + 1)
    if len(datos) > MAX_FOTO:
        raise HTTPException(413, "La foto pesa más de 30 MB")
    try:
        para_ia = await asyncio.to_thread(lambda: fotos.para_ia(fotos.normalizar(datos)))
    except fotos.FotoError as e:
        raise HTTPException(400, str(e))
    try:
        campos, aviso = await perfil.analizar(para_ia, tipo)
    except ia.Saturado as e:
        raise HTTPException(503, f"{e} Prueba en un minuto.")
    except ia.IAError as e:
        raise HTTPException(502, str(e))
    armario = _armario(request)
    return {"perfil": perfil.guardar(armario, {**perfil.leer(armario), **campos}), "aviso": aviso}


@app.post("/api/looks/propio")
async def conjunto_propio(request: Request):
    """Un conjunto montado a mano: {titulo, prendas: [ids], reloj: id del reloj o null, opinar}. Con «opinar»,
    Claude da su opinión (y propone reloj si no hay); si no puede ahora, no se guarda y se puede guardar sin ella."""
    datos = await _json(request)
    ids = datos.get("prendas") if isinstance(datos.get("prendas"), list) else []
    armario = _armario(request)
    try:
        resultado = await looks.propio(armario.vestibles(), relojes.para_looks(armario), str(datos.get("titulo") or ""),
                                       [str(i) for i in ids], str(datos.get("reloj") or "") or None,
                                       bool(datos.get("opinar")), perfil=perfil.texto(perfil.leer(armario)))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except ia.Saturado as e:
        raise HTTPException(503, f"{e} Prueba en un minuto o guárdalo sin opinión.")
    except ia.IAError as e:
        raise HTTPException(502, str(e))
    return armario.guardar_look("Creado por ti", "", resultado)


@app.get("/api/relojes")
def ver_relojes(request: Request):
    """La colección entera de relojes, con sus fichas."""
    return sorted(_armario(request).relojes(), key=lambda r: str(r.get("nombre") or r["id"]).lower())


@app.post("/api/relojes", status_code=201)
async def subir_reloj(request: Request, fotos_: list[UploadFile] = File(..., alias="fotos"), nota: str = Form(""),
                      origen: str = Form("web")):
    """Un reloj nuevo con una o varias fotos (la principal primero: la esfera; luego la trasera, el movimiento…)."""
    if not 1 <= len(fotos_) <= relojes.MAX_FOTOS:
        raise HTTPException(400, f"Entre 1 y {relojes.MAX_FOTOS} fotos por reloj")
    normalizadas = []
    for f in fotos_:
        datos = await f.read(MAX_FOTO + 1)
        if len(datos) > MAX_FOTO:
            raise HTTPException(413, "Una foto pesa más de 30 MB")
        try:
            normalizadas.append(await asyncio.to_thread(fotos.normalizar, datos))
        except fotos.FotoError as e:
            raise HTTPException(400, str(e))
    origen = origen if origen in ("web", "jarvis") else "web"
    return {"id": _armario(request).crear_reloj(normalizadas, origen=origen, nota=nota)}


@app.post("/api/relojes/fotos-catalogo")
def fotos_catalogo_relojes(request: Request):
    """La foto de catálogo de todos los relojes de la colección que aún no la tienen."""
    return {"en_cola": relojes.pedir_todas(_armario(request))}


@app.post("/api/relojes/{id}/aprobar")
def aprobar_reloj(request: Request, id: str):
    try:
        return relojes.aprobar(_armario(request), id)
    except KeyError:
        raise HTTPException(404, "No hay ningún reloj pendiente con ese id")


@app.post("/api/relojes/{id}/foto")
async def foto_catalogo_reloj(request: Request, id: str):
    """Pide (o repite) la foto de catálogo de un reloj: {"indicacion": "qué corregir"} opcional."""
    try:
        datos = await request.json()
    except ValueError:
        datos = {}
    try:
        return relojes.pedir_foto(_armario(request), id, str((datos or {}).get("indicacion") or ""))
    except KeyError:
        raise HTTPException(404, "Ese reloj no existe")
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/relojes/{id}/reintentar")
def reintentar_reloj(request: Request, id: str):
    try:
        return relojes.reintentar(_armario(request), id)
    except KeyError:
        raise HTTPException(404, "Ese reloj no existe")
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/relojes/{id}/correas", status_code=202)
async def pedir_correas(request: Request, id: str):
    """Propuestas de otras correas, cada una con la foto de catálogo redibujada con ella (en segundo plano, ~2 min)."""
    armario = _armario(request)
    try:
        nuevo = correas.pedir(armario, id)
    except KeyError:
        raise HTTPException(404, "Solo para relojes de pulsera de la colección con foto de catálogo")
    except ValueError as e:
        raise HTTPException(409, str(e))
    _en_segundo_plano(correas.generar(armario, id, CLAVE_OPENAI))
    return nuevo


@app.post("/api/relojes/{id}/correas/{n}/deseo", status_code=201)
def correa_a_deseos(request: Request, id: str, n: int):
    """Apunta una de las correas propuestas en la lista de deseos, con su imagen."""
    try:
        return correas.a_deseos(_armario(request), id, n)
    except KeyError:
        raise HTTPException(404, "No existe esa propuesta")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/relojes/ponibles")
def relojes_ponibles(request: Request):
    """Los de pulsera disponibles para ponérselos: los que entran en los looks."""
    return relojes.para_looks(_armario(request))


@app.patch("/api/relojes/{id}")
async def cambiar_reloj(request: Request, id: str):
    """Cambia la ficha de un reloj (los objetos, como `ia`, se mezclan por dentro), p. ej. {"ponible": false}."""
    crudo = await request.body()
    if len(crudo) > relojes.MAX_FICHA:
        raise HTTPException(413, "La ficha es demasiado grande")
    try:
        cambios = json.loads(crudo)
    except ValueError:
        raise HTTPException(400, "El cuerpo no es JSON")
    if not isinstance(cambios, dict) or not relojes.ID_RELOJ.match(id):
        raise HTTPException(400, "Petición no válida")
    try:
        nuevo = relojes.cambiar(_armario(request), id, cambios)
    except KeyError:
        raise HTTPException(404, "Ese reloj no existe")
    except ValueError as e:
        raise HTTPException(400, str(e))
    if {"ponible", "tipo"} & set(cambios) and nuevo["id"] not in {r["id"] for r in relojes.para_looks(_armario(request))}:
        _en_segundo_plano(_relojes_de_looks_luego(_armario(request)))
    return nuevo


@app.delete("/api/relojes/{id}")
async def borrar_reloj(request: Request, id: str):
    if not relojes.ID_RELOJ.match(id) or not _armario(request).borrar_reloj(id):
        raise HTTPException(404, "Ese reloj no existe")
    _en_segundo_plano(_relojes_de_looks_luego(_armario(request)))
    return Response(status_code=204)


@app.get("/api/looks")
def listar_looks(request: Request):
    """Los looks guardados (lo último, primero) y si se están montando otros (con su petición y, si falló, el error)."""
    return {"looks": _armario(request).listar_looks(limite=MAX_LOOKS_WEB), **_looks}


@app.delete("/api/looks/{id}/{n}")
def borrar_un_look(request: Request, id: str, n: int):
    """Quita un look de su tanda (la web los enseña uno a uno); si era el último, se va la tanda entera."""
    armario = _armario(request)
    guardado = armario.look(id) if ID.match(id) else None
    looks_ = (guardado or {}).get("resultado", {}).get("looks") or []
    if not 0 <= n < len(looks_):
        raise HTTPException(404, "No existe ese look")
    probador.borrar_foto(armario, looks_[n])
    if len(looks_) == 1:
        armario.borrar_look(id)
    else:
        armario.cambiar_look(id, {**guardado["resultado"], "looks": looks_[:n] + looks_[n + 1:]})
    return Response(status_code=204)


@app.delete("/api/looks/{id}")
def borrar_look(request: Request, id: str):
    armario = _armario(request)
    guardado = armario.look(id) if ID.match(id) else None
    if not guardado or not armario.borrar_look(id):
        raise HTTPException(404, "No existe ese look")
    for l in guardado["resultado"].get("looks") or []:
        probador.borrar_foto(armario, l)
    return Response(status_code=204)


@app.get("/api/probador")
def ver_probador(request: Request):
    """Qué fotos de referencia hay para «Cómo me queda»."""
    return probador.referencias(_armario(request))


@app.post("/api/probador")
async def subir_probador(request: Request, cuerpo: UploadFile | None = File(None),
                         caras: list[UploadFile] | None = File(None)):
    """Las fotos de referencia: una de cuerpo entero y hasta tres de la cara (las que lleguen sustituyen a las de antes)."""
    async def leer(f: UploadFile) -> bytes:
        datos = await f.read(MAX_FOTO + 1)
        if len(datos) > MAX_FOTO:
            raise HTTPException(413, "La foto pesa más de 30 MB")
        return datos
    cuerpo_ = await leer(cuerpo) if cuerpo else None
    caras_ = [await leer(f) for f in (caras or [])[:len(probador.CARAS)]]
    if cuerpo_ is None and not caras_:
        raise HTTPException(400, "Elige alguna foto")
    try:
        return await asyncio.to_thread(probador.poner_referencias, _armario(request), cuerpo_, caras_)
    except fotos.FotoError as e:
        raise HTTPException(400, str(e))


@app.post("/api/looks/{id}/{n}/probar", status_code=202)
async def probar_look(request: Request, id: str, n: int):
    """Pide la foto de «Cómo me queda» de un look (o la repite). Se hace en segundo plano (~1 min)."""
    armario = _armario(request)
    guardado = armario.look(id) if ID.match(id) else None
    looks_ = guardado["resultado"].get("looks") or [] if guardado else []
    if not 0 <= n < len(looks_):
        raise HTTPException(404, "No existe ese look")
    if (looks_[n].get("probador") or {}).get("estado") == "procesando":
        raise HTTPException(409, "Ya se está haciendo")
    if not probador.referencias(armario)["cuerpo"]:
        raise HTTPException(409, "Sube primero tu foto de cuerpo entero (en tu perfil)")
    looks_[n]["probador"] = {**(looks_[n].get("probador") or {}), "estado": "procesando", "error": ""}
    armario.cambiar_look(id, guardado["resultado"])
    _en_segundo_plano(_probar_luego(armario, id, n))
    return looks_[n]


async def _probar_luego(armario: Armario, id: str, n: int) -> None:
    guardado = armario.look(id)
    if not guardado:
        return
    look = guardado["resultado"]["looks"][n]
    try:
        foto_ = await probador.generar(armario, look, perfil.leer(armario), CLAVE_OPENAI)
        nuevo = {"estado": "lista", "foto": foto_, "error": ""}
    except (ValueError, ia.IAError) as e:
        nuevo = {**(look.get("probador") or {}), "estado": "error", "error": str(e)}
    except Exception:   # noqa: BLE001 — que no se quede «procesando» para siempre
        log.exception("Cómo me queda")
        nuevo = {**(look.get("probador") or {}), "estado": "error", "error": "Ha fallado algo; prueba otra vez"}
    guardado = armario.look(id)   # puede haber cambiado mientras (p. ej. el reloj)
    if not guardado or n >= len(guardado["resultado"]["looks"]):
        probador.borrar_foto(armario, {"probador": nuevo})
        return
    actual = guardado["resultado"]["looks"][n]
    if nuevo.get("foto") and (actual.get("probador") or {}).get("foto") != nuevo["foto"]:
        probador.borrar_foto(armario, actual)   # la anterior, si se ha repetido
    actual["probador"] = nuevo
    armario.cambiar_look(id, guardado["resultado"])


@app.get("/probador/{nombre}")
def foto_probador(request: Request, nombre: str):
    """Las fotos de referencia (cuerpo, cara-1…) y las generadas (por su id)."""
    if nombre not in probador.REFERENCIAS and not probador.ID_FOTO.match(nombre):
        raise HTTPException(404, "No existe esa foto")
    ruta = probador.carpeta(_armario(request)) / f"{nombre}.jpg"
    if not ruta.is_file():
        raise HTTPException(404, "No existe esa foto")
    return FileResponse(ruta, media_type="image/jpeg", headers={"Cache-Control": "private, no-cache"})


@app.get("/api/estilo")
def ver_estilo(request: Request):
    return {**estilo.leer(_armario(request)), "motivos": estilo.MOTIVOS}


@app.post("/api/estilo/ronda", status_code=202)
async def ronda_estilo(request: Request):
    """La ronda siguiente (la primera, si no hay ninguna) o, si la última se quedó a medias, sus fotos que faltan.
    Va en segundo plano: Claude la prepara (salvo la primera) y OpenAI hace las fotos; la web lo vuelve a pedir."""
    armario = _armario(request)
    actual = estilo.leer(armario)
    rondas = actual["rondas"]
    if rondas and rondas[-1]["estado"] in ("pensando", "generando"):
        raise HTTPException(409, "Ya se está preparando una ronda")
    if rondas and rondas[-1]["estado"] == "error" and rondas[-1]["tarjetas"]:
        rondas[-1].update(estado="generando", error="")
    elif not rondas:
        rondas.append(estilo.ronda_inicial())
    elif not estilo.hay_votos(actual):
        raise HTTPException(409, "Vota antes alguna foto")
    else:
        if rondas[-1]["estado"] == "error":
            rondas.pop()   # se quedó sin preparar: se vuelve a pedir a Claude
        rondas.append({"estado": "pensando", "error": "", "lectura": "", "tarjetas": []})
    estilo.guardar(armario, actual)
    _en_segundo_plano(_ronda_luego(armario, len(rondas) - 1))
    return {**actual, "motivos": estilo.MOTIVOS}


async def _ronda_luego(armario: Armario, n: int) -> None:
    datos_perfil = perfil.leer(armario)
    try:
        actual = estilo.leer(armario)
        if actual["rondas"][n]["estado"] == "pensando":
            actual["rondas"][n] = await estilo.siguiente_ronda(actual, perfil.texto(datos_perfil))
            estilo.guardar(armario, actual)
        await estilo.generar_fotos(armario, n, datos_perfil, CLAVE_OPENAI)
    except Exception as e:   # noqa: BLE001 — que no se quede preparándose para siempre
        if not isinstance(e, ia.IAError):
            log.exception("Encuentra tu estilo")
        actual = estilo.leer(armario)
        if n < len(actual["rondas"]):
            actual["rondas"][n].update(estado="error", error=str(e) if isinstance(e, ia.IAError)
                                       else "Ha fallado algo; prueba otra vez")
            estilo.guardar(armario, actual)


@app.put("/api/estilo/voto")
async def votar_estilo(request: Request):
    datos = await _json(request)
    try:
        actual = estilo.votar(_armario(request), int(datos.get("ronda", -1)), str(datos.get("id", "")),
                              str(datos.get("voto", "")), datos.get("motivos") or [], str(datos.get("nota", "")))
    except (KeyError, ValueError):
        raise HTTPException(404, "No existe esa foto")
    return {**actual, "motivos": estilo.MOTIVOS}


@app.post("/api/estilo/rumbo")
async def rumbo_estilo(request: Request):
    """Claude escribe «Hacia dónde quieres ir» con todos los votos y lo guarda en el perfil."""
    armario = _armario(request)
    actual = estilo.leer(armario)
    if not estilo.hay_votos(actual):
        raise HTTPException(409, "Vota antes alguna foto")
    datos_perfil = perfil.leer(armario)
    try:
        texto = await estilo.rumbo(actual, perfil.texto({**datos_perfil, "rumbo": ""}))
    except ia.IAError as e:
        raise HTTPException(503, str(e))
    return {"perfil": perfil.guardar(armario, {**datos_perfil, "rumbo": texto})}


@app.delete("/api/estilo")
def empezar_estilo(request: Request):
    """Empezar de cero: borra las rondas y sus fotos (lo escrito en el perfil se queda)."""
    armario = _armario(request)
    if any(r["estado"] in ("pensando", "generando") for r in estilo.leer(armario)["rondas"]):
        raise HTTPException(409, "Espera a que acabe la ronda")
    estilo.borrar(armario)
    return {"rondas": [], "motivos": estilo.MOTIVOS}


@app.get("/estilo/{id}")
def foto_estilo(request: Request, id: str):
    ruta = estilo.carpeta(_armario(request)) / f"{id}.jpg"
    if not estilo.ID_FOTO.match(id) or not ruta.is_file():
        raise HTTPException(404, "No existe esa foto")
    return FileResponse(ruta, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000, immutable"})


@app.get("/relojes/foto/{id}")
def foto_reloj(request: Request, id: str):
    ruta = _armario(request).fotos_relojes / id
    if not relojes.ID_FOTO.match(id) or not ruta.is_file():
        raise HTTPException(404, "No existe esa foto")
    with open(ruta, "rb") as f:
        cabecera = f.read(4)
    tipo = next((t for m, t in relojes.TIPOS_FOTO.items() if cabecera.startswith(m)), "application/octet-stream")
    return FileResponse(ruta, media_type=tipo, headers={"Cache-Control": "private, max-age=31536000, immutable"})


@app.post("/api/reanudar")
def reanudar(request: Request):
    proceso.reanudar(_armario(request))
    return {"ok": True}


@app.get("/fotos/{id}/{cual}")
async def foto(request: Request, id: str, cual: str):
    if (cual not in FOTOS and cual != "recorte") or not ID.match(id):
        raise HTTPException(404, "No existe esa foto")
    if cual == "recorte":   # la de catálogo sin el blanco de alrededor, para el look en vertical (ver fotos.recorte)
        ruta = _armario(request).ruta(id, "catalogo")
        if not ruta.is_file():
            raise HTTPException(404, "No existe esa foto")
        datos = await asyncio.to_thread(fotos.recorte, ruta.read_bytes())
        return Response(datos, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000"})
    ruta = _armario(request).ruta(id, cual)
    if not ruta.is_file():
        raise HTTPException(404, "No existe esa foto")
    # La de catálogo cambia al repetirla: la web pide ?v=<actualizada> para no quedarse con la vieja
    return FileResponse(ruta, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000"})
