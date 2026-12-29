"""La lista de deseos: relojes y camisetas de la colección y ropa de las tiendas que Eloy quiere tener.

Se guarda como JSON en `ajustes` (clave «deseos») y las fotos en `datos/deseos/<id>.jpg` (reducidas con
fotos.normalizar). Cada deseo: {"id", "tipo": "reloj" | "camiseta", "titulo", "detalle", "precio" (euros o null),
"enlace", "nota", "foto" (si tiene), "creado"}. En las camisetas, el título es «Equipo · temporada» y el detalle la
equipación.
La ropa se apunta con el corazón de un producto de tienda (plan de renovación, «Quiero este look», «un paso más»):
tipo «ropa», con su tienda, color e `imagen` (la foto de la tienda, una URL https; no se descarga). Una prenda está
una sola vez (por su enlace).
"""
import json
import secrets
from datetime import datetime, timezone
from pathlib import Path

from .datos import Armario

TIPOS = ("reloj", "camiseta", "ropa")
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


def anadir_producto(armario: Armario, p: dict) -> dict:
    """Un producto de tienda (tiendas.py: tienda, nombre, precio, color, foto, url) a la lista, como «ropa». Si ya
    está (mismo enlace), devuelve el que había. ValueError si le falta el nombre o el enlace, o la foto no es https."""
    enlace, imagen = str(p.get("url") or "").strip(), str(p.get("foto") or "").strip()
    if not enlace.startswith("https://"):
        raise ValueError("El producto no tiene enlace a la tienda")
    if imagen and not imagen.startswith("https://"):
        raise ValueError("La foto tiene que ser de la tienda (https://…)")
    ya = next((d for d in leer(armario) if d.get("tipo") == "ropa" and d.get("enlace") == enlace), None)
    if ya:
        return ya
    deseo = anadir(armario, {"tipo": "ropa", "titulo": p.get("nombre"), "detalle": p.get("detalle"),
                             "precio": p.get("precio"), "enlace": enlace})
    extra = {"tienda": str(p.get("tienda") or "")[:30], "color": str(p.get("color") or "")[:120], "imagen": imagen[:600]}
    lista = [{**d, **extra} if d["id"] == deseo["id"] else d for d in leer(armario)]
    armario.poner_ajuste(CLAVE, json.dumps(lista, ensure_ascii=False))
    return {**deseo, **extra}


def quitar(armario: Armario, id: str) -> bool:
    lista = leer(armario)
    nueva = [d for d in lista if d.get("id") != id]
    if len(nueva) == len(lista):
        return False
    armario.poner_ajuste(CLAVE, json.dumps(nueva, ensure_ascii=False))
    (carpeta(armario) / f"{id}.jpg").unlink(missing_ok=True)
    return True
