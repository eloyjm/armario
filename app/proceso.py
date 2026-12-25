"""La cola: recoge las fotos de la carpeta de entrada y saca la foto de catálogo de cada prenda (y de su espalda, si
se ha añadido), de una en una.

Corre dentro de la propia app (una tarea de asyncio): cada 15 s mira la carpeta y la cola. Una prenda tarda ~30 s
(Gemini ~5 s, OpenAI ~25 s); el servidor solo gira y reduce fotos, el trabajo pesado lo hacen las IA. Sin saldo en
OpenAI la cola se pausa 30 min (o hasta que se reanuda desde la web) en vez de fallar prenda a prenda.
"""
import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone

from . import fotos, ia
from .datos import Armario

log = logging.getLogger("armario")
ESPERA = 15                 # s entre vueltas
PAUSA_SIN_SALDO = 30 * 60   # s
ESPERA_SATURADO = 60        # s
FRESCO = 10                 # s: un fichero que aún se está subiendo no se toca


def importar_entrada(armario: Armario) -> list[str]:
    """Pasa las fotos de la carpeta de entrada a la cola (y las quita de allí). Lo que no es una foto válida va a
    entrada/no-validas. Devuelve los ids creados."""
    creados = []
    for f in sorted(armario.entrada.iterdir()):
        if not f.is_file() or f.name.startswith("."):
            continue
        if f.suffix.lower() not in fotos.EXTENSIONES or time.time() - f.stat().st_mtime < FRESCO:
            continue
        try:
            original = fotos.normalizar(f.read_bytes())
        except fotos.FotoError:
            destino = armario.entrada / "no-validas"
            destino.mkdir(exist_ok=True)
            f.rename(destino / f.name)
            log.warning("%s no es una foto válida: movida a no-validas", f.name)
            continue
        creados.append(armario.crear(original, origen="carpeta"))
        f.unlink()
    return creados


def en_pausa(armario: Armario) -> str:
    """El motivo de la pausa si la cola está parada por falta de saldo; vacío si no."""
    motivo, desde = armario.ajuste("pausa"), armario.ajuste("pausa_desde")
    if not motivo:
        return ""
    if desde and datetime.now(timezone.utc) - datetime.fromisoformat(desde) > timedelta(seconds=PAUSA_SIN_SALDO):
        reanudar(armario)
        return ""
    return motivo


def reanudar(armario: Armario) -> None:
    armario.poner_ajuste("pausa", "")
    armario.poner_ajuste("pausa_desde", "")


async def procesar_una(armario: Armario, clave_gemini: str, clave_openai: str,
                       transport_gemini=None, transport_openai=None) -> str:
    """Procesa lo siguiente de la cola: antes las prendas nuevas, después las espaldas. Devuelve «nada», «hecha»,
    «error», «saturado» o «pausa»."""
    p = armario.siguiente()
    if p:
        return await _con_errores(armario, p["id"], "estado", "error",
                                  _prenda(armario, p, clave_gemini, clave_openai, transport_gemini, transport_openai))
    p = armario.siguiente_espalda()
    if p:
        return await _con_errores(armario, p["id"], "espalda", "espalda_error",
                                  _espalda(armario, p, clave_gemini, clave_openai, transport_gemini, transport_openai))
    return "nada"


async def _con_errores(armario: Armario, id: str, campo: str, campo_error: str, trabajo) -> str:
    """Corre `trabajo` y reparte los fallos: sin saldo pausa la cola, saturado vuelve a la cola, el resto «error»."""
    try:
        await trabajo
        return "hecha"
    except ia.SinSaldo as e:
        armario.cambiar(id, **{campo: "en_cola", campo_error: str(e)})
        armario.poner_ajuste("pausa", str(e))
        armario.poner_ajuste("pausa_desde", datetime.now(timezone.utc).isoformat())
        log.warning("Cola en pausa: %s", e)
        return "pausa"
    except ia.Saturado as e:
        armario.cambiar(id, **{campo: "en_cola", campo_error: str(e)})
        log.warning("Prenda %s: %s (se reintenta)", id, e)
        return "saturado"
    except (ia.IAError, fotos.FotoError, OSError) as e:
        armario.cambiar(id, **{campo: "error", campo_error: str(e)})
        log.warning("Prenda %s con error: %s", id, e)
        return "error"


async def _derecha(original: bytes, clave_gemini: str, transport) -> tuple[bytes, int]:
    """La foto lista para la IA, ya derecha, y el giro aplicado (ver ia.girar)."""
    rotacion = await ia.girar(await asyncio.to_thread(fotos.para_ia, original), clave_gemini, transport=transport)
    return await asyncio.to_thread(fotos.para_ia, original, rotacion), rotacion


async def _prenda(armario: Armario, p: dict, clave_gemini: str, clave_openai: str, tg, to) -> None:
    id = p["id"]
    original = armario.ruta(id, "original").read_bytes()
    ficha = p["ficha"]
    if not ficha.get("descripcion_en"):   # al repetir se aprovecha la ficha (con lo que haya corregido Eloy)
        # Primero el giro y después la ficha, con la foto ya derecha
        derecha, rotacion = await _derecha(original, clave_gemini, tg)
        ficha = {**await ia.describir(derecha, clave_gemini, transport=tg), "rotacion": rotacion}
        armario.cambiar(id, ficha=ficha)
    else:
        derecha = await asyncio.to_thread(fotos.para_ia, original, ficha.get("rotacion", 0))
    png, uso = await ia.planchar(derecha, ficha, clave_openai, p["indicacion"], transport=to)
    armario.sumar_intento(id, int(uso.get("total_tokens") or 0))
    armario.ruta(id, "catalogo").write_bytes(await asyncio.to_thread(fotos.catalogo, png))
    armario.cambiar(id, estado="pendiente", indicacion="", error="")
    log.info("Prenda %s lista: %s", id, ficha.get("nombre"))


async def _espalda(armario: Armario, p: dict, clave_gemini: str, clave_openai: str, tg, to) -> None:
    """La foto de catálogo de la espalda. Se describe la propia foto de atrás (sus textos y detalles, no los del
    delantero); de la ficha de la prenda solo se toma la categoría."""
    id = p["id"]
    derecha, _ = await _derecha(armario.ruta(id, "espalda-original").read_bytes(), clave_gemini, tg)
    atras = {**await ia.describir(derecha, clave_gemini, transport=tg), "categoria": p["ficha"].get("categoria")}
    png, uso = await ia.planchar(derecha, atras, clave_openai, transport=to, espalda=True)
    armario.sumar_intento(id, int(uso.get("total_tokens") or 0))
    armario.ruta(id, "espalda").write_bytes(await asyncio.to_thread(fotos.catalogo, png))
    armario.cambiar(id, espalda="lista", espalda_error="")
    log.info("Espalda de %s lista", id)


async def bucle(armario: Armario, clave_gemini: str, clave_openai: str) -> None:
    while True:
        try:
            importar_entrada(armario)
            while not en_pausa(armario):
                r = await procesar_una(armario, clave_gemini, clave_openai)
                if r == "saturado":
                    await asyncio.sleep(ESPERA_SATURADO)
                    break
                if r == "nada":
                    break
                importar_entrada(armario)
        except Exception:  # noqa: BLE001 — la cola no puede morir por un fallo raro: se apunta y sigue
            log.exception("Fallo en la cola")
        await asyncio.sleep(ESPERA)
