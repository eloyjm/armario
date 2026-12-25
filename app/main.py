"""Armario: la web del catálogo de la ropa y su API.

Las fotos llegan por la web, por la carpeta de entrada (`datos/entrada`, a mano o con FileBrowser) o desde Jarvis
(`POST /api/prendas`). La cola (`app/proceso.py`) saca la foto de catálogo y la ficha de cada una y la deja
pendiente de revisión; aprobada, pasa al armario.
"""
import asyncio
import logging
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response

from . import fotos, ia, proceso
from .datos import ESTADOS, FOTOS, Armario

RAIZ = Path(__file__).resolve().parent.parent
ESTATICOS = RAIZ / "static"
DATOS = Path(os.environ.get("ARMARIO_DATOS", RAIZ / "datos"))
CLAVE_GEMINI = os.environ.get("ARMARIO_GEMINI_CLAVE", "")
CLAVE_OPENAI = os.environ.get("ARMARIO_OPENAI_CLAVE", "")
COLA = os.environ.get("ARMARIO_COLA", "1") == "1"   # los tests la apagan
MAX_FOTO = 30 * 1024 * 1024
ID = re.compile(r"^[0-9a-f]{32}$")
EDITABLES = {"nombre": str, "tipo": str, "categoria": str, "color_principal": str, "colores_secundarios": list,
             "estampado": str, "tejido": str, "corte": str, "formalidad": int, "abrigo": int, "temporada": str,
             "textos": list, "descripcion_en": str}

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def vida(app: FastAPI):
    app.state.armario = Armario(DATOS)
    tarea = asyncio.create_task(proceso.bucle(app.state.armario, CLAVE_GEMINI, CLAVE_OPENAI)) if COLA else None
    yield
    if tarea:
        tarea.cancel()


app = FastAPI(title="Armario", docs_url=None, redoc_url=None, openapi_url=None, lifespan=vida)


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
    return {"tipos": ia.TIPOS, "categorias": ia.CATEGORIAS, "temporadas": ia.TEMPORADAS}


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
async def subir(request: Request, foto: UploadFile = File(...), nota: str = Form(""), origen: str = Form("web")):
    datos = await foto.read(MAX_FOTO + 1)
    if len(datos) > MAX_FOTO:
        raise HTTPException(413, "La foto pesa más de 30 MB")
    try:
        original = await asyncio.to_thread(fotos.normalizar, datos)
    except fotos.FotoError as e:
        raise HTTPException(400, str(e))
    origen = origen if origen in ("web", "jarvis", "carpeta") else "web"
    return {"id": _armario(request).crear(original, origen=origen, nota=nota)}


@app.patch("/api/prendas/{id}")
async def cambiar(request: Request, id: str):
    p = _prenda(request, id)
    cambios = (await _json(request)).get("ficha")
    if not isinstance(cambios, dict):
        raise HTTPException(400, "Falta «ficha» con los campos a cambiar")
    ficha = dict(p["ficha"])
    for k, v in cambios.items():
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


@app.post("/api/reanudar")
def reanudar(request: Request):
    proceso.reanudar(_armario(request))
    return {"ok": True}


@app.get("/fotos/{id}/{cual}")
def foto(request: Request, id: str, cual: str):
    if cual not in FOTOS or not ID.match(id):
        raise HTTPException(404, "No existe esa foto")
    ruta = _armario(request).ruta(id, cual)
    if not ruta.is_file():
        raise HTTPException(404, "No existe esa foto")
    # La de catálogo cambia al repetirla: la web pide ?v=<actualizada> para no quedarse con la vieja
    return FileResponse(ruta, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000"})
