"""La lista de deseos de la colección: relojes y camisetas que Eloy quiere tener, cada uno con su foto si la hay.

Se guarda como JSON en `ajustes` (clave «deseos») y las fotos en `datos/deseos/<id>.jpg` (reducidas con
fotos.normalizar). Cada deseo: {"id", "tipo": "reloj" | "camiseta", "titulo", "detalle", "precio" (euros o null),
"enlace", "nota", "foto" (si tiene), "creado"}. En las camisetas, el título es «Equipo · temporada» y el detalle la
equipación.
"""
import json
import secrets
from datetime import datetime, timezone
from pathlib import Path

from .datos import Armario

TIPOS = ("reloj", "camiseta")
CLAVE = "deseos"
MAX = 200


def carpeta(armario: Armario) -> Path:
    c = armario.carpeta / "deseos"
    c.mkdir(parents=True, exist_ok=True)
    return c


def leer(armario: Armario) -> list[dict]:
    try:
        lista = json.loads(armario.ajuste(CLAVE, "[]"))
    except ValueError:
        lista = []
    return lista if isinstance(lista, list) else []


def _precio(v) -> float | None:
    try:
        p = round(float(str(v).replace("€", "").replace(",", ".").strip()), 2)
    except (TypeError, ValueError):
        return None
    return p if 0 <= p < 10_000_000 else None


def anadir(armario: Armario, datos: dict, foto: bytes | None = None) -> dict:
    """ValueError si falta el título, el tipo no vale, el enlace no es una web o la lista está llena. `foto`: un JPEG
    ya normalizado."""
    texto = lambda k, n: str(datos.get(k) or "").strip()[:n]
    if datos.get("tipo") not in TIPOS:
        raise ValueError(f"Tipos: {', '.join(TIPOS)}")
    if not texto("titulo", 120):
        raise ValueError("El nombre es obligatorio")
    enlace = texto("enlace", 500)
    if enlace and not enlace.startswith(("https://", "http://")):
        raise ValueError("El enlace tiene que ser una web (https://…)")
    lista = leer(armario)
    if len(lista) >= MAX:
        raise ValueError(f"La lista ya tiene {MAX}")
    deseo = {"id": secrets.token_hex(16), "tipo": datos["tipo"], "titulo": texto("titulo", 120),
             "detalle": texto("detalle", 300), "precio": _precio(datos.get("precio")) if datos.get("precio") else None,
             "enlace": enlace, "nota": texto("nota", 300), "foto": bool(foto),
             "creado": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if foto:
        (carpeta(armario) / f"{deseo['id']}.jpg").write_bytes(foto)
    armario.poner_ajuste(CLAVE, json.dumps(lista + [deseo], ensure_ascii=False))
    return deseo


def quitar(armario: Armario, id: str) -> bool:
    lista = leer(armario)
    nueva = [d for d in lista if d.get("id") != id]
    if len(nueva) == len(lista):
        return False
    armario.poner_ajuste(CLAVE, json.dumps(nueva, ensure_ascii=False))
    (carpeta(armario) / f"{id}.jpg").unlink(missing_ok=True)
    return True
