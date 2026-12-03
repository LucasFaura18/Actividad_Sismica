# Guía de Defensa Oral — Observatorio de Actividad Sísmica

> Lee esto antes de la defensa. Te explica el proyecto en lenguaje normal, sin jerga innecesaria, y al final encontrarás las preguntas trampa más probables con sus respuestas.

---

## 1. ¿Qué hace este proyecto en una frase?

Descarga terremotos reales de internet cada 60 segundos, los guarda en una base de datos, y los muestra en un mapa web en tiempo real que cualquiera puede abrir desde el navegador.

---

## 2. Mapa de archivos — dónde está cada cosa

```
Actividad_Sismica/
│
├── compose.yaml              ← Arranca los 5 servicios con un solo comando
│
├── backend/src/
│   ├── productor.py          ← Descarga terremotos de USGS y los manda a Kafka
│   ├── consumidor.py         ← Lee Kafka, valida, enriquece con país y guarda en BD
│   ├── api.py                ← API web que consulta la BD y responde al frontend
│   ├── geografia.py          ← Detecta en qué país está cada terremoto
│   └── config.py             ← Variables de configuración (Kafka, Postgres, etc.)
│
├── sql/
│   ├── 001_init.sql          ← Tabla auxiliar de estado inicial
│   ├── 002_extraccion.sql    ← Tablas donde se guarda el dato crudo
│   ├── 003_modelo.sql        ← Tablas principales de terremotos y versiones
│   ├── 004_dimensiones.sql   ← Tabla de países (dim_pais)
│   └── consultas_calidad.sql ← Consultas SQL para comprobar la calidad de los datos
│
├── scripts/
│   ├── productor_replay.py   ← Simula terremotos para las pruebas de demostración
│   └── descargar_historico.py← Descarga el catálogo histórico de 2025 de USGS
│
├── recursos/.../frontend/src/app/
│   └── app.component.ts      ← Todo el código del mapa web (Angular + Leaflet)
│
└── docs/                     ← Documentación, diagramas y análisis
```

---

## 3. Los 5 servicios de Docker — cómo están conectados

Cuando ejecutas `docker compose up`, se arrancan 5 contenedores. Piénsalo como 5 "miniordenadores" dentro de tu ordenador que se hablan entre sí:

```
[USGS - Internet]
      │  (HTTP cada 60s)
      ▼
[1. PRODUCTOR]  ──────────────────────► [2. KAFKA]  ──────────────────► [3. CONSUMIDOR]
(productor.py)       publica mensaje          (cola de mensajes)              (consumidor.py)
      │                                                                           │
      │ guarda raw                                                     valida + enriquece con país
      ▼                                                                           │
[4. POSTGRES]  ◄─────────────────────────────────────────────────────────────────┘
  (base de datos)                                                       guarda en BD
      ▲
      │ consulta SQL
[5. API]  ◄──────── el frontend llama a la API por HTTPS (ngrok)
(api.py / FastAPI)
      │
      ▼
[Netlify - Web pública]  ← el usuario abre el mapa en el navegador
```

### ¿Qué es cada servicio?

| Servicio | Qué hace | Tecnología |
|---|---|---|
| **Productor** | Descarga terremotos de USGS y los publica como mensajes en Kafka | Python + httpx |
| **Kafka** | Cola de mensajes entre el productor y el consumidor | Apache Kafka 4.1 |
| **Consumidor** | Lee de Kafka, valida los datos y guarda en PostgreSQL | Python + asyncpg |
| **PostgreSQL** | Base de datos relacional donde viven los terremotos | PostgreSQL 16 |
| **API** | Endpoint web que el frontend llama para pedir datos | Python + FastAPI |

---

## 4. ¿Qué es Kafka y para qué sirve aquí?

Kafka es una **cola de mensajes**. Imagínatelo como una cinta transportadora: el productor pone mensajes en la cinta y el consumidor los recoge. ¿Por qué no conectar directamente productor con la base de datos? Porque así:

- Si la base de datos se cae un momento, los mensajes no se pierden — Kafka los guarda hasta 72 horas.
- Si el consumidor falla a mitad de procesar, puede volver a empezar desde donde lo dejó.
- Desacoplan los dos servicios: el productor no necesita saber que el consumidor existe.

### Conceptos clave de Kafka que debes saber:

- **Topic**: como una carpeta de mensajes con nombre. El nuestro se llama `terremotos.live` (y también `terremotos.replay` para simulaciones).
- **Productor**: quien escribe mensajes en el topic.
- **Consumidor**: quien lee mensajes del topic.
- **Offset**: el número de orden de cada mensaje. El consumidor guarda hasta qué offset ha leído.
- **Consumer Group**: si hubiera varios consumidores en el mismo grupo, Kafka reparte los mensajes entre ellos. Nosotros solo tenemos uno: `observatorio-consumidor`.
- **Commit manual**: el consumidor confirma en Kafka que procesó el mensaje **después** de guardarlo en PostgreSQL, no antes. Así, si se cae en medio, el mensaje no se da por procesado y se reintenta.

### ¿Por qué el commit es manual?

```
Consumidor lee mensaje de Kafka
        │
        ▼
Guarda el terremoto en PostgreSQL  ← si se cae AQUÍ...
        │
        ▼
Confirma en Kafka (commit)         ← ...esto no se ejecuta
                                   → Kafka no marca el mensaje como leído
                                   → Al reiniciar, lo vuelve a procesar
                                   → No se pierde ningún dato
```

Si el commit fuera automático, Kafka marcaría el mensaje como procesado aunque PostgreSQL fallara, y el dato se perdería para siempre.

---

## 5. El Productor — cómo descarga terremotos

**Archivo:** `backend/src/productor.py`

**Lo que hace, paso a paso:**

1. Cada 60 segundos llama a esta URL: `https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_day.geojson`
2. USGS responde con un JSON gigante con todos los terremotos de las últimas 24 horas.
3. Filtra solo los que son tipo `earthquake` (descarta explosiones u otros).
4. Para cada terremoto, comprueba si ya lo publicó antes mirando en la tabla `productor_estado`: si el `updated_ms` (fecha de última revisión) es el mismo o más antiguo, lo salta. Solo publica novedades o revisiones más recientes.
5. Guarda el JSON original sin modificar en `eventos_raw` (para tener trazabilidad).
6. Publica el mensaje en Kafka con el `id` del terremoto como clave.
7. Después de que Kafka confirma la recepción, actualiza `productor_estado`.

**¿Por qué guardar en `eventos_raw`?** Para no perder nunca el dato original. Aunque el consumidor lo transforme o rechace, siempre tenemos el dato crudo guardado.

**¿Qué pasa si USGS devuelve error 429?** Demasiadas peticiones — el productor espera el tiempo que USGS indique en la cabecera `Retry-After` antes de volver a intentarlo.

---

## 6. El Consumidor — cómo procesa y guarda

**Archivo:** `backend/src/consumidor.py`

**Lo que hace con cada mensaje:**

### Paso 1: Validación (¿es un dato válido?)
Comprueba que el mensaje tiene campos obligatorios y coordenadas en rango:
- `lon` debe estar entre -180 y 180
- `lat` debe estar entre -90 y 90
- Si falla: va a **cuarentena** (`eventos_cuarentena`) con el motivo anotado. No se borra, se guarda separado.

### Paso 2: Flags de calidad (¿qué anomalías tiene?)
En lugar de rechazar datos imperfectos, los guarda con flags booleanos para poder analizarlos:
- `mag_nula = TRUE` → la magnitud no llegó informada
- `depth_negativa = TRUE` → profundidad negativa (válida físicamente: hipocentro por encima del nivel del mar)
- `sin_pais = TRUE` → el terremoto está en el océano

### Paso 3: Enriquecimiento geográfico (¿en qué país está?)
Llama a `geografia.py` que hace una búsqueda espacial: dado el punto (lon, lat), encuentra en qué polígono de país cae.

### Paso 4: Idempotencia (¿es nuevo o ya lo tenemos?)
Mira en `eventos_actuales` si ya existe ese `id`:
- **No existe** → `INSERT` nuevo. También guarda en `eventos_versiones`.
- **Existe con updated más nuevo** → `UPDATE`. También guarda la nueva versión en `eventos_versiones`.
- **Existe con updated igual o más antiguo** → ignora (duplicado o regresión).

### Paso 5: Commit en Kafka
Solo después de que todo lo anterior se guarda correctamente en PostgreSQL, confirma el mensaje en Kafka.

---

## 7. El Enriquecimiento Geográfico — cómo se detecta el país

**Archivo:** `backend/src/geografia.py`

Tenemos un archivo `paises.geojson` con los polígonos de 177 países del mundo (de Natural Earth). Para cada terremoto, el programa hace una **búsqueda de punto dentro de polígono**: dado el punto (lon, lat), ¿en qué polígono de país cae?

**¿Por qué no es un simple `if`?** Porque revisar 177 polígonos uno por uno para cada terremoto sería muy lento. En cambio se usa un **STRtree** (árbol espacial): primero filtra por cajas delimitadoras (muy rápido), y solo comprueba el test exacto en los candidatos. Esto es 80 veces más rápido que la fuerza bruta.

**¿Qué pasa si el terremoto está en el océano?** No cae en ningún polígono → `country_id = NULL`, `sin_pais = TRUE`. No es un error, es un evento marítimo.

---

## 8. Las tablas de la base de datos

**Archivos:** `sql/003_modelo.sql` y `sql/004_dimensiones.sql`

| Tabla | Para qué sirve |
|---|---|
| `eventos_actuales` | Estado vigente de cada terremoto. 1 fila por sismo (siempre la versión más reciente). La API consulta esta tabla. |
| `eventos_versiones` | Historial de revisiones. Cada vez que USGS actualiza un terremoto, aquí se guarda la versión anterior. Clave: `(id, updated_ms)`. |
| `dim_pais` | Catálogo de 177 países con su código ADM0_A3, nombre, continente y subregión. Viene de Natural Earth. |
| `eventos_cuarentena` | Terremotos que fallaron validación (coordenadas imposibles, JSON corrupto). Se guardan íntegros con el motivo. |
| `eventos_raw` | GeoJSON original de USGS, sin procesar. Para trazabilidad. |
| `productor_estado` | Qué versión de cada terremoto ha publicado ya el productor en Kafka. Persiste entre reinicios. |
| `consultas_registro` | Log de cada petición HTTP al feed de USGS. |
| `transformaciones_log` | Resumen de cada lote procesado por el consumidor: cuántos se insertaron, actualizaron, rechazaron... |

### ¿Por qué tener dos tablas `eventos_actuales` y `eventos_versiones`?

`eventos_actuales` responde a la pregunta "¿cómo está este terremoto ahora mismo?". Solo tiene una fila por sismo.

`eventos_versiones` guarda cada vez que USGS revisó ese terremoto. Sirve para detectar si la magnitud cambió (ej: primero publicó 5.1, luego lo revisó a 5.4).

---

## 9. Los índices — por qué son importantes

En `003_modelo.sql` se crean cuatro índices en `eventos_actuales`:

```sql
CREATE INDEX ON eventos_actuales (time_ms DESC);   -- filtrar por fecha
CREATE INDEX ON eventos_actuales (country_id);      -- filtrar por país
CREATE INDEX ON eventos_actuales (mag);             -- filtrar por magnitud
CREATE INDEX ON eventos_actuales (mode);            -- separar live de replay
```

Sin índices, una consulta de "dame los terremotos de España de las últimas 24h" tiene que leer todas las filas de la tabla una por una. Con el índice, salta directamente a las filas relevantes. Con ~400 registros no se nota, pero con millones de filas la diferencia es enorme.

---

## 10. La API — qué endpoints tiene

**Archivo:** `backend/src/api.py`

| Endpoint | Qué devuelve |
|---|---|
| `GET /api/salud` | Si el servicio está en pie y cuándo fue la última ingesta |
| `GET /api/eventos` | Lista de terremotos en formato GeoJSON. Acepta filtros: `start`, `end`, `min_mag`, `country_id` |
| `GET /api/estadisticas` | Distribuciones, rankings por país, ventanas horarias y comparativa histórica |

La API está hecha con **FastAPI** (Python), que genera automáticamente documentación interactiva en `/docs`.

**¿Por qué devuelve GeoJSON y no JSON normal?** Porque el mapa Leaflet del frontend entiende GeoJSON de forma nativa. Cada terremoto es un punto con coordenadas y propiedades.

---

## 11. El Frontend — cómo funciona el mapa

**Archivo:** `recursos/.../frontend/src/app/app.component.ts`

El mapa está hecho con **Angular** (framework web de Google) y **Leaflet** (librería de mapas).

**Flujo al abrir la web:**
1. El navegador carga la web desde Netlify.
2. Lee `config.json` para saber si está en modo `demo` (datos de prueba) o `api` (backend real).
3. Descarga `paises.geojson` y dibuja las fronteras en el mapa.
4. Llama a `/api/eventos` y dibuja círculos en el mapa. El tamaño del círculo es proporcional a la magnitud.
5. Llama a `/api/estadisticas` y actualiza las tarjetas de KPIs.
6. Cada 60 segundos repite los pasos 4 y 5 para actualizarse.

**¿Cómo diferencia el color de los puntos?**
- Amarillo → profundidad < 70 km (superficial)
- Naranja → 70–300 km (intermedia)
- Morado → > 300 km (profunda)
- Gris → profundidad desconocida

**¿Por qué hay ngrok?** La API corre en tu ordenador local. El frontend está en internet (Netlify). Para que la web pueda llegar a tu API local, ngrok crea un "túnel" HTTPS que redirige las peticiones de internet a tu localhost. Sin ngrok, el frontend no podría hablar con la API porque tu ordenador no tiene IP pública.

---

## 12. Idempotencia — la decisión técnica más importante

Este concepto es probable que el profesor pregunte.

**El problema:** Kafka garantiza que cada mensaje se entrega *al menos una vez*, no exactamente una vez. Si el consumidor se cae justo después de guardar en PostgreSQL pero antes de hacer commit en Kafka, cuando se reinicie volverá a recibir ese mismo mensaje.

**¿Qué pasaría sin idempotencia?** El mismo terremoto aparecería duplicado en la base de datos.

**¿Cómo lo evitamos?** En el consumidor, antes de hacer un INSERT miramos si ya existe ese `id` con ese `updated_ms`:
- Si ya existe → `omitidos_duplicado += 1`, no tocamos nada.
- Si existe pero con una versión más antigua → `UPDATE` con la nueva versión.
- Si llega una versión más antigua que la que ya tenemos → la ignoramos (protección contra "regresión").

Esto significa que el consumidor es **idempotente**: procesar el mismo mensaje 1 vez o 100 veces da el mismo resultado en la base de datos.

---

## 13. El modo Replay — para qué sirve

**Archivo:** `scripts/productor_replay.py`

Cuando haces la demo, no puedes esperar a que ocurra un terremoto de verdad para demostrar que el sistema detecta duplicados o revisiones. Por eso existe el productor de replay:

Publica 8 mensajes controlados en el topic `terremotos.replay` que prueban exactamente los casos difíciles:
1. Evento nuevo normal
2. El mismo evento enviado dos veces (duplicado)
3. Un terremoto con magnitud 5.1
4. El mismo terremoto revisado a 5.4 (versión posterior)
5. Una versión más antigua de ese mismo terremoto que llega tarde (regresión — debe ignorarse)
6. Terremoto con magnitud nula
7. Terremoto con coordenadas imposibles (lon=250, lat=125) → debe ir a cuarentena
8. Terremoto en mitad del océano → sin país asignado

---

## 14. Análisis de datos — las 3 conclusiones

**Archivo:** `docs/analisis_conclusiones.md`

### Conclusión 1: Por qué el 84% de los terremotos son de EE.UU.
No es una anomalía tectónica. Es un **sesgo instrumental**: EE.UU. tiene la red de sismógrafos más densa del mundo (ANSS). Detectan microsismos de magnitud 0.5 que en África o Asia nadie detectaría porque no hay sismógrafos suficientes.

### Conclusión 2: El 91.5% de los sismos son superficiales (< 70 km)
Refleja la física real: la mayoría de terremotos ocurren en la corteza superior donde las rocas son más frágiles. Los terremotos profundos son raros y solo ocurren en zonas de subducción.

### Conclusión 3: Hoy hay menos M≥4.0 que la media histórica
La media histórica de 2025 es 38.35 terremotos/día con M≥4.0. Registramos 14. Hay dos razones: variabilidad natural (el número diario varía mucho) y latencia de consolidación (los últimos eventos del día todavía no tienen magnitud definitiva asignada por los analistas del USGS).

---

## 15. Preguntas que probablemente hará el profesor

### Sobre Kafka

**P: ¿Por qué usas Kafka en lugar de guardar directamente de la API de USGS a PostgreSQL?**
R: Por desacoplamiento y fiabilidad. Si la base de datos cae un momento, los mensajes quedan en Kafka y no se pierden. Además, si necesitara varios consumidores en paralelo, Kafka reparte la carga. La arquitectura producer-consumer es el patrón estándar en sistemas de ingesta de datos en tiempo real.

**P: ¿Qué es un topic de Kafka?**
R: Es como una cola de mensajes con nombre. El productor escribe mensajes en el topic `terremotos.live` y el consumidor los lee. Los mensajes quedan guardados durante el tiempo de retención configurado (72 horas en este proyecto), aunque ya se hayan leído.

**P: ¿Qué significa que el commit sea manual?**
R: Que el consumidor no confirma en Kafka que procesó el mensaje hasta que lo ha guardado correctamente en PostgreSQL. Si falla antes del commit, Kafka lo entrega de nuevo. Si el commit fuera automático y PostgreSQL fallara, el dato se perdería.

**P: ¿Qué es el `auto_offset_reset="earliest"`?**
R: Cuando el consumidor se conecta por primera vez (o si se pierde el offset), en lugar de empezar desde los mensajes nuevos empieza desde el principio de lo que haya en Kafka. Así no se salta eventos que llegaron mientras estaba parado.

---

### Sobre la base de datos y el modelo

**P: ¿Por qué hay una tabla `eventos_actuales` y otra `eventos_versiones`?**
R: `eventos_actuales` tiene solo el estado más reciente de cada terremoto (una fila por sismo). `eventos_versiones` guarda cada revisión histórica. USGS actualiza continuamente sus terremotos durante horas o días después del evento inicial. Así puedo saber cómo evolucionó la magnitud de un sismo.

**P: ¿Qué es la tabla `eventos_cuarentena`?**
R: Donde van los terremotos que fallaron validación (coordenadas imposibles, JSON corrupto). En vez de descartarlos, los guardo íntegros con el motivo del rechazo. Sirve para auditar problemas en los datos fuente y no perder trazabilidad.

**P: ¿Por qué una magnitud negativa no va a cuarentena?**
R: Porque físicamente es posible. Los microsismos de microfractura pueden tener magnitudes negativas (es una escala logarítmica sin límite inferior). En lugar de rechazarlo, se guarda con el flag `mag_negativa = TRUE` para que el analista sepa que es un valor atípico pero válido.

**P: ¿Qué son los índices de la base de datos y para qué sirven?**
R: Son estructuras de búsqueda que PostgreSQL mantiene en paralelo a la tabla. Con un índice en `time_ms`, una consulta de "dame los terremotos de las últimas 24 horas" no tiene que leer todas las filas — salta directamente a las del rango de fechas. Creé índices en `time_ms`, `country_id`, `mag` y `mode` porque son los filtros que usa la API.

**P: ¿Qué es `ON CONFLICT DO NOTHING` en el SQL?**
R: Significa "si ya existe una fila con la misma clave primaria, no hagas nada en lugar de dar error". Se usa en `eventos_raw` y `eventos_versiones` para que si el productor reenvía el mismo mensaje (at-least-once), no pete con un error de duplicado.

**P: ¿Qué es `dim_pais` y por qué está separada?**
R: Es la tabla de países de Natural Earth. Está separada porque es una "dimensión" estática: los 177 países no cambian. Los terremotos tienen una clave foránea `country_id` que apunta a esta tabla. Así no se repite el nombre del país en cada fila de terremoto — solo el código (ej: `ESP`).

---

### Sobre el mapa y el frontend

**P: ¿Cómo funciona el mapa? ¿Hiciste el mapa desde cero?**
R: No, usé la librería Leaflet, que es open source y la estándar para mapas web interactivos. Lo que hice fue configurarla y conectarla a la API. Los tiles (las imágenes del mapa) vienen de OpenStreetMap, y las fronteras de los países vienen del archivo GeoJSON de Natural Earth.

**P: ¿Cómo sabe el punto del mapa en qué país está?**
R: El país lo asigna el consumidor de Python al guardar en PostgreSQL, usando el archivo `paises.geojson`. El frontend solo muestra lo que ya viene con `country_name` en la respuesta de la API. El frontend no hace geolocalización propia.

**P: ¿Por qué el frontend está en Netlify y no en Docker?**
R: El frontend es una web estática (HTML/CSS/JS generado). Netlify lo publica gratis y de forma global en una CDN. No tiene sentido meterlo en Docker junto con el backend porque no necesita ejecutar código de servidor — el navegador del usuario lo ejecuta directamente.

**P: ¿Por qué necesitas ngrok?**
R: Porque la API FastAPI corre en mi ordenador local (`localhost:8000`) y el frontend está en Netlify (en internet). Para que la web pueda hacer peticiones a la API, necesito exponer mi localhost a internet temporalmente. ngrok crea un túnel HTTPS que redirige las peticiones de internet a mi `localhost:8000`.

---

### Sobre el enriquecimiento geográfico

**P: ¿Cómo asignas el país a cada terremoto?**
R: Tengo un archivo GeoJSON con los polígonos de los 177 países. Para cada terremoto con coordenadas (lon, lat), hago una búsqueda espacial: compruebo en qué polígono cae el punto. Uso la librería Shapely y un árbol STRtree para hacerlo eficientemente.

**P: ¿Qué es el STRtree y por qué no haces la búsqueda directamente?**
R: STRtree es un árbol de índice espacial. Si tuviera que comprobar 177 polígonos uno por uno para cada terremoto, sería muy lento. El STRtree primero filtra por cajas delimitadoras (muy barato computacionalmente) y solo aplica el test exacto en los candidatos relevantes. Medí que es 80 veces más rápido que la fuerza bruta para 5000 eventos.

**P: ¿Qué pasa si un terremoto está en el mar?**
R: El punto no cae en ningún polígono, así que `country_id` queda en `NULL` y el flag `sin_pais = TRUE`. Aparece en estadísticas como "Sin país asignado (marítimo)". No es un error — el sistema lo recoge y lo distingue correctamente de los terremotos en tierra.

---

### Sobre el diseño general

**P: ¿Qué pasaría si el productor se cae y estuvo parado 2 horas?**
R: Al reiniciar, el productor carga `productor_estado` de PostgreSQL (que persiste) y sabe qué terremotos ya publicó. Vuelve a consultar USGS y publica solo los que son nuevos o tienen revisiones más recientes. Los que ocurrieron hace más de 24 horas no estarán en el feed live de USGS, pero para eso existe el script `descargar_historico.py` que puede rellenar el hueco.

**P: ¿Qué es el modo "replay" y para qué sirve?**
R: Es un topic de Kafka separado (`terremotos.replay`) para pruebas de demostración. Publica 8 mensajes controlados que prueban los casos difíciles: duplicados, revisiones, regresiones, coordenadas inválidas, magnitud nula y eventos marítimos. El consumidor los procesa igual que los de `terremotos.live` pero los guarda con `mode='replay'` para separarlos.

**P: ¿Cómo evitas que si recibes el mismo terremoto dos veces se guarde duplicado?**
R: Antes de hacer INSERT, el consumidor consulta si ya existe ese `id`. Si ya existe con el mismo `updated_ms`, lo salta (duplicado). Si existe con un `updated_ms` más antiguo, hace UPDATE. Si llega uno con `updated_ms` más antiguo que el que ya tenemos, lo ignora (regresión). Es la idempotencia at-least-once.

**P: ¿Qué hace el healthcheck de Docker Compose?**
R: Cada servicio tiene una comprobación automática de que sigue vivo. Por ejemplo, el productor escribe un fichero `/tmp/ready` cuando está listo, y Docker lo comprueba periódicamente. El consumidor y la API tienen el mismo mecanismo. Si un servicio no pasa el healthcheck, Docker Compose puede reiniciarlo automáticamente y los otros servicios que dependen de él esperan a que esté `healthy` antes de arrancar.

---

## 16. Números clave para citar en la defensa

- **~418 eventos** en la base de datos (últimas 24h)
- **355 con país asignado**, 63 marítimos sin país
- **5 con profundidad negativa** (físicamente válidos)
- **1 con magnitud nula**
- **177 países** en `dim_pais`
- **El 84%** de eventos son de EE.UU. (sesgo instrumental)
- **El 91.5%** son superficiales (< 70 km)
- **38.35 terremotos/día** es la media histórica global con M≥4.0 en 2025
- **80 veces más rápido** la búsqueda espacial con STRtree vs fuerza bruta
- **11/11 pruebas de aceptación** superadas

---

## 17. ¿Es suficiente con saber esto para la defensa?

Sí, con esta guía tienes suficiente para defenderte bien. Pero hay términos técnicos que pueden pillarte si no los tienes interiorizados.

**Lo más importante: si no sabes algo, no inventes.** El profesor lo nota inmediatamente y es peor que reconocer que no recuerdas el detalle exacto.

---

### Cómo responder si te quedas en blanco

La frase que te salva en casi cualquier pregunta técnica:

> *"Lo que hace básicamente es [explicación simple], aunque no recuerdo exactamente el nombre técnico del concepto."*

**Ejemplo:**
- Profesor: *"¿Qué es el STRtree?"*
- Tú: *"Es el índice espacial que usamos para buscar en qué país está cada terremoto. En lugar de comparar con los 177 polígonos uno por uno, hace una prefiltra por cajas delimitadoras y solo comprueba los que pueden coincidir. No recuerdo exactamente cómo se llama la estructura interna, pero sé que es 80 veces más rápido que la fuerza bruta porque lo medimos con el benchmark."*

---

### Los 5 conceptos que MÁS probable es que pregunten con nombre técnico

| Concepto | Respuesta de 2 frases |
|---|---|
| **Idempotencia** | Que procesar el mismo mensaje varias veces da el mismo resultado. Lo conseguimos comprobando el `updated_ms` antes de hacer INSERT o UPDATE. |
| **At-least-once** | Kafka garantiza que el mensaje llega como mínimo una vez, no exactamente una. Por eso necesitamos idempotencia en el consumidor. |
| **GeoJSON** | Formato estándar para representar datos geográficos en JSON. Leaflet lo entiende nativamente. Cada terremoto es un "Feature" con coordenadas y propiedades. |
| **Consumer Group** | Identificador del consumidor en Kafka. Si hubiera varios consumidores en el mismo grupo, Kafka reparte los mensajes. Nosotros solo tenemos uno: `observatorio-consumidor`. |
| **Punto en polígono** | La operación espacial para asignar país. Dado un punto (lon, lat), detecta en qué polígono de país cae. |

---

### Lo que NO deberías preocuparte si no sabes

Hay cosas de ingeniería avanzada que un alumno razonablemente no tiene por qué saber en detalle:

- Cómo funciona KRaft internamente en Kafka (el mecanismo de consenso)
- El protocolo exacto de handshake de ngrok
- Cómo construye el árbol STRtree internamente
- El cálculo exacto de la escala de magnitud de Richter

Si te preguntan algo así: *"Usé la librería X que se encarga de eso internamente, yo configuré los parámetros pero no entré en la implementación interna."*

---

### Consejo final

Lo que más te va a ayudar es **saber explicar el flujo completo con tus palabras**, incluso sin recordar nombres exactos:

**USGS → Productor → Kafka → Consumidor → PostgreSQL → API → Leaflet (mapa)**

Eso demuestra que entiendes qué hace el sistema y por qué, que es lo que realmente evalúa una defensa oral.
