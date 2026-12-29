# Armario

Catálogo de la ropa de Eloy con fotos de catálogo: cada prenda planchada, de frente y sobre fondo blanco, generada
por IA a partir de una foto hecha con el móvil, con su ficha (tipo, colores, corte, formalidad, abrigo, temporada).
Es la base de lo que viene después: looks a partir de lo que se pida («cena un poco formal»), consejos de compra y
qué reloj ponerse con cada look. También guarda la colección de relojes (antes la web aparte «pelucos»).

Corre en el servidor (eloydev) y solo se ve desde la tailnet: **https://eloydev.taildf0e61.ts.net:10005**.
Este repo solo tiene el código. Las fichas y las fotos están únicamente en el servidor (`~/armario/datos`) y entran en
la copia diaria del servidor (`copia-servidor`).

## Cómo entra una prenda

1. **La foto llega** por una de tres vías:
   - la pestaña «Añadir» de la web (una o varias);
   - la carpeta `~/armario/datos/entrada` (`/home/eloy/armario/datos/entrada` en FileBrowser): para subir el armario
     entero de una vez; la app la mira cada 15 s y se lleva lo que encuentra (lo que no es una foto, a `no-validas`);
   - Jarvis, cuando Eloy le manda la foto de una prenda (`POST /api/prendas` con `origen=jarvis`).
2. **Claude** (Sonnet 5.5, con la suscripción del servidor, como el chat de finanzas) la mira y rellena la ficha: cuánto hay que girarla
   para que quede derecha, nombre, tipo, categoría, colores, corte, textos copiados literalmente y una descripción en
   inglés de dónde está cada elemento (franjas, logos, botones…).
3. **OpenAI** (`gpt-image-2`, de pago, unos céntimos por foto) redibuja la foto ya derecha como foto de catálogo,
   siguiendo esa descripción. Sin ella, en la primera prueba dibujó una franja al revés (la foto venía de lado) e
   inventó el texto de un escudo.
4. Queda **por revisar**: Eloy la aprueba (y pasa al armario), corrige la ficha, pide otra foto diciendo qué
   corregir («la franja va al revés») o la descarta.

**Espalda (opcional)**: desde la ficha de una prenda, «Añadir espalda» sube la foto de atrás. Solo merece la pena si
la espalda tiene algo (estampado, número, logo); por defecto basta con la parte de delante. Claude describe la propia
foto de atrás (sus textos, no los del delantero) y OpenAI la redibuja en vista trasera. No pasa por revisión: aparece
en la ficha («Delante | Espalda») y se puede repetir, cambiar o quitar. En la cola van antes las prendas nuevas.

Claude va con el Agent SDK (`app/claude.py`, `claude-agent-sdk`): sin API key ni coste aparte, con el token de la
suscripción (`CLAUDE_CODE_OAUTH_TOKEN`). Cada pregunta es un turno sin herramientas (ni ficheros, ni web, ni MCP) que
devuelve JSON. El proceso de Claude ocupa ~150 MB mientras contesta: va de una pregunta en una (la cola y los looks
esperan su turno) y no arranca con menos de 350 MB libres. El modelo se cambia con `ARMARIO_CLAUDE_MODELO`.

Una prenda tarda ~30 s; la cola va de una en una. Si OpenAI se queda sin saldo, la cola se pausa 30 min (o hasta
pulsar «Reanudar la cola») en lugar de fallar prenda a prenda; si Claude u OpenAI no están disponibles, se reintenta.

## Looks

En la pestaña «Looks» se escribe para qué es («cena un poco formal», «oficina con frío») y Claude monta hasta tres
looks con las prendas aprobadas, cada uno con un reloj de la colección y una o dos
frases de por qué; si al armario le falta algo para esa ocasión, lo avisa. Desde la ficha de una prenda, «Montar un
look con esta prenda» hace que vaya en todos. Es una sola pregunta de texto a Claude (sin coste aparte): no se genera ninguna
imagen, se enseñan las fotos de catálogo. Lo que devuelve se comprueba (solo prendas y relojes que existen) y se
guarda para volver a verlo. A veces Claude tarda más de un minuto, así que se monta en segundo plano (el móvil corta
las peticiones largas) y la web vuelve a pedir `GET /api/looks` hasta que acaba; de uno en uno. Para que varíe, Claude ve en cuántos de los looks de las 10 últimas tandas ha salido cada prenda
y, entre dos que encajan parecido, elige la que menos ha salido. En el historial cada look sale plegado: el título y sus prendas en miniatura de fuera adentro y de arriba abajo, con el reloj a la derecha (y tu foto de «Cómo me queda» delante, si la tiene); al tocarlo se despliega entero. Los de la tanda recién montada salen ya desplegados. Cada look tiene «Ver en vertical»: las prendas montadas como extendidas en la cama
(capa y parte de arriba, debajo la de abajo y el calzado; el reloj y los accesorios al lado), a escala aproximada,
con las fotos de catálogo recortadas (`/fotos/<id>/recorte`: sin el blanco de alrededor y con el fondo en blanco puro).

**Un paso más**: cada tanda trae, detrás de los demás, un look con una prenda que no tienes, para que veas cómo te
quedaría antes de comprarla. Si hay plan de renovación, Claude elige en la misma pregunta una de sus «Qué comprar» que
tenga producto (`compras.para_looks`) y va con el primero que eligió el plan; si no hay plan, Claude describe la pieza
que más te acerca al estilo hacia el que quieres ir con una búsqueda corta, y se busca y elige en las cuatro tiendas como
en el plan (`compras.poner_productos`: una pregunta más). La prenda nueva tiene que encajar con las mismas reglas (si es
de abajo o calzado, sustituye a la tuya de esa categoría); si no vale o no hay producto, la tanda sale sin él. Se guarda
en el look (`paso`: qué es, su categoría y el producto: tienda, nombre, precio, foto y enlace) y sale con la etiqueta
«Un paso más» y la prenda marcada como «No la tienes», con su foto, precio y enlace a la tienda. No tiene vista en
vertical (la foto de la tienda no es un recorte) ni «Retocar» (perdería la prenda nueva). «Cómo me queda» sí: descarga la
foto del producto y la manda como una prenda más, diciendo que coja solo esa prenda y no al modelo que la lleva.

**Crear el tuyo**: «+ Crear el mío con tus prendas» abre el armario por categorías para elegir prendas (y un reloj).
Se guarda en el mismo historial («Creado por ti») con su vista en vertical. «Guardar y que opine Claude» le pide una
opinión sincera (con las mismas reglas de siluetas y el perfil) y, si no has elegido reloj, que proponga uno. Cada look
tiene «Retocar este look» (o «Editar» en los tuyos), que abre el editor con esas prendas para cambiar alguna.

En los looks solo entran los relojes de pulsera marcados como disponibles para ponérselos (ver «Relojes»). Claude no ve
sus fotos: de cada reloj le llega su línea de `aspecto` (tamaño, colores, si es discreto o llamativo), que se saca de
la foto al darlo de alta o al hacer su foto de catálogo.

**Cómo me queda** (`app/probador.py`): en cada look, un botón pide a OpenAI (gpt-image-2, calidad media, unos 10
céntimos) una foto de Eloy con ese look puesto, a partir de sus fotos de referencia (una de cuerpo entero y hasta tres de
la cara, que se suben en el perfil y se guardan reducidas en `datos/probador/`), las fotos de catálogo de las prendas y
la del reloj. En la instrucción van su altura y complexión del perfil y unas proporciones de unas 7 cabezas (sin eso
salía con piernas de modelo), el tono de piel de sus fotos (lo blanqueaba), una expresión tranquila (copiaba la sonrisa de las referencias) y una pose de seis, fija para cada look. Se hace en segundo plano (~1 min, la web lo vuelve a pedir) y se guarda con el look
(`probador`: estado, foto, error), así se paga una vez; «Repetir la foto» la sustituye. Al borrar el look se borra la
foto, y si el look cambia de reloj (ver arriba) se quita, porque llevaba el de antes.

**Quiero este look** (`app/objetivos.py`): «+ Quiero este look» sube hasta 4 fotos de un look que le gusta (o capturas
de un reel) y, si quiere, lo que le gusta de él. Si es un reel, basta con mandarle el enlace a Jarvis: lo ve con Gemini y,
si es de ropa, manda al armario cada look descrito (prendas, colores, cortes) y el enlace, sin foto (la portada del
post no suele ser el look; `POST /api/objetivos`, `origen=jarvis`). Claude descompone el look en sus piezas y, de cada una, dice qué prenda suya
hace ese papel (igual o parecida, y qué cambia) o, si no tiene ninguna, cómo buscarla; lo que falta se busca en las tres
tiendas y Claude elige, igual que en el plan de renovación (`compras.poner_productos`). Tarda un par de minutos y va en
segundo plano. Se guarda en «Looks que quieres» (ajuste `objetivos`, los 30 últimos; las fotos en `datos/objetivos/`)
con cuántas piezas tiene iguales, parecidas o le faltan; lo parecido también se busca («Para que quede igual»); «Volver a mirarlo con mi armario» lo repite cuando ha comprado algo, y sale completo.

## Relojes

La colección de relojes de la familia, que antes era la app pelucos (repo eloyjm/pelucos, ya retirado): en la pestaña
«Colección», con el selector en «Relojes» (un estuche de tres por fila; el resumen con el valor y el relojero va plegado). Cada reloj tiene su ficha (qué es, estado, puesta a punto, tareas para el relojero, notas y
el análisis de Claude con el valor, oculto hasta pulsar «Mostrar valores») y el check **«Disponible para ponérmelo»**
(campo `ponible`): los que esperan al relojero se desmarcan y no entran en los looks. Arriba, cuántos están
disponibles, el valor de la colección y por dónde empezar con el relojero.

Fichas en la tabla `relojes` (un JSON por reloj, `app/relojes.py`) y fotos en `datos/relojes/<id de 32 hex>`.

**Relojes nuevos**: en «Añadir», con el selector en «Reloj», todas las fotos que se suban son de un mismo reloj (la
esfera de frente primero; la trasera o el movimiento ayudan). También desde Jarvis (`anadir_reloj`). Pasan por la cola
como una prenda (campo `alta`: `en_cola` → `procesando` → `pendiente` → `aprobado`, o `error`): Claude pone derecha cada
foto, lo identifica y lo valora con todas (`ia.identificar_reloj`: marca, modelo, época, tareas, valor… y la
descripción para la imagen) y OpenAI saca la foto de catálogo (de frente, fondo blanco, limpia pero fiel). Eloy lo
revisa en «Por revisar» (nombre, marca, modelo y si está disponible) y lo aprueba, repite la foto o lo descarta.

**Foto de catálogo de los de la colección** (campo `foto`: `en_cola` → `procesando` → vacío, o `error`): botón en cada
ficha (o repetirla, con lo que haya que corregir) y «Hacer las fotos de catálogo que faltan» arriba de la colección. Se
saca de la foto original a resolución completa; si el reloj no tenía descripción para la imagen (los de pelucos),
Claude la saca de la foto sin tocar el resto de la ficha. La original se sigue viendo en la ficha.

**Otras correas** (`app/correas.py`, campo `correas` de la ficha): en los de pulsera con foto de catálogo, «Proponer
correas» pide a Claude 4 correas que le irían bien (según el reloj y el perfil, con sus reglas de estilo: material, por
qué, ancho entre asas si se sabe y precio orientativo) y OpenAI redibuja la foto de catálogo con cada una sin tocar la
caja ni la esfera (unos céntimos por imagen). Va en segundo plano (`estado`: `procesando` → `lista`, o `error`) y cada
imagen se guarda en cuanto está (en `datos/relojes/`), así la web las va enseñando. En la ficha salen en un carrusel
(la de ahora primero; se desliza) y cada una se puede apuntar en la lista de deseos con su imagen. Repetir las
propuestas borra las imágenes anteriores; borrar el reloj, también.

## Camisetas de fútbol

La colección de camisetas de Eloy (todas originales), en «Colección» con el selector en «Camisetas»: un resumen plegado
(cuántas, de cuántos equipos, una barra por cada cinco años y el valor, oculto como el de los relojes), filtros
(clubes, selecciones, las que se pone, firmadas, las que faltan) y una vitrina de dos por fila agrupada por equipo y
ordenada por temporada. Al final, **«Me faltan»**: las que busca, de la lista de deseos (ver abajo).

Cada camiseta es **una prenda** con `ficha.coleccion = "futbol"`: usa la misma cola, foto de catálogo, espalda y
revisión. Sus datos van en `ficha.futbol`: los que saca Claude (`ia.identificar_camiseta` con el delantero y, si se
subió con ella, la espalda: equipo, temporada, equipación, versión, marca, patrocinador, dorsal, jugador, competición,
resumen y valor) y los que pone Eloy (talla, estado, firmada, cómo llegó, lo que pagó y notas). El nombre de la prenda
sale de ahí («Sevilla FC 2005/06 · local»). **«Me la pongo»** (`ficha.ponible`): solo las marcadas entran en el
armario, los looks y el plan de renovación (`Armario.vestibles`); el resto son solo de la colección.

Se añaden en «Añadir» con el selector en «Camiseta» (el delantero y, si se quiere, la espalda) o desde la ficha la
espalda después. En «Por revisar» y en «Editar ficha» se cambian sus datos de colección (`PATCH /api/prendas/{id}` con
`ficha.futbol` y `ficha.ponible`).

## Lista de deseos de la colección

Relojes y camisetas que Eloy quiere tener, cada uno con su foto si la hay (`app/deseos.py`): en «Colección», debajo de
los relojes («Lista de deseos») y al final de las camisetas («Me faltan»). Se guarda en `ajustes` (clave `deseos`) y
las fotos en `datos/deseos/<id>.jpg`. Cada deseo: tipo (`reloj` o `camiseta`), título, detalle, precio, enlace, nota y
foto; en las camisetas el título es «Equipo · temporada» y el detalle la equipación. `GET /api/deseos`, `POST
/api/deseos` (formulario con foto opcional), `DELETE /api/deseos/{id}` y la foto en `/deseos/{id}`. Claude Code apunta
aquí lo que Eloy le pasa (p. ej. relojes de un vídeo, con un fotograma como foto).

**Ropa de las tiendas**: cada producto de tienda (plan de renovación, «Quiero este look», «un paso más») lleva un
corazón que lo apunta como tipo `ropa` (`POST /api/deseos/ropa` con el producto; si ya estaba, devuelve el mismo; se
quita con `DELETE /api/deseos/{id}`), con su tienda, color, precio de ese momento e `imagen` (la URL de la tienda, no
se descarga). Todo lo guardado sale seguido arriba de «Compras» («Tu lista de deseos», con cuántas y lo que suman).
Las fotos de H&M y sus marcas van por `/tienda/foto?url=…` (solo de `tiendas.FOTOS_POR_EL_ARMARIO`): sus servidores
de imágenes rechazan algunos navegadores.

## Plan de renovación

En la pestaña «Compras», «Tu plan de renovación»: Claude compara las prendas aprobadas con el estilo al que Eloy quiere
llegar («Hacia dónde quieres ir» del perfil; si no lo hay, su estilo de ahora) y devuelve:
- de cada prenda, si **va** con ese estilo, es **neutra** (un básico que vale para todo) o le **aleja**, con el
  porqué; arriba sale el % que va (y el del plan anterior) con una barra de las tres, y cada ficha de prenda lo dice;
- las **piezas clave** del estilo (5 a 8) y cuáles ya tiene, con sus fotos;
- **qué comprar, por orden** (hasta 5, de más a menos impacto, con los looks nuevos que abre y las prendas suyas con
  las que combina); cada una se busca en Zara, Pull&Bear, Bershka y H&M (`app/tiendas.py`, ropa de hombre de la tienda de
  España) y Claude elige hasta 3 productos que combinen con lo que ya tiene, con precio, foto y enlace;
- **qué retirar** (hasta 6 prendas concretas que le alejan o repiten otra mejor): vender, donar o guardar.

Tarda unos minutos, así que va en segundo plano (el móvil corta las peticiones largas) y la web pregunta cada 5 s. El
último plan se guarda (`ajustes`, clave `compras`) con el recuento de cada análisis (`historial`, los 24 últimos),
para ver cómo avanza el armario.

Las tiendas no tienen API pública: se usa la misma búsqueda que sus webs (Inditex, `itxrest`). Si una tienda cambia
su web o la bloquea, sale vacía y las otras siguen. En Pull&Bear, Bershka y H&M la foto es la del color que propone Claude; en Zara, la que da la búsqueda. H&M se busca con su buscador (`api.hm.com`, su web rechaza lo que no es un navegador) y se quedan los de hombre.

## Perfil

El botón de la cabecera abre «Tu perfil»: lo que Eloy cuenta de sí mismo (altura, complexión, tallas, estilo, colores
que le gustan o no, lo que nunca se pondría, para qué se viste) y lo que Claude saca de dos fotos: la de la cara
(tono y subtono de piel, contraste, colores que le favorecen y los que menos) y la de cuerpo entero (proporciones y
cortes que le sientan bien). Las fotos no se guardan: Claude las mira una vez y queda la descripción, que se puede
corregir. El perfil se guarda en `ajustes` (clave `perfil`) y va en cada petición de looks.

**Reglas de estilo** (campo `reglas`, hasta 2000 caracteres, una por línea): reglas de color y proporción sacadas de
vídeos de moda que Eloy guarda (p. ej. «con vaquero claro y camiseta crema, chaqueta marrón»). Las añade Claude Code
por la API al analizar cada vídeo (leer el perfil, sumar las reglas y guardarlo entero) y se corrigen desde el perfil.
Van en los looks y en el plan de renovación como reglas a seguir al combinar colores y volúmenes, no como una dirección.

**Encuentra tu estilo** (`app/estilo.py`, desde el perfil o el plan de renovación): un cuestionario para saber hacia dónde
quiere ir. La primera ronda son doce conjuntos de estilos muy distintos; Eloy vota cada foto (sí, regular, no) y, si
quiere, qué le pesa (colores, corte, una prenda…) y una nota. Con los votos, Claude prepara otra ronda de ocho más
afinada, y así las que quiera; con «Ya lo tengo» escribe «Hacia dónde quieres ir» en el perfil (campo `rumbo`, hasta 800
caracteres), que los looks y el plan de renovación usan para acercarle a ese estilo. Las fotos las crea OpenAI de cero
(images/generations, calidad baja, menos de 1 céntimo) con un modelo de su complexión, en segundo plano; van en
`datos/estilo/` y el estado en `ajustes` (clave `estilo`).

## Cómo está hecho

| Fichero | Qué hace |
|---|---|
| `app/main.py` | FastAPI: la página y la API; arranca la cola |
| `app/proceso.py` | La cola: recoge la carpeta de entrada y procesa la siguiente prenda |
| `app/ia.py` | Ficha (con Claude) y foto de catálogo (OpenAI), con sus instrucciones |
| `app/claude.py` | Claude con la suscripción (Agent SDK): una pregunta con foto o sin ella, sin herramientas |
| `app/fotos.py` | Pillow: abrir (también HEIC), girar, reducir y guardar en JPEG |
| `app/datos.py` | SQLite (`datos/armario.db`) y las fotos (`datos/fotos/<id>-original.jpg`, `<id>-catalogo.jpg` y, si hay espalda, `<id>-espalda-original.jpg` y `<id>-espalda.jpg`) |
| `app/looks.py` | Looks a partir de una petición, con los relojes disponibles y el perfil |
| `app/relojes.py` | La colección de relojes: cambios en las fichas y los que entran en los looks |
| `app/correas.py` | Otras correas para un reloj: propuestas de Claude y la foto redibujada con cada una (OpenAI) |
| `app/deseos.py` | La lista de deseos: relojes y camisetas de la colección (fotos en `datos/deseos/`) y ropa de las tiendas |
| `app/compras.py`, `app/tiendas.py` | Plan de renovación: el análisis con Claude (encaje, piezas clave, qué comprar y qué retirar) y la búsqueda en Zara, Pull&Bear, Bershka y H&M |
| `app/objetivos.py` | Quiero este look: un look de fotos o de un reel (vía Jarvis), comparado con su ropa, con lo que falta en las tiendas |
| `app/perfil.py` | El perfil: campos, análisis de las fotos de cara y cuerpo con Claude y el texto para los looks |
| `static/index.html` | La web: Armario, Looks, Compras y Añadir (con lo que queda por revisar) |
| `static/logo.svg`, `icono-*.png`, `manifest.webmanifest` | Logo (percha con el punto ocre), iconos para el móvil; servidos en `/estaticos/` |
| `scripts/instalar.sh` | Instala o actualiza todo como eloy: clon en `~/armario`, claves, servicio, despliegue y `tailscale serve` |
| `scripts/desplegar.sh` | Lo lanza `armario-github.timer` cada 5 min: tests → copia de la BD → avance → reinicio → `/salud` → vuelta atrás |

Claves en `~/.config/armario/armario.env`: `ARMARIO_OPENAI_CLAVE` y `CLAUDE_CODE_OAUTH_TOKEN` (el instalador copia el
del chat de finanzas si falta; si no, `claude setup-token`).

API: `GET /api/prendas[?estado=pendiente,aprobada]`, `GET|PATCH|DELETE /api/prendas/<id>`, `POST /api/prendas`
(multipart: `foto`, `nota`, `origen`), `POST /api/prendas/<id>/aprobar`, `POST /api/prendas/<id>/repetir`
(`{"indicacion": …}`), `POST|DELETE /api/prendas/<id>/espalda` (multipart: `foto`), `POST /api/prendas/<id>/espalda/repetir`,
`POST /api/looks` (`{"peticion": …, "prenda": <id opcional>}`), `POST /api/looks/propio` (`{"titulo", "prendas": [ids], "reloj", "opinar"}`), `GET /api/relojes` (la colección), `GET /api/relojes/ponibles`,
`PATCH|DELETE /api/relojes/<id>` (p. ej. `{"ponible": false}`), `POST /api/relojes` (multipart: `fotos` varias, `nota`,
`origen`), `POST /api/relojes/<id>/aprobar|reintentar`, `POST /api/relojes/<id>/foto` (`{"indicacion"}` opcional),
`POST /api/relojes/fotos-catalogo`, `GET|POST /api/compras`, `GET|PUT /api/perfil`, `POST /api/perfil/foto`
(multipart: `foto`, `tipo` = cara | cuerpo), `GET /api/looks`, `DELETE /api/looks/<id>`,
`GET /relojes/foto/<id>`, `GET /api/estado`, `GET /api/opciones`, `POST /api/reanudar`,
`GET /fotos/<id>/original|catalogo|espalda-original|espalda|recorte`, `GET /salud`. Estados: `en_cola` → `procesando` →
`pendiente` → `aprobada`; `error`. Espalda (campo `espalda`): vacío → `en_cola` → `procesando` → `lista`; `error`.

## Desplegar

Llegar a `main` de GitHub es desplegar (como finanzas y jarvis). Logs:
`sudo -u eloy XDG_RUNTIME_DIR=/run/user/$(id -u eloy) journalctl --user -u armario -u armario-github`.

## Desarrollo

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q
ARMARIO_DATOS=/tmp/armario ARMARIO_COLA=0 .venv/bin/uvicorn app.main:app --port 8600
```
