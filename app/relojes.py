"""La colección de relojes (antes la app pelucos): fichas en la tabla `relojes` y fotos en `datos/relojes/`.

Cada ficha es un JSON libre (nombre, marca, modelo, tipo, estado, fase, destino, tareas, notas, `ia` con el análisis y
el valor…). Lo que usa el armario es `ponible`: si Eloy lo tiene disponible para ponérselo (no lo está si espera al
relojero). En los looks solo entran los de pulsera ponibles.
"""
import re

from .datos import Armario

ID_RELOJ = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
ID_FOTO = re.compile(r"^[0-9a-f]{32}$")
MAX_FICHA = 256 * 1024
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
    cambios = {k: v for k, v in cambios.items() if k != "id"}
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
        if x.get("tipo") != "pulsera" or x.get("ponible") is not True:
            continue
        fotos = [f for f in x.get("fotos") or [] if isinstance(f, str) and ID_FOTO.match(f)]
        salida.append({"id": x["id"], "nombre": str(x.get("nombre") or x.get("modelo") or x["id"]),
                       "modelo": " ".join(str(x.get(k) or "") for k in ("marca", "modelo")).strip(),
                       "material": str(x.get("material") or ""), "destino": str(x.get("destino") or ""),
                       "resumen": str((x.get("ia") or {}).get("resumen") or ""), "foto": fotos[0] if fotos else ""})
    return salida
