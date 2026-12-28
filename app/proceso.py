"""La cola: recoge las fotos de la carpeta de entrada y saca la foto de catálogo de cada prenda (y de su espalda, si
se ha añadido) y de cada reloj (los nuevos, además, se identifican), de uno en uno.

Corre dentro de la propia app (una tarea de asyncio): cada 15 s mira la carpeta y la cola. Una prenda tarda ~30 s
(Claude ~5 s, OpenAI ~25 s); el servidor solo gira y reduce fotos, el trabajo pesado lo hacen las IA. Sin saldo en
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


async def procesar_una(armario: Armario, clave_openai: str, transport_openai=None) -> str:
    """Procesa lo siguiente de la cola: antes las prendas nuevas, después las espaldas y luego los relojes. Devuelve
    «nada», «hecha», «error», «saturado» o «pausa»."""
    p = armario.siguiente()
    if p:
        return await _con_errores(armario, lambda **c: armario.cambiar(p["id"], **c), "estado", "error",
                                  _prenda(armario, p, clave_openai, transport_openai))
    p = armario.siguiente_espalda()
    if p:
        return await _con_errores(armario, lambda **c: armario.cambiar(p["id"], **c), "espalda", "espalda_error",
                                  _espalda(armario, p, clave_openai, transport_openai))
    siguiente = armario.siguiente_reloj()
    if siguiente:
        r, campo = siguiente
        trabajo = _alta_reloj if campo == "alta" else _foto_reloj
        return await _con_errores(armario, lambda **c: armario.cambiar_reloj(r["id"], **c), campo, "error",
                                  trabajo(armario, r, clave_openai, transport_openai))
    return "nada"


async def _con_errores(armario: Armario, poner, campo: str, campo_error: str, trabajo) -> str:
    """Corre `trabajo` y reparte los fallos: sin saldo pausa la cola, saturado vuelve a la cola, el resto «error».
    `poner(**campos)` cambia la prenda o el reloj."""
    try:
        await trabajo
        return "hecha"
    except ia.SinSaldo as e:
        poner(**{campo: "en_cola", campo_error: str(e)})
        armario.poner_ajuste("pausa", str(e))
        armario.poner_ajuste("pausa_desde", datetime.now(timezone.utc).isoformat())
        log.warning("Cola en pausa: %s", e)
        return "pausa"
    except ia.Saturado as e:
        poner(**{campo: "en_cola", campo_error: str(e)})
        log.warning("Cola: %s (se reintenta)", e)
        return "saturado"
    except (ia.IAError, fotos.FotoError, OSError) as e:
        poner(**{campo: "error", campo_error: str(e)})
        log.warning("Cola, con error: %s", e)
        return "error"


async def _derecha(original: bytes, reloj: bool = False) -> tuple[bytes, int]:
    """La foto lista para la IA, ya derecha, y el giro aplicado (ver ia.girar)."""
    rotacion = await ia.girar(await asyncio.to_thread(fotos.para_ia, original), reloj)
    return await asyncio.to_thread(fotos.para_ia, original, rotacion), rotacion


async def _prenda(armario: Armario, p: dict, clave_openai: str, to) -> None:
    id = p["id"]
    original = armario.ruta(id, "original").read_bytes()
    ficha = p["ficha"]
    if not ficha.get("descripcion_en"):   # al repetir se aprovecha la ficha (con lo que haya corregido Eloy)
        # Primero el giro y después la ficha, con la foto ya derecha. Lo de la colección (si es una camiseta de
        # fútbol) se conserva y se identifica antes de pagar la imagen
        derecha, rotacion = await _derecha(original)
        coleccion = {k: ficha[k] for k in ("coleccion", "ponible", "futbol") if k in ficha}
        ficha = {**await ia.describir(derecha), "rotacion": rotacion, **coleccion}
        if ficha.get("coleccion") == "futbol" and not ficha.get("futbol"):
            ficha["futbol"] = await ia.identificar_camiseta([derecha, *await _espalda_derecha(armario, id)])
            ficha["nombre"] = ia.nombre_camiseta(ficha["futbol"])
        armario.cambiar(id, ficha=ficha)
    else:
        derecha = await asyncio.to_thread(fotos.para_ia, original, ficha.get("rotacion", 0))
    png, uso = await ia.planchar(derecha, ficha, clave_openai, p["indicacion"], transport=to)
    armario.sumar_intento(id, int(uso.get("total_tokens") or 0))
    armario.ruta(id, "catalogo").write_bytes(await asyncio.to_thread(fotos.catalogo, png))
    armario.cambiar(id, estado="pendiente", indicacion="", error="")
    log.info("Prenda %s lista: %s", id, ficha.get("nombre"))


async def _espalda_derecha(armario: Armario, id: str) -> list[bytes]:
    """La foto de la espalda ya derecha, si se subió con la prenda (en una camiseta, el dorsal y el nombre)."""
    ruta = armario.ruta(id, "espalda-original")
    return [(await _derecha(ruta.read_bytes()))[0]] if ruta.exists() else []


async def _espalda(armario: Armario, p: dict, clave_openai: str, to) -> None:
    """La foto de catálogo de la espalda. Se describe la propia foto de atrás (sus textos y detalles, no los del
    delantero); de la ficha de la prenda solo se toma la categoría."""
    id = p["id"]
    derecha, _ = await _derecha(armario.ruta(id, "espalda-original").read_bytes())
    atras = {**await ia.describir(derecha), "categoria": p["ficha"].get("categoria")}
    png, uso = await ia.planchar(derecha, atras, clave_openai, transport=to, espalda=True)
    armario.sumar_intento(id, int(uso.get("total_tokens") or 0))
    armario.ruta(id, "espalda").write_bytes(await asyncio.to_thread(fotos.catalogo, png))
    armario.cambiar(id, espalda="lista", espalda_error="")
    log.info("Espalda de %s lista", id)


async def _catalogo_reloj(armario: Armario, r: dict, derecha: bytes, clave_openai: str, to) -> str:
    """Saca la foto de catálogo del reloj (a partir de su foto principal, ya derecha) y devuelve su id."""
    ficha = {"categoria": "reloj", "tipo": r.get("tipo", ""), "nombre": r.get("nombre", ""),
             "descripcion_en": r.get("descripcion_en", ""),
             "textos": r.get("textos") or []}
    png, uso = await ia.planchar(derecha, ficha, clave_openai, r.get("indicacion", ""), transport=to)
    nueva = armario.foto_reloj(await asyncio.to_thread(fotos.catalogo, png))
    vieja = r.get("catalogo")
    if isinstance(vieja, str) and len(vieja) == 32:
        (armario.fotos_relojes / vieja).unlink(missing_ok=True)
    return nueva


async def _alta_reloj(armario: Armario, r: dict, clave_openai: str, to) -> None:
    """Un reloj nuevo: se pone derecha cada foto, Claude lo identifica con todas y se saca la foto de catálogo."""
    derechas = []
    for i, id_foto in enumerate(r["fotos"]):
        derecha, rotacion = await _derecha((armario.fotos_relojes / id_foto).read_bytes(), reloj=True)
        derechas.append(derecha)
        if i == 0:
            primera = rotacion
    ficha = await ia.identificar_reloj(derechas)
    r = {**r, **ficha, "rotacion": primera}
    catalogo = await _catalogo_reloj(armario, r, derechas[0], clave_openai, to)
    ficha["ia"]["fecha"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    armario.cambiar_reloj(r["id"], **ficha, rotacion=primera, catalogo=catalogo, alta="pendiente", indicacion="", error="")
    log.info("Reloj %s identificado: %s", r["id"], ficha["nombre"])


async def _foto_reloj(armario: Armario, r: dict, clave_openai: str, to) -> None:
    """La foto de catálogo de un reloj que ya tiene ficha (los que venían de pelucos o al repetirla). Si no tiene la
    descripción para la imagen o la de su aspecto (para los looks), Claude las saca de la foto (sin tocar el resto de
    la ficha). Antes de pagar la imagen: si Claude falla, no se ha gastado nada."""
    original = (armario.fotos_relojes / (r.get("original") or r["fotos"][0])).read_bytes()
    if r.get("descripcion_en"):
        derecha = await asyncio.to_thread(fotos.para_ia, original, r.get("rotacion", 0))
        extra = {} if r.get("aspecto") else {"aspecto": await ia.aspecto_reloj(derecha)}
    else:
        derecha, rotacion = await _derecha(original, reloj=True)
        ficha = await ia.identificar_reloj([derecha])
        extra = {"descripcion_en": ficha["descripcion_en"], "textos": ficha["textos"], "rotacion": rotacion,
                 "aspecto": r.get("aspecto") or ficha["aspecto"]}
    catalogo = await _catalogo_reloj(armario, {**r, **extra}, derecha, clave_openai, to)
    armario.cambiar_reloj(r["id"], **extra, catalogo=catalogo, foto="", indicacion="", error="")
    log.info("Foto de catálogo del reloj %s lista", r["id"])


async def bucle(armario: Armario, clave_openai: str) -> None:
    while True:
        try:
            importar_entrada(armario)
            while not en_pausa(armario):
                r = await procesar_una(armario, clave_openai)
                if r == "saturado":
                    await asyncio.sleep(ESPERA_SATURADO)
                    break
                if r == "nada":
                    break
                importar_entrada(armario)
        except Exception:  # noqa: BLE001 — la cola no puede morir por un fallo raro: se apunta y sigue
            log.exception("Fallo en la cola")
        await asyncio.sleep(ESPERA)
