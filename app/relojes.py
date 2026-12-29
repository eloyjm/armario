"""La colección de relojes (antes la app pelucos): fichas en la tabla `relojes` y fotos en `datos/relojes/`.

Cada ficha es un JSON libre (nombre, marca, modelo, tipo, estado, fase, destino, tareas, notas, `ia` con el análisis y
el valor…). Lo que usa el armario es `ponible`: si Eloy lo tiene disponible para ponérselo (no lo está si espera al
relojero). En los looks solo entran los de pulsera ponibles y ya dados de alta.

Un reloj nuevo llega con sus fotos (la principal primero) y pasa por la cola como una prenda (datos.ALTAS_RELOJ):
Claude lo identifica, OpenAI saca la foto de catálogo y Eloy lo revisa. A uno de la colección se le puede pedir la foto
de catálogo (o repetirla) sin tocar su ficha.
"""
import re

from .datos import Armario

ID_RELOJ = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
ID_FOTO = re.compile(r"^[0-9a-f]{32}$")
MAX_FICHA = 256 * 1024
MAX_FOTOS = 6
INTERNOS = {"id", "alta", "foto", "catalogo", "fotos", "original", "error", "rotacion", "correas"}   # la cola y correas.py
TIPOS_FOTO = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG": "image/png", b"RIFF": "image/webp", b"GIF8": "image/gif"}


def mezclar(base: dict, cambios: dict) -> dict:
    """Los objetos se mezclan por dentro (p. ej. `ia`); el resto se sustituye."""
    for k, v in cambios.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k] = mezclar(dict(base[k]), v)
        else:
            base[k] = v
    return base


def cambiar(armario: Armario, id: str, cambios: dict) -> dict:
    """Cambia una ficha. KeyError si no existe; ValueError si los cambios no valen."""
    actual = armario.reloj(id)
    if actual is None:
        raise KeyError(id)
    cambios = {k: v for k, v in cambios.items() if k not in INTERNOS}
    if "ponible" in cambios and not isinstance(cambios["ponible"], bool):
        raise ValueError("«ponible» tiene que ser verdadero o falso")
    nueva = mezclar(actual, cambios)
    if not (nueva.get("nombre") or nueva.get("marca") or nueva.get("modelo")):
        raise ValueError("Ponle al menos un nombre o la marca")
    armario.poner_reloj(id, nueva)
    return armario.reloj(id)


def para_looks(armario: Armario) -> list[dict]:
    """Los relojes que puede llevar hoy (de pulsera y ponibles), con lo justo para elegir y enseñarlos."""
    salida = []
    for x in sorted(armario.relojes(), key=lambda r: r["id"]):
        if x.get("alta") != "aprobado" or x.get("tipo") != "pulsera" or x.get("ponible") is not True:
            continue
        fotos = [f for f in [x.get("catalogo"), *(x.get("fotos") or [])] if isinstance(f, str) and ID_FOTO.match(f)]
        salida.append({"id": x["id"], "nombre": str(x.get("nombre") or x.get("modelo") or x["id"]),
                       "modelo": " ".join(str(x.get(k) or "") for k in ("marca", "modelo")).strip(),
                       "material": str(x.get("material") or ""), "destino": str(x.get("destino") or ""),
                       "aspecto": str(x.get("aspecto") or ""), "resumen": str((x.get("ia") or {}).get("resumen") or ""),
                       "foto": fotos[0] if fotos else ""})
    return salida


def aprobar(armario: Armario, id: str) -> dict:
    r = armario.reloj(id)
    if r is None or r.get("alta") != "pendiente":
        raise KeyError(id)
    armario.cambiar_reloj(id, alta="aprobado")
    return armario.reloj(id)


def pedir_foto(armario: Armario, id: str, indicacion: str = "") -> dict:
    """Pone en cola la foto de catálogo (o la repite, con lo que haya que corregir)."""
    r = armario.reloj(id)
    if r is None or r.get("alta") not in ("pendiente", "aprobado"):
        raise KeyError(id)
    if r.get("foto") in ("en_cola", "procesando"):
        raise ValueError("Ya se está haciendo su foto de catálogo")
    armario.cambiar_reloj(id, foto="en_cola", indicacion=indicacion.strip()[:500], error="")
    return armario.reloj(id)


def pedir_todas(armario: Armario) -> int:
    """La foto de catálogo de todos los de la colección que aún no la tienen. Devuelve cuántos."""
    n = 0
    for r in armario.relojes():
        if r.get("alta") == "aprobado" and not r.get("catalogo") and r.get("foto") not in ("en_cola", "procesando"):
            armario.cambiar_reloj(r["id"], foto="en_cola", indicacion="", error="")
            n += 1
    return n


def reintentar(armario: Armario, id: str) -> dict:
    """Vuelve a poner en cola lo que dio error (el alta o la foto)."""
    r = armario.reloj(id)
    if r is None:
        raise KeyError(id)
    campo = "alta" if r.get("alta") == "error" else "foto" if r.get("foto") == "error" else ""
    if not campo:
        raise ValueError("No hay nada que reintentar")
    armario.cambiar_reloj(id, **{campo: "en_cola", "error": ""})
    return armario.reloj(id)
