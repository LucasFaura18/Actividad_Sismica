# 🌍 Proyecto: Observatorio de Actividad Sísmica

**Sistemas de Big Data · RA1 (sesiones 1–8: ingesta y persistencia) y RA2 (sesión 10: cuadro de mando)**

- **Sistema distribuido en contenedores Docker** para la ingesta en tiempo real, transporte en streaming, enriquecimiento geográfico, persistencia relacional y análisis comparativo de terremotos a nivel global.
- **Cuadro de mando analítico** con los eventos USGS (M ≥ 4) de 2025 y 2026, publicado como web estática y como cuaderno de Jupyter.

## 🔗 Enlaces

| Qué es | Enlace |
|---|---|
| 📊 **Cuadro de mando** (web interactiva) | https://dashboard-actividad-sismica.netlify.app/ |
| 📓 **Cuaderno de Jupyter ejecutado** (análisis completo) | https://cuaderno-sismico.netlify.app/ |
| 🗺️ Panel en vivo del sistema (Angular + Leaflet, requiere ngrok) | https://actividad-sismica.netlify.app |

---

## 📊 Cuadro de Mando (RA2)

Cuadro de mando de una sola pantalla para explorar la actividad sísmica mundial. Se diseñó siguiendo los principios de Stephen Few
vistos en la sesión 10: se entiende de un vistazo, cada número lleva una referencia y se elimina todo lo que no aporte información.

### Qué muestra

| Zona | Contenido |
|---|---|
| **Filtros** (arriba) | Periodo, magnitud mínima y máxima con atajos (≥ 4, ≥ 5, ≥ 6, ≥ 7), clase de profundidad y país o zona. Todos actualizan **todo el panel** a la vez. |
| **4 KPIs** | Eventos del periodo, magnitud máxima, eventos M ≥ 6 y profundidad mediana. Cada uno se compara con una referencia (media mensual de 2025 o umbral crítico). |
| **Mapa** | Un punto por terremoto: **color = profundidad del foco**, **tamaño = magnitud**. |
| **Línea temporal** | Eventos por día, semana o mes, con la media y los eventos M ≥ 5 y M ≥ 7 destacados. |
| **Ranking** | Países o zonas de 8°×8° con más eventos (las zonas incluyen el mar). Un clic en una barra filtra todo el panel. |
| **Mayores terremotos** | Los 10 de mayor magnitud; un clic marca el evento en el mapa. |
| **Histograma** | Distribución de la profundidad o de la magnitud. |
| **ⓘ** | Fuentes, método y límites de los datos. |

### Decisiones de diseño

- **Color con significado, en una sola gama de azules.** El profundo se ve más claro y el superficial (el más dañino) más oscuro:

  | Profundidad | Color | Uso |
  |---|---|---|
  | Superficial (< 70 km) | `#08306b` azul marino | También resalta pico, umbral y variaciones |
  | Intermedia (70–300 km) | `#2b7bba` azul medio | |
  | Profunda (> 300 km) | `#8ecae6` azul claro | |
  | Neutro / sin país asignado | grises `#4a5568` y `#a0aec0` | |

  Se evitaron el rojo y el amarillo, y es una paleta apta para daltonismo porque solo varía la luminosidad.
- **Jerarquía visual:** KPIs arriba, mapa y línea temporal en el centro, detalle abajo y a la derecha.
- **Sin gráficos 3D ni de sectores.** Los ejes de conteo empiezan siempre en 0.
- **«Sin país asignado» nunca se elimina:** es sismicidad real en el mar, no un error de datos.
- **Texto mínimo:** una sola leyenda bajo el mapa en gris, sin negritas ni títulos redundantes.

### Cómo funciona

```
PostgreSQL / Supabase ──► scripts/exportar_cuadro_mando.py ──► dashboard/datos.json
                                                                       │
                                            dashboard/index.html (Plotly + MapLibre, sin servidor)
                                                                       │
                                                         Netlify (carpeta dashboard/)
```

La web es **estática**: lee `datos.json` y no necesita API, ngrok ni el ordenador encendido.

```bash
# Regenerar los datos del cuadro de mando (lee SUPABASE_DB_URL del .env)
python scripts/exportar_cuadro_mando.py
# O leyendo del PostgreSQL de Docker
python scripts/exportar_cuadro_mando.py --local

# Verlo en local antes de subir cambios
cd dashboard
python -m http.server 8080      # abrir http://localhost:8080
```

### Cuaderno de Jupyter

[notebooks/cuadro_mando.ipynb](notebooks/cuadro_mando.ipynb) documenta todo el proceso: credenciales por variable de entorno,
extracción SQL, análisis de calidad antes y después de la limpieza, datos de cada visualización, el propio cuadro de mando
incrustado (es la misma plantilla `dashboard/index.html`) y las evidencias numéricas de las conclusiones.

```bash
pip install -r notebooks/requirements.txt
python scripts/_generar_notebook.py        # regenera el .ipynb desde el script
# Abrir el cuaderno en Jupyter/VS Code y ejecutar con «Restart & Run All» (necesita SUPABASE_DB_URL en .env)
```

El HTML ejecutado que se publica en Netlify está en [cuaderno_web/index.html](cuaderno_web/index.html).

### Despliegue

Cada sitio de Netlify está enlazado a este repositorio y se publica tal cual, sin compilar. Un `git push` a `main` los actualiza:

| Sitio | Carpeta publicada |
|---|---|
| Cuadro de mando | [dashboard/](dashboard/) |
| Cuaderno ejecutado | [cuaderno_web/](cuaderno_web/) |

---

## 🏛️ Arquitectura del Sistema

```
                      ┌──────────────────────┐
                      │ USGS Earthquake Feed │ (HTTP GET / 60s)
                      └──────────┬───────────┘
                                 │
                                 ▼
┌── Docker Compose ────────────────────────────────────────────────────────┐
│                                                                          │
│  [ productor ] Python 3.12 + aiokafka + httpx                           │
│        │                                                                 │
│        ▼ (topic: terremotos.live / terremotos.replay)                    │
│  [ kafka ] Apache Kafka 4.1.0 (KRaft sin ZooKeeper)                      │
│        │                                                                 │
│        ▼ (at-least-once con commit manual)                               │
│  [ consumidor ] Python 3.12 + Shapely (STRtree R-Tree)                   │
│        │                                                                 │
│        ▼ (transacción ACID / upsert idempotente)                         │
│  [ postgres ] PostgreSQL 16.10 (eventos_actuales, dim_pais, cuarentena)  │
│        ▲                                                                 │
│        │ (consultas preparadas / pool asyncpg)                           │
│  [ api ] Python 3.12 + FastAPI + Uvicorn (0.0.0.0:8000)                  │
│                                                                          │
└────────────────────────────────┬─────────────────────────────────────────┘
                                 │ (127.0.0.1:8000)
                                 ▼
                        [ Túnel ngrok ] (HTTPS público con TLS)
                                 ▲
                                 │ (Fetch cada 60s / CORS)
                        [ Panel Netlify ] (SPA Angular 20 + Leaflet)
```

---

## 🚀 Puesta en Marcha Rápida (Entorno Limpio)

### 1. Requisitos Previos
- Docker Engine y Docker Compose v2.
- Puertos libres en `127.0.0.1`: `8000` (API), `5433` (PostgreSQL) y `9092` (Kafka).
  PostgreSQL escucha en el `5432` dentro de Docker y se publica en el `5433` del equipo para no chocar con una instalación local de Postgres que ya use el `5432`. Si tu `5432` está libre y lo prefieres, cambia el mapeo en `compose.yaml`.

### 2. Configuración y Arranque
```bash
# 1. Copiar la plantilla de variables de entorno
copy .env.example .env

# 2. Levantar los 5 servicios obligatorios
docker compose up --build -d

# 3. Comprobar que los 5 contenedores estén en estado healthy
docker compose ps
```

### 3. Verificación de Endpoints
```bash
# Comprobación de salud e ingesta
curl http://127.0.0.1:8000/api/salud

# Consulta GeoJSON FeatureCollection
curl http://127.0.0.1:8000/api/eventos

# Métricas estadísticas y comparación con 2025
curl http://127.0.0.1:8000/api/estadisticas
```

### 4. Cargar el histórico de 2025 (solo la primera vez)
Una base de datos recién creada **no trae el histórico**: sin él, el panel solo muestra los últimos días y la comparación con 2025 sale a 0.
El cargador descarga de USGS los 12 meses (≈ 18.300 eventos M ≥ 4), los enriquece con el país y los guarda con `mode = 'historico_2025'`.
Es idempotente: se puede repetir sin duplicar datos. Los servicios deben estar levantados.

```powershell
# PowerShell, desde la raíz del proyecto
docker compose run --rm --no-deps -v "${PWD}/datos/historico:/app/datos/historico" consumidor python -m src.ingestion.download_2025
```
```bash
# Comprobar: debe haber ≈ 18.302 eventos en modo historico_2025
docker compose exec postgres psql -U observatorio -d observatorio -c "select mode, count(*) from eventos_actuales group by 1"
```
Los `.geojson` descargados quedan en `datos/historico/` y están ignorados por git.

### 5. Lanzar el Panel Angular en Local (Desarrollo)
```bash
cd recursos/observatorio-sismico/frontend
npm install
npm start
# Abrir en el navegador: http://localhost:4200
```
> **Ojo con `config.json`.** El archivo `recursos/observatorio-sismico/frontend/public/config.json` está configurado para la versión publicada en Netlify,
> así que su `apiUrl` apunta al túnel de ngrok del autor (`https://activate-manmade-afloat.ngrok-free.dev`), que solo responde si ese equipo y su túnel están encendidos.
> Para probar el panel **en local con tu propio Docker** (sin ngrok), cambia `apiUrl` a `http://127.0.0.1:8000` y recarga la página.
> Para **publicar tu propia versión**, pon en `apiUrl` la URL HTTPS de tu túnel (ver «Demostración en vivo») y haz commit y push.

### Si algo falla
| Síntoma | Causa y solución |
|---|---|
| `password authentication failed for user "observatorio"` en el log de la API | La contraseña de Postgres se fija al **crear el volumen**. Si cambias o pierdes el `.env` después, ya no coincide. Vuelve a usar el `.env` original. Si borraste los contenedores y los recreas con `docker compose up --build -d` usando los valores por defecto del `compose.yaml`, también se resuelve cuando el fallo venía de contenedores antiguos con otra contraseña guardada. Para empezar de cero (⚠️ borra los datos): `docker compose down -v`. |
| Contenedores `unhealthy` | Mira `docker compose logs api` (o `consumidor`, `productor`). |
| El panel no muestra 2025 | Falta cargar el histórico (paso 4). |
| `npm` falla o el puerto 4200 está ocupado | Cierra otras instancias de `npm start`. |

---

## 📚 Índice de Entregables y Documentación (Punto 12)

| Documento / Entregable | Ubicación | Descripción |
|---|---|---|
| **Modelo de Datos** | [docs/modelo_datos.md](docs/modelo_datos.md) | Modelo conceptual (Mermaid), lógico y físico, grano, claves e índices B-Tree. |
| **Diccionario de Datos** | [docs/diccionario_datos.md](docs/diccionario_datos.md) | Registro de procedencia, tipos, rangos y nulos de cada campo y tabla. |
| **Calidad de Datos** | [sql/consultas_calidad.sql](sql/consultas_calidad.sql) | Consultas SQL de las 6 dimensiones de calidad, análisis antes/después y cuarentena. |
| **Análisis y Conclusiones** | [docs/analisis_conclusiones.md](docs/analisis_conclusiones.md) | 3 conclusiones fundamentadas con cifras, filtros, retrasos de reporte y sesgos. |
| **Complejidad y Costes** | [docs/informe_complejidad_costes.md](docs/informe_complejidad_costes.md) | Benchmarks empíricos (3 tamaños), análisis a $10^8$ registros y TCO anual. |
| **Pruebas de Aceptación** | [docs/evidencias_pruebas_aceptacion.md](docs/evidencias_pruebas_aceptacion.md) | Matriz 11/11 pruebas superadas (duplicados, regresión, cuarentena, túnel). |
| **Guía de Despliegue** | [docs/despliegue_ngrok_netlify.md](docs/despliegue_ngrok_netlify.md) | Instrucciones paso a paso para ngrok y Netlify en la defensa. |
| **Supabase + Jupyter** | [docs/supabase_jupyter.md](docs/supabase_jupyter.md) · [notebooks/cuadro_mando.ipynb](notebooks/cuadro_mando.ipynb) | |

---

## 🎮 Demostración en Vivo para la Defensa

### Orden para dejarlo todo funcionando
1. Docker abierto y `docker compose up --build -d` con los 5 servicios `healthy`.
2. Histórico de 2025 cargado (paso 4 de la puesta en marcha).
3. Túnel ngrok abierto (siguiente apartado).
4. Panel de Netlify publicado con la URL del túnel en `config.json`.

El ordenador, Docker y el túnel deben seguir encendidos durante la defensa. Si se apagan, Netlify sigue sirviendo la web pero sin datos nuevos, y el panel muestra el aviso de que no puede actualizar.

### 1. Activar el Túnel HTTPS (ngrok)

**Primera vez:**
```powershell
winget install ngrok.ngrok                 # instalar ngrok (cerrar y abrir la terminal después)
ngrok config add-authtoken TU_TOKEN        # token de https://dashboard.ngrok.com/get-started/your-authtoken
```
> El token es secreto: nunca va a Git ni al frontend. Se guarda solo en `%LOCALAPPDATA%\ngrok\ngrok.yml`.
>
> Si ngrok dice `unknown version '3'`, el agente instalado es antiguo (winget instaló la 3.3.1). Actualízalo con un archivo de configuración vacío (`version: 2`): `ngrok update --config ruta\vacio.yml`.

**Cada vez que lo uses**, con el dominio fijo gratuito de la cuenta (`https://activate-manmade-afloat.ngrok-free.dev`, se ve en https://dashboard.ngrok.com/domains):
```bash
ngrok http --url=activate-manmade-afloat.ngrok-free.dev 8000
```
Al ser un dominio fijo, **no hay que tocar nada más** al reiniciar el túnel. Comprobación:
```bash
curl -H "ngrok-skip-browser-warning: true" https://activate-manmade-afloat.ngrok-free.dev/api/salud
# → {"status":"ok","servicio":"api","postgres":"ok", ...}
```

**Si usas otro dominio** (sin dominio fijo la URL cambia en cada ejecución): pon la URL HTTPS en
`recursos/observatorio-sismico/frontend/public/config.json` (campo `apiUrl`, sin `/api` al final), haz commit y push.
Netlify compila con `npm run build` y republica solo. Después recarga el panel con Ctrl + F5.

### 2. Ejecutar la Reproducción Histórica Acelerada
Para demostrar actividad en vivo sin esperar eventos naturales:
```bash
docker exec actividad_sismica-productor-1 python -m src.productor_replay
```
Los eventos históricos se inyectan por Kafka aislados en el topic `terremotos.replay` bajo la etiqueta `[REPRODUCCIÓN]`, ejecutando casos controlados de duplicado, revisión de magnitud y cuarentena.
