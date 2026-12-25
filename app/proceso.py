"""La cola: recoge las fotos de la carpeta de entrada y saca la foto de catálogo de cada prenda, de una en una.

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
    """Procesa la siguiente prenda de la cola. Devuelve «nada», «hecha», «error», «saturado» o «pausa»."""
    p = armario.siguiente()
    if not p:
        return "nada"
    id = p["id"]
    try:
        original = armario.ruta(id, "original").read_bytes()
        ficha = p["ficha"]
        if not ficha.get("descripcion_en"):   # al repetir se aprovecha la ficha (con lo que haya corregido Eloy)
            # Primero el giro y después la ficha, con la foto ya derecha (ver ia.girar)
            rotacion = await ia.girar(await asyncio.to_thread(fotos.para_ia, original), clave_gemini,
                                      transport=transport_gemini)
            derecha = await asyncio.to_thread(fotos.para_ia, original, rotacion)
            ficha = {**await ia.describir(derecha, clave_gemini, transport=transport_gemini), "rotacion": rotacion}
            armario.cambiar(id, ficha=ficha)
        else:
            derecha = await asyncio.to_thread(fotos.para_ia, original, ficha.get("rotacion", 0))
        png, uso = await ia.planchar(derecha, ficha, clave_openai, p["indicacion"], transport=transport_openai)
        armario.sumar_intento(id, int(uso.get("total_tokens") or 0))
        armario.ruta(id, "catalogo").write_bytes(await asyncio.to_thread(fotos.catalogo, png))
        armario.cambiar(id, estado="pendiente", indicacion="", error="")
        log.info("Prenda %s lista: %s", id, ficha.get("nombre"))
        return "hecha"
    except ia.SinSaldo as e:
        armario.cambiar(id, estado="en_cola", error=str(e))
        armario.poner_ajuste("pausa", str(e))
        armario.poner_ajuste("pausa_desde", datetime.now(timezone.utc).isoformat())
        log.warning("Cola en pausa: %s", e)
        return "pausa"
    except ia.Saturado as e:
        armario.cambiar(id, estado="en_cola", error=str(e))
        log.warning("Prenda %s: %s (se reintenta)", id, e)
        return "saturado"
    except (ia.IAError, fotos.FotoError, OSError) as e:
        armario.cambiar(id, estado="error", error=str(e))
        log.warning("Prenda %s con error: %s", id, e)
        return "error"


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
