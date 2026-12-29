"""Las prendas, en SQLite (`datos/armario.db`), y sus fotos como ficheros (`datos/fotos/<id>-original.jpg` y
`<id>-catalogo.jpg`, y si tiene espalda `<id>-espalda-original.jpg` y `<id>-espalda.jpg`). Las camisetas de fútbol
son prendas con `ficha.coleccion = "futbol"`. Los relojes (la colección que antes era la app pelucos) en la tabla
`relojes`, un JSON por reloj, y sus fotos en `datos/relojes/<id de 32 hex>`.
La app es la única que escribe aquí; Jarvis y el resto pasan por la API."""
import json
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

# en_cola → procesando → pendiente (la revisa Eloy) → aprobada. «Repetir» vuelve a en_cola; un fallo deja «error».
ESTADOS = ("en_cola", "procesando", "pendiente", "aprobada", "error")
# Relojes (en su JSON): «alta» en_cola → procesando → pendiente (lo revisa Eloy) → aprobado (en la colección), o
# error; «foto» (la foto de catálogo pedida para uno ya dado de alta): '' → en_cola → procesando → '' (o error).
ALTAS_RELOJ = ("en_cola", "procesando", "pendiente", "aprobado", "error")
# La espalda es opcional y no pasa por revisión: '' (sin espalda) → en_cola → procesando → lista (o error).
ESTADOS_ESPALDA = ("", "en_cola", "procesando", "lista", "error")
FOTOS = ("original", "catalogo", "espalda-original", "espalda")
# Prendas que además son de una colección (`ficha.coleccion`): las camisetas de fútbol, con sus datos en `ficha.futbol`
COLECCIONES = ("futbol",)
ESQUEMA = """
CREATE TABLE IF NOT EXISTS prendas (
    id TEXT PRIMARY KEY,
    estado TEXT NOT NULL,
    ficha TEXT NOT NULL DEFAULT '{}',       -- JSON: nombre, tipo, categoria, colores, corte, textos, descripcion_en…
    nota TEXT NOT NULL DEFAULT '',          -- lo que dijo Eloy al subirla
    indicacion TEXT NOT NULL DEFAULT '',    -- qué corregir al repetir la foto de catálogo
    error TEXT NOT NULL DEFAULT '',
    origen TEXT NOT NULL DEFAULT 'web',     -- web, carpeta o jarvis
    intentos INTEGER NOT NULL DEFAULT 0,    -- fotos de catálogo generadas (cada una cuesta)
    tokens_imagen INTEGER NOT NULL DEFAULT 0,
    espalda TEXT NOT NULL DEFAULT '',       -- ver ESTADOS_ESPALDA
    espalda_error TEXT NOT NULL DEFAULT '',
    creada TEXT NOT NULL,
    actualizada TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS looks (
    id TEXT PRIMARY KEY,
    peticion TEXT NOT NULL DEFAULT '',      -- lo que pidió Eloy («cena un poco formal»)
    prenda TEXT NOT NULL DEFAULT '',        -- la prenda con la que tenía que ir, si la había
    resultado TEXT NOT NULL,                -- JSON: looks (prendas, reloj, porqué) y aviso
    creado TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ajustes (clave TEXT PRIMARY KEY, valor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS relojes (
    id TEXT PRIMARY KEY,
    datos TEXT NOT NULL,                    -- JSON: nombre, marca, tipo, ponible, estado, fase, tareas, ia (valor…)…
    actualizado TEXT NOT NULL
);
"""


def ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Armario:
    def __init__(self, carpeta: Path):
        self.carpeta = carpeta
        self.fotos = carpeta / "fotos"
        self.entrada = carpeta / "entrada"
        self.fotos_relojes = carpeta / "relojes"
        for d in (self.fotos, self.entrada, self.fotos_relojes):
            d.mkdir(parents=True, exist_ok=True)
        with closing(self._bd()) as c:
            c.executescript(ESQUEMA)
            # Lo que se quedó a medias al reiniciar vuelve a la cola
            c.execute("UPDATE prendas SET estado = 'en_cola' WHERE estado = 'procesando'")
            c.execute("UPDATE prendas SET espalda = 'en_cola' WHERE espalda = 'procesando'")
            c.commit()
        for r in self.relojes():
            for campo in ("alta", "foto"):
                if r.get(campo) == "procesando":
                    self.cambiar_reloj(r["id"], **{campo: "en_cola"})

    def _bd(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.carpeta / "armario.db", timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode = WAL")
        return c

    # --- fotos ------------------------------------------------------------------
    def ruta(self, id: str, cual: str) -> Path:
        return self.fotos / f"{id}-{cual}.jpg"

    # --- prendas ----------------------------------------------------------------
    @staticmethod
    def _prenda(f: sqlite3.Row) -> dict:
        p = dict(f)
        p["ficha"] = json.loads(p["ficha"])
        return p

    def crear(self, original: bytes, origen: str = "web", nota: str = "", coleccion: str = "") -> str:
        """`coleccion`: «futbol» si es una camiseta de la colección (ver COLECCIONES)."""
        id = secrets.token_hex(16)
        self.ruta(id, "original").write_bytes(original)
        t = ahora()
        ficha = {"coleccion": coleccion, "ponible": False} if coleccion in COLECCIONES else {}
        with closing(self._bd()) as c:
            c.execute("INSERT INTO prendas (id, estado, ficha, nota, origen, creada, actualizada) "
                      "VALUES (?, 'en_cola', ?, ?, ?, ?, ?)",
                      (id, json.dumps(ficha), nota.strip()[:500], origen, t, t))
            c.commit()
        return id

    def obtener(self, id: str) -> dict | None:
        with closing(self._bd()) as c:
            f = c.execute("SELECT * FROM prendas WHERE id = ?", (id,)).fetchone()
        return self._prenda(f) if f else None

    def listar(self, estados: tuple[str, ...] | None = None) -> list[dict]:
        sql, args = "SELECT * FROM prendas", ()
        if estados:
            sql += f" WHERE estado IN ({','.join('?' * len(estados))})"
            args = estados
        with closing(self._bd()) as c:
            filas = c.execute(sql + " ORDER BY creada, rowid", args).fetchall()
        return [self._prenda(f) for f in filas]

    def vestibles(self) -> list[dict]:
        """Las aprobadas que se pone: las de una colección (camisetas de fútbol) solo si están marcadas como ponibles.
        Es lo que ven los looks, las compras y el armario."""
        return [p for p in self.listar(("aprobada",)) if not p["ficha"].get("coleccion") or p["ficha"].get("ponible") is True]

    def cambiar(self, id: str, **campos) -> None:
        if "ficha" in campos:
            campos["ficha"] = json.dumps(campos["ficha"], ensure_ascii=False)
        campos["actualizada"] = ahora()
        with closing(self._bd()) as c:
            c.execute(f"UPDATE prendas SET {', '.join(f'{k} = ?' for k in campos)} WHERE id = ?",
                      (*campos.values(), id))
            c.commit()

    def sumar_intento(self, id: str, tokens: int) -> None:
        with closing(self._bd()) as c:
            c.execute("UPDATE prendas SET intentos = intentos + 1, tokens_imagen = tokens_imagen + ? WHERE id = ?",
                      (tokens, id))
            c.commit()

    def siguiente(self) -> dict | None:
        """La prenda más antigua en cola, ya marcada como «procesando»."""
        with closing(self._bd()) as c:
            f = c.execute("SELECT * FROM prendas WHERE estado = 'en_cola' ORDER BY actualizada, id LIMIT 1").fetchone()
            if not f:
                return None
            c.execute("UPDATE prendas SET estado = 'procesando', error = '', actualizada = ? WHERE id = ?",
                      (ahora(), f["id"]))
            c.commit()
        return {**self._prenda(f), "estado": "procesando"}

    def siguiente_espalda(self) -> dict | None:
        """La prenda más antigua con la espalda en cola, ya marcada como «procesando»."""
        with closing(self._bd()) as c:
            f = c.execute("SELECT * FROM prendas WHERE espalda = 'en_cola' ORDER BY actualizada, id LIMIT 1").fetchone()
            if not f:
                return None
            c.execute("UPDATE prendas SET espalda = 'procesando', espalda_error = '', actualizada = ? WHERE id = ?",
                      (ahora(), f["id"]))
            c.commit()
        return {**self._prenda(f), "espalda": "procesando"}

    def borrar(self, id: str) -> bool:
        with closing(self._bd()) as c:
            n = c.execute("DELETE FROM prendas WHERE id = ?", (id,)).rowcount
            c.commit()
        for cual in FOTOS:
            self.ruta(id, cual).unlink(missing_ok=True)
        return bool(n)

    def recuento(self) -> dict:
        with closing(self._bd()) as c:
            filas = c.execute("SELECT estado, COUNT(*), SUM(intentos), SUM(tokens_imagen) FROM prendas GROUP BY estado").fetchall()
        r = {e: 0 for e in ESTADOS}
        r.update({f[0]: f[1] for f in filas})
        r["imagenes_generadas"] = sum(f[2] or 0 for f in filas)
        r["tokens_imagen"] = sum(f[3] or 0 for f in filas)
        with closing(self._bd()) as c:
            r["espaldas_en_proceso"] = c.execute(
                "SELECT COUNT(*) FROM prendas WHERE espalda IN ('en_cola', 'procesando')").fetchone()[0]
        relojes = self.relojes()
        r["relojes_pendientes"] = sum(x.get("alta") == "pendiente" for x in relojes)
        r["relojes_en_proceso"] = sum(x.get("alta") in ("en_cola", "procesando") or x.get("foto") in ("en_cola", "procesando")
                                      or (x.get("correas") or {}).get("estado") == "procesando" for x in relojes)
        return r

    # --- looks ------------------------------------------------------------------
    def guardar_look(self, peticion: str, prenda: str, resultado: dict) -> dict:
        look = {"id": secrets.token_hex(16), "peticion": peticion, "prenda": prenda, "resultado": resultado,
                "creado": ahora()}
        with closing(self._bd()) as c:
            c.execute("INSERT INTO looks (id, peticion, prenda, resultado, creado) VALUES (?, ?, ?, ?, ?)",
                      (look["id"], peticion, prenda, json.dumps(resultado, ensure_ascii=False), look["creado"]))
            c.commit()
        return look

    def listar_looks(self, limite: int = 30) -> list[dict]:
        with closing(self._bd()) as c:
            filas = c.execute("SELECT * FROM looks ORDER BY creado DESC, rowid DESC LIMIT ?", (limite,)).fetchall()
        return [{**dict(f), "resultado": json.loads(f["resultado"])} for f in filas]

    def look(self, id: str) -> dict | None:
        with closing(self._bd()) as c:
            f = c.execute("SELECT * FROM looks WHERE id = ?", (id,)).fetchone()
        return {**dict(f), "resultado": json.loads(f["resultado"])} if f else None

    def cambiar_look(self, id: str, resultado: dict) -> None:
        with closing(self._bd()) as c:
            c.execute("UPDATE looks SET resultado = ? WHERE id = ?", (json.dumps(resultado, ensure_ascii=False), id))
            c.commit()

    def borrar_look(self, id: str) -> bool:
        with closing(self._bd()) as c:
            n = c.execute("DELETE FROM looks WHERE id = ?", (id,)).rowcount
            c.commit()
        return bool(n)

    # --- ajustes (p. ej. la cola en pausa por falta de saldo) ---------------------
    def ajuste(self, clave: str, defecto: str = "") -> str:
        with closing(self._bd()) as c:
            f = c.execute("SELECT valor FROM ajustes WHERE clave = ?", (clave,)).fetchone()
        return f[0] if f else defecto

    def poner_ajuste(self, clave: str, valor: str) -> None:
        with closing(self._bd()) as c:
            c.execute("INSERT INTO ajustes (clave, valor) VALUES (?, ?) ON CONFLICT(clave) DO UPDATE SET valor = excluded.valor",
                      (clave, valor))
            c.commit()


    # --- relojes ----------------------------------------------------------------
    def relojes(self) -> list[dict]:
        with closing(self._bd()) as c:
            filas = c.execute("SELECT id, datos FROM relojes").fetchall()
        return [{**json.loads(f["datos"]), "id": f["id"]} for f in filas]

    def reloj(self, id: str) -> dict | None:
        with closing(self._bd()) as c:
            f = c.execute("SELECT datos FROM relojes WHERE id = ?", (id,)).fetchone()
        return {**json.loads(f["datos"]), "id": id} if f else None

    def poner_reloj(self, id: str, datos: dict) -> None:
        datos = {k: v for k, v in datos.items() if k != "id"}
        with closing(self._bd()) as c:
            c.execute("INSERT INTO relojes (id, datos, actualizado) VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                      "datos = excluded.datos, actualizado = excluded.actualizado",
                      (id, json.dumps(datos, ensure_ascii=False), ahora()))
            c.commit()

    def cambiar_reloj(self, id: str, **campos) -> None:
        r = self.reloj(id)
        if r is not None:
            self.poner_reloj(id, {**r, **campos})

    def foto_reloj(self, datos: bytes) -> str:
        """Guarda una foto de reloj y devuelve su id."""
        id = secrets.token_hex(16)
        (self.fotos_relojes / id).write_bytes(datos)
        return id

    def crear_reloj(self, fotos: list[bytes], origen: str = "web", nota: str = "") -> str:
        """Un reloj nuevo, en cola para identificarlo y sacar su foto de catálogo. `fotos`: la principal primero."""
        ids = [self.foto_reloj(f) for f in fotos]
        id = f"reloj-{secrets.token_hex(4)}"
        self.poner_reloj(id, {"alta": "en_cola", "fotos": ids, "original": ids[0], "notas": nota.strip()[:500],
                              "origen": origen, "ponible": False, "creado": ahora()})
        return id

    def siguiente_reloj(self) -> tuple[dict, str] | None:
        """El siguiente reloj en cola, ya marcado como «procesando»: antes las altas, después las fotos.
        Devuelve (reloj, «alta» o «foto»)."""
        relojes = sorted(self.relojes(), key=lambda r: str(r.get("actualizado") or r.get("creado") or ""))
        for campo in ("alta", "foto"):
            r = next((x for x in relojes if x.get(campo) == "en_cola"), None)
            if r:
                self.cambiar_reloj(r["id"], **{campo: "procesando", "error": ""})
                return {**r, campo: "procesando"}, campo
        return None

    def borrar_reloj(self, id: str) -> bool:
        r = self.reloj(id)
        if r is None:
            return False
        with closing(self._bd()) as c:
            c.execute("DELETE FROM relojes WHERE id = ?", (id,))
            c.commit()
        ref = (r.get("referenciaFoto") or {}).get("id")
        correas = [c.get("foto") for c in (r.get("correas") or {}).get("propuestas") or []]
        for f in {*(r.get("fotos") or []), r.get("original"), r.get("catalogo"), ref, *correas}:
            if isinstance(f, str) and len(f) == 32 and f.isalnum():
                (self.fotos_relojes / f).unlink(missing_ok=True)
        return True
