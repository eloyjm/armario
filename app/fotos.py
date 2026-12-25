"""Tratamiento de las fotos con Pillow: abrir (también HEIC del iPhone), girar y guardar en JPEG."""
import io

from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

register_heif_opener()
Image.MAX_IMAGE_PIXELS = 60_000_000   # una foto de móvil anda por 12–48 Mpx; más, se rechaza

LADO_ORIGINAL = 2048   # la original se guarda reducida: de sobra para Gemini, OpenAI y para verla
LADO_IA = 1536
EXTENSIONES = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp"}


class FotoError(Exception):
    """El fichero no es una foto que se pueda abrir."""


def _abrir(datos: bytes) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(datos))
        img = ImageOps.exif_transpose(img)   # la orientación que dice la cámara
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError):
        raise FotoError("El fichero no es una imagen válida (JPEG, PNG, HEIC o WebP).") from None
    if img.mode not in ("RGB", "L"):
        fondo = Image.new("RGB", img.size, "white")
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            fondo.paste(img, mask=img.getchannel("A"))
            img = fondo
        else:
            img = img.convert("RGB")
    return img.convert("RGB")


def _jpeg(img: Image.Image, calidad: int = 90) -> bytes:
    salida = io.BytesIO()
    img.save(salida, "JPEG", quality=calidad, optimize=True)
    return salida.getvalue()


def normalizar(datos: bytes) -> bytes:
    """La original tal como se guarda: con la orientación de la cámara aplicada, como mucho 2048 px, en JPEG."""
    img = _abrir(datos)
    img.thumbnail((LADO_ORIGINAL, LADO_ORIGINAL))
    return _jpeg(img)


def para_ia(datos: bytes, rotacion: int = 0, lado: int = LADO_IA) -> bytes:
    """JPEG para mandar a la IA: girado `rotacion` grados en sentido horario y como mucho `lado` px."""
    img = _abrir(datos)
    if rotacion in (90, 180, 270):
        img = img.rotate(-rotacion, expand=True)   # PIL gira en sentido antihorario
    img.thumbnail((lado, lado))
    return _jpeg(img, 88)


def catalogo(png: bytes) -> bytes:
    """La foto de catálogo que devuelve OpenAI (PNG de ~1,5 MB), en JPEG (~200 KB)."""
    return _jpeg(_abrir(png), 92)
