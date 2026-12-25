import asyncio
import base64
import io
import json
import os
import time

from PIL import Image

from app import fotos, proceso
from conftest import FICHA, jpeg, openai


def correr(armario, o=None):
    return asyncio.run(proceso.procesar_una(armario, "o", o or openai()))


def _envejecer(ruta):
    antes = time.time() - 60
    os.utime(ruta, (antes, antes))


def test_importa_la_carpeta_de_entrada(armario):
    (armario.entrada / "polo.jpg").write_bytes(jpeg(3000, 2000))
    (armario.entrada / "roto.png").write_bytes(b"no soy una foto")
    (armario.entrada / "notas.txt").write_text("se ignora")
    (armario.entrada / "subiendo.jpg").write_bytes(jpeg())   # recién llegado: aún no
    for f in ("polo.jpg", "roto.png", "notas.txt"):
        _envejecer(armario.entrada / f)
    ids = proceso.importar_entrada(armario)
    assert len(ids) == 1
    p = armario.obtener(ids[0])
    assert p["estado"] == "en_cola" and p["origen"] == "carpeta"
    assert max(Image.open(armario.ruta(ids[0], "original")).size) == fotos.LADO_ORIGINAL
    assert sorted(f.name for f in armario.entrada.iterdir()) == ["no-validas", "notas.txt", "subiendo.jpg"]
    assert (armario.entrada / "no-validas" / "roto.png").exists()


def test_procesa_una_prenda(armario, claude):
    id = armario.crear(fotos.normalizar(jpeg(60, 40)))
    vistas_o = []
    assert correr(armario, o=openai(vistas_o)) == "hecha"
    # Dos preguntas a Claude: el giro con la foto tal cual y la ficha con la foto ya derecha
    assert [Image.open(io.BytesIO(foto)).size for _, foto in claude.vistas] == [(60, 40), (40, 60)]
    p = armario.obtener(id)
    assert p["estado"] == "pendiente" and p["ficha"]["nombre"] == "Polo rojo Brave Soul"
    assert p["intentos"] == 1 and p["tokens_imagen"] == 3100
    assert Image.open(armario.ruta(id, "catalogo")).format == "JPEG"
    # La foto que va a OpenAI ya está derecha: la ficha dice 90° → de 60x40 a 40x60
    cuerpo = vistas_o[0].content
    inicio = cuerpo.index(b"\xff\xd8")
    assert Image.open(io.BytesIO(cuerpo[inicio:])).size == (40, 60)
    assert correr(armario) == "nada"


def test_repetir_usa_la_ficha_corregida_y_la_indicacion(armario, claude):
    id = armario.crear(fotos.normalizar(jpeg()))
    correr(armario)
    armario.cambiar(id, ficha={**armario.obtener(id)["ficha"], "nombre": "Mi polo"}, estado="en_cola",
                    indicacion="la franja es más ancha")
    claude.vistas.clear()
    vistas_o = []
    assert correr(armario, openai(vistas_o)) == "hecha"
    assert claude.vistas == []                           # no vuelve a describirla
    assert "la franja es más ancha".encode() in vistas_o[0].content
    p = armario.obtener(id)
    assert p["ficha"]["nombre"] == "Mi polo" and p["indicacion"] == "" and p["intentos"] == 2


def test_sin_saldo_pausa_la_cola(armario):
    id = armario.crear(fotos.normalizar(jpeg()))
    assert correr(armario, o=openai(codigo=429, error={"code": "insufficient_quota"})) == "pausa"
    assert armario.obtener(id)["estado"] == "en_cola"
    assert "saldo" in proceso.en_pausa(armario)
    proceso.reanudar(armario)
    assert proceso.en_pausa(armario) == ""


def test_la_pausa_caduca(armario):
    armario.poner_ajuste("pausa", "sin saldo")
    armario.poner_ajuste("pausa_desde", "2020-01-01T00:00:00+00:00")
    assert proceso.en_pausa(armario) == ""


def test_saturado_vuelve_a_la_cola_y_error_se_queda(armario):
    id = armario.crear(fotos.normalizar(jpeg()))
    assert correr(armario, o=openai(codigo=503)) == "saturado"
    p = armario.obtener(id)
    assert p["estado"] == "en_cola" and "no está disponible" in p["error"]
    assert correr(armario, o=openai(codigo=400, error={"code": "moderation_blocked"})) == "error"
    assert armario.obtener(id)["estado"] == "error"


def test_claude_saturado_vuelve_a_la_cola(armario, claude):
    from app import ia
    id = armario.crear(fotos.normalizar(jpeg()))
    claude.respuestas = [ia.Saturado("Claude no está disponible ahora mismo.")]
    assert correr(armario) == "saturado"
    assert armario.obtener(id)["estado"] == "en_cola" and "Claude" in armario.obtener(id)["error"]
    assert correr(armario) == "hecha"


def test_lo_que_se_quedo_procesando_vuelve_a_la_cola(armario):
    from app.datos import Armario
    id = armario.crear(fotos.normalizar(jpeg()))
    armario.siguiente()
    assert armario.obtener(id)["estado"] == "procesando"
    assert Armario(armario.carpeta).obtener(id)["estado"] == "en_cola"


def test_fotos_heic_png_y_giros():
    from pillow_heif import from_pillow
    img = Image.new("RGBA", (50, 30), (255, 0, 0, 128))
    salida = io.BytesIO()
    img.save(salida, "PNG")
    assert Image.open(io.BytesIO(fotos.normalizar(salida.getvalue()))).mode == "RGB"
    heic = io.BytesIO()
    from_pillow(Image.new("RGB", (50, 30), "blue")).save(heic)
    assert Image.open(io.BytesIO(fotos.normalizar(heic.getvalue()))).size == (50, 30)
    assert Image.open(io.BytesIO(fotos.para_ia(jpeg(50, 30), 270))).size == (30, 50)
    try:
        fotos.normalizar(b"nada")
        raise AssertionError("tenía que fallar")
    except fotos.FotoError:
        pass


def test_el_json_de_la_ficha_se_guarda_tal_cual(armario):
    id = armario.crear(b"x")
    armario.cambiar(id, ficha=FICHA)
    assert armario.obtener(id)["ficha"] == json.loads(json.dumps(FICHA))


def test_espalda_describe_la_foto_de_atras_y_queda_lista(armario, claude):
    id = armario.crear(fotos.normalizar(jpeg()))
    armario.cambiar(id, estado="aprobada", ficha=FICHA)
    armario.ruta(id, "espalda-original").write_bytes(fotos.normalizar(jpeg(color="blue")))
    armario.cambiar(id, espalda="en_cola")
    atras = {**FICHA, "categoria": "abajo", "textos": ["10"], "descripcion_en": "Plain back with a big number 10."}
    claude.respuestas = [atras, atras]
    vo = []
    assert correr(armario, openai(vo)) == "hecha"
    p = armario.obtener(id)
    assert p["espalda"] == "lista" and p["estado"] == "aprobada" and p["intentos"] == 1
    assert p["ficha"] == FICHA                       # la ficha de la prenda no se toca
    assert armario.ruta(id, "espalda").is_file()
    assert len(claude.vistas) == 2                           # giro + descripción de la espalda
    prompt = next(parte for parte in vo[0].content.split(b"\r\n\r\n") if b"back view" in parte).decode()
    assert "number 10" in prompt and '"10"' in prompt and "BRAVE" not in prompt
    assert "Proportions" in prompt                           # categoría de la prenda (arriba), no la de la foto


def test_las_prendas_nuevas_van_antes_que_las_espaldas(armario):
    vieja = armario.crear(fotos.normalizar(jpeg()))
    armario.cambiar(vieja, estado="aprobada", ficha=FICHA)
    armario.ruta(vieja, "espalda-original").write_bytes(fotos.normalizar(jpeg()))
    armario.cambiar(vieja, espalda="en_cola")
    nueva = armario.crear(fotos.normalizar(jpeg()))
    assert correr(armario) == "hecha"
    assert armario.obtener(nueva)["estado"] == "pendiente" and armario.obtener(vieja)["espalda"] == "en_cola"
    assert armario.recuento()["espaldas_en_proceso"] == 1


def test_espalda_con_error_o_saturada(armario):
    id = armario.crear(fotos.normalizar(jpeg()))
    armario.cambiar(id, estado="aprobada", ficha=FICHA, espalda="en_cola")   # sin foto de espalda: error
    assert correr(armario) == "error"
    p = armario.obtener(id)
    assert p["espalda"] == "error" and p["espalda_error"] and p["estado"] == "aprobada" and not p["error"]
    armario.ruta(id, "espalda-original").write_bytes(fotos.normalizar(jpeg()))
    armario.cambiar(id, espalda="en_cola")
    assert correr(armario, o=openai(codigo=503)) == "saturado"
    assert armario.obtener(id)["espalda"] == "en_cola"


def test_recorte_quita_el_blanco_de_alrededor():
    img = Image.new("RGB", (400, 600), "white")
    img.paste(Image.new("RGB", (100, 200), "red"), (150, 300))
    salida = io.BytesIO(); img.save(salida, "JPEG")
    recortada = Image.open(io.BytesIO(fotos.recorte(salida.getvalue())))
    assert 100 <= recortada.width <= 116 and 200 <= recortada.height <= 216      # la prenda y un margen del 3 %
    blanca = jpeg(50, 50, "white")
    assert fotos.recorte(blanca) == blanca
