#!/usr/bin/env python3
"""Genera notebooks/cuadro_mando.ipynb (cuadro de mando analítico para Jupyter).

Uso:  python scripts/_generar_notebook.py
"""

from __future__ import annotations

import json
from pathlib import Path


def md(texto: str) -> dict:
    lineas = texto.strip("\n").split("\n")
    return {"cell_type": "markdown", "metadata": {}, "source": [l + "\n" for l in lineas[:-1]] + [lineas[-1]]}


def code(texto: str) -> dict:
    lineas = texto.strip("\n").split("\n")
    return {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {},
        "outputs": [],
        "source": [l + "\n" for l in lineas[:-1]] + [lineas[-1]],
    }


CONCLUSIONES = (Path(__file__).parent / "_conclusiones.md").read_text(encoding="utf-8") if (
    Path(__file__).parent / "_conclusiones.md"
).exists() else "## 7. Conclusiones\n\n(pendiente)"

cells = [
    md(r"""
# Observatorio sísmico — Cuadro de mando analítico

## Objetivo
Dar una **visión rápida y contrastada de la actividad sísmica mundial** (histórico 2025 completo + eventos recientes del
flujo en vivo) para decidir **dónde y cuándo mirar con más atención**: qué zonas concentran más eventos, cuándo se
producen los picos y qué parte de la sismicidad es superficial (la más peligrosa para la población).

## Audiencia
**Protección Civil / equipos de seguimiento de riesgo.** No necesitan conocer la técnica: necesitan saber si el periodo
que miran es *normal o anómalo* respecto al comportamiento de 2025, y dónde se concentra el riesgo.

## Cómo está organizado este cuaderno

```
Base de datos (PostgreSQL / Supabase)
   │  SQL: columnas explícitas + LEFT JOIN con países + coordenadas del JSON
   ▼
DataFrame de pandas ──► calidad ANTES ──► limpieza ──► calidad DESPUÉS
   │
   ▼
Datos de cada gráfico y KPIs (pandas)
   │
   ▼
Plantilla web (dashboard/index.html) + datos incrustados ──► cuadro de mando interactivo
```

| Sección | Qué responde |
|---|---|
| 1–2. Credenciales y extracción | ¿De dónde salen los datos y cómo se leen? |
| 3. Calidad previa | ¿Cómo llegan los datos? (tipos, nulos, rangos, duplicados, tipos de magnitud, latencias) |
| 4. Limpieza | ¿Qué se corrige y qué **no** (el mar y los nulos se conservan)? |
| 5. Datos de cada gráfico y KPIs | ¿Qué cálculo hay detrás de cada visualización? |
| 6. Cuadro de mando | La misma web de Netlify, interactiva, dentro del cuaderno |
| 7–8. Evidencias y conclusiones | ¿Qué cifras sostienen las conclusiones? |

## Cómo leerlo (patrón en Z)
1. **Arriba:** 4 KPIs, cada uno comparado con una referencia (media mensual de 2025 o un umbral crítico).
2. **Centro:** mapa interactivo (dónde) y línea temporal (cuándo).
3. **Abajo:** países/zonas con más sismos y distribución de magnitud y profundidad.

Todos los filtros (periodo, magnitud, país/zona) actualizan **todo** el cuadro de mando.

## Decisiones de diseño
- **Color con significado:** gama de azules según la profundidad: azul marino = superficial (<70 km, más dañino), azul medio = intermedia, azul claro = profunda;
  gris pizarra = valores neutros; gris claro = «Sin país asignado».
- **Sin gráficos 3D ni sectores.** Barras y ejes de conteo siempre desde 0.
- **«Sin país asignado» nunca se elimina:** es sismicidad real en el mar, no un error de datos.
"""),
    md("## 0. Instalación y entorno"),
    code(r"""
# Instala solo lo que falte (en un entorno ya preparado no hace nada). Alternativa: pip install -r notebooks/requirements.txt
import importlib.util
import subprocess
import sys

MODULOS = {"sqlalchemy": "sqlalchemy", "psycopg2-binary": "psycopg2", "pandas": "pandas", "numpy": "numpy",
           "python-dotenv": "dotenv", "nbformat": "nbformat"}
faltan = [paquete for paquete, modulo in MODULOS.items() if importlib.util.find_spec(modulo) is None]
if faltan:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", *faltan])
    print("Instalado:", faltan, "· si algún import falla, reinicia el kernel")

print("Entorno listo")
"""),
    md(r"""
## 1. Credenciales (solo desde variables de entorno)

La conexión **nunca** lleva la contraseña escrita en el cuaderno. Se lee de la variable **`SUPABASE_DB_URL`**, que ya está
en el archivo `.env` de la raíz del proyecto (el cuaderno lo encuentra solo). Si no existe, la pide por teclado sin mostrarla.

> Si da `Network is unreachable`, tu red no alcanza IPv6: usa en el `.env` la URI del **Session pooler** de Supabase
> (*Connect → Session pooler*), que es IPv4.
"""),
    code(r"""
import os
from getpass import getpass

try:
    from dotenv import load_dotenv
    load_dotenv()          # busca el .env subiendo desde la carpeta del cuaderno hasta la raíz del proyecto
except ImportError:
    pass


def leer_secreto(nombre: str) -> str:
    # Lee la variable de entorno (.env) o, si falta, la pide sin mostrarla.
    valor = os.environ.get(nombre, "")
    if valor:
        return "".join(valor.split())
    return "".join(getpass(f"{nombre}: ").split())


def normalizar_dsn(url: str) -> str:
    # Adapta la URI de Supabase al driver psycopg2 de SQLAlchemy y exige SSL.
    for prefijo in ("postgresql://", "postgres://"):
        if url.startswith(prefijo):
            url = "postgresql+psycopg2://" + url[len(prefijo):]
    if "sslmode=" not in url:
        url += ("&" if "?" in url else "?") + "sslmode=require"
    return url


DB_URL = normalizar_dsn(leer_secreto("SUPABASE_DB_URL"))
assert DB_URL, "Falta SUPABASE_DB_URL"
print("Credenciales cargadas (no se muestran)")
"""),
    md(r"""
## 2. Extracción con SQL

Decisiones de la consulta:
- **Solo las columnas necesarias** (nada de `SELECT *`).
- **`LEFT JOIN` con `dim_pais`** (la tabla de referencia de países del proyecto): conserva el **100 %** de los eventos,
  incluidos los marítimos, que llegan con país nulo.
- Se traen **ambas fuentes** (`mode`): `historico_2025` (M ≥ 4.0, año completo) y `live` (flujo reciente, todas las magnitudes).
- **Las coordenadas se extraen del JSON original** (`eventos_raw.payload`, el GeoJSON de USGS) directamente en la consulta SQL,
  con los operadores `->` y `->>` de JSONB. Un `COALESCE` recurre a la columna `lon`/`lat` si faltase el JSON.
  Las columnas nativas se traen también (`lon_col`, `lat_col`) solo para contrastarlas. El JSON de los eventos en **cuarentena**
  se audita aparte.
- La conexión se **cierra siempre** (`engine.dispose()`) al terminar.
"""),
    code(r"""
import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text

SQL_EVENTOS = '''
SELECT e.id, e.time_ms, e.updated_ms, e.ingested_at_ms,
       e.mag, e.mag_type, e.place, e.depth_km,
       COALESCE((r.payload -> 'geometry' -> 'coordinates' ->> 0)::float, e.lon) AS lon,
       COALESCE((r.payload -> 'geometry' -> 'coordinates' ->> 1)::float, e.lat) AS lat,
       (r.payload -> 'geometry' -> 'coordinates' ->> 2)::float AS prof_json,
       (r.payload IS NOT NULL) AS tiene_json,
       e.lon AS lon_col, e.lat AS lat_col,
       e.mode, e.country_id,
       p.country_name AS pais, p.continent AS continente
FROM eventos_actuales e
LEFT JOIN dim_pais p ON p.country_id = e.country_id
LEFT JOIN eventos_raw r ON r.id = e.id AND r.updated_ms = e.updated_ms
'''

SQL_TOTAL = "SELECT COUNT(*) FROM eventos_actuales"

SQL_CUARENTENA = '''
SELECT cuarentena_id, id, motivo, source,
       (payload_raw -> 'geometry' -> 'coordinates' ->> 0) AS lon_json,
       (payload_raw -> 'geometry' -> 'coordinates' ->> 1) AS lat_json
FROM eventos_cuarentena
'''

engine = create_engine(DB_URL, pool_pre_ping=True)
try:
    with engine.connect() as conn:
        total_bd = conn.execute(text(SQL_TOTAL)).scalar()
        eventos_raw = pd.read_sql_query(text(SQL_EVENTOS), conn)
        cuarentena = pd.read_sql_query(text(SQL_CUARENTENA), conn)
except Exception as exc:
    raise RuntimeError(f"No se pudo leer de la base de datos: {exc}") from exc
finally:
    engine.dispose()   # libera siempre la conexión

# El LEFT JOIN no debe perder ni duplicar eventos
assert len(eventos_raw) == total_bd, f"JOIN altera el nº de eventos: {len(eventos_raw)} vs {total_bd}"
print(f"Eventos extraídos: {len(eventos_raw):,} (100 % de eventos_actuales) · en cuarentena: {len(cuarentena)}")
print(eventos_raw.groupby("mode").size().rename("eventos").to_frame())
"""),
    md(r"""
### Coordenadas del JSONB frente a las columnas (Exactitud)

La consulta anterior ya trae las coordenadas del **JSON original**. Aquí se contrastan con las columnas normalizadas de
`eventos_actuales`: si el JSON y la columna difiriesen, habría un fallo en la ingesta.
"""),
    code(r"""
con_json = eventos_raw[eventos_raw["tiene_json"]]
dif = pd.DataFrame({
    "lon": (con_json["lon"] - con_json["lon_col"]).abs(),
    "lat": (con_json["lat"] - con_json["lat_col"]).abs(),
    "profundidad (km)": (con_json["prof_json"] - pd.to_numeric(con_json["depth_km"], errors="coerce")).abs(),
}).max()
print(f"Eventos con JSON original: {len(con_json):,} de {len(eventos_raw):,} ({len(con_json) / len(eventos_raw):.1%})")
print("Diferencia máxima JSONB vs columna (grados / km):")
print(dif.round(6).to_string())
assert dif.fillna(0).max() < 1e-6, "Las coordenadas del JSON no coinciden con las columnas"
"""),
    md(r"""
## 3. Análisis de calidad **previo** a la limpieza

Se evalúan las dimensiones de calidad sobre los datos tal y como llegan de la base, **antes de tocar nada**:

| Dimensión | Qué se mide |
|---|---|
| Completitud | % de nulos por columna |
| Unicidad | ids duplicados |
| Validez | tipos de dato y rangos (lat ∈ [−90, 90], lon ∈ [−180, 180], magnitud, profundidad) |
| Consistencia | `updated ≥ time` (una revisión no puede ser anterior al evento) |
| Actualidad | desfase entre el evento y su ingesta |
"""),
    code(r"""
def informe_calidad(df: pd.DataFrame) -> dict:
    # Calcula las métricas de calidad que se comparan antes y después de limpiar.
    t = pd.to_numeric(df["time_ms"], errors="coerce")
    u = pd.to_numeric(df["updated_ms"], errors="coerce")
    ing = pd.to_numeric(df["ingested_at_ms"], errors="coerce")
    mag = pd.to_numeric(df["mag"], errors="coerce")
    prof = pd.to_numeric(df["depth_km"], errors="coerce")
    return {
        "filas": len(df),
        "ids_duplicados": int(df["id"].duplicated().sum()),
        "pais_nulo": int(df["pais"].isna().sum()),
        "continente_nulo": int(df["continente"].isna().sum()),
        "mag_nula": int(mag.isna().sum()),
        "mag_negativa": int((mag < 0).sum()),
        "prof_nula": int(prof.isna().sum()),
        "prof_negativa": int((prof < 0).sum()),
        "lat_fuera_rango": int((~df["lat"].between(-90, 90)).sum()),
        "lon_fuera_rango": int((~df["lon"].between(-180, 180)).sum()),
        "updated_anterior_a_time": int((u < t).sum()),
        # Actualidad: solo tiene sentido en el flujo live (el histórico se cargó meses después del evento)
        "latencia_ingesta_live_mediana_min": round(float((((ing - t) / 60000)[df["mode"] == "live"]).median()), 1),
    }


calidad_antes = informe_calidad(eventos_raw)

print("TIPOS DE DATO (antes)")
print(eventos_raw.dtypes.astype(str).to_frame("tipo").T.to_string())
print("\nCOMPLETITUD: % de nulos por columna (antes)")
print((eventos_raw.isna().mean() * 100).round(2).to_frame("% nulos").T.to_string())
print("\nRANGOS (antes)")
print(eventos_raw[["mag", "depth_km", "lat", "lon"]].astype(float).describe().loc[["min", "max", "mean"]].round(2).to_string())
print("\nMÉTRICAS DE CALIDAD (antes)")
print(pd.Series(calidad_antes).to_frame("antes").to_string())
"""),
    md(r"""
### Lectura del estado inicial
- **Completitud:** `pais`/`continente` nulos = eventos que no caen en ningún polígono de país (**mar**). Es información
  válida, no un fallo; el criterio del proyecto es **no eliminarlos ni asignarles el país más cercano**.
- **Unicidad:** `id` es clave primaria en `eventos_actuales`, por eso no hay duplicados en el estado vigente.
  Las revisiones antiguas viven en `eventos_versiones`.
- **Validez:** una profundidad **negativa** en USGS significa foco por encima del nivel del mar (volcanes); es un valor
  físico legítimo. Se **marca**, no se corrige ni se pone a cero.
- **Magnitud nula (`ND`):** se conserva el evento y se excluye solo de los cálculos que necesitan la magnitud.
- **Cuarentena:** los eventos con coordenadas inválidas no llegan a `eventos_actuales`; se auditan aparte (siguiente celda).
"""),
    code(r"""
# Auditoría de la cuarentena: coordenadas extraídas del JSONB original directamente en SQL
print(f"Eventos en cuarentena: {len(cuarentena)}")
if len(cuarentena):
    print(cuarentena.groupby("motivo").size().rename("eventos").to_frame().to_string())
else:
    print("Ningún evento fue rechazado: todas las coordenadas estaban dentro de rango.")
"""),
    md(r"""
### Tipos de magnitud, unidades y latencias (Exactitud y Actualidad)

- **Unidades:** `mag` es adimensional (escala logarítmica), `depth_km` está en **km**, `time`/`updated` son **milisegundos desde epoch UTC**.
- **Exactitud:** USGS publica la magnitud con **escalas distintas** (`mww`, `mb`, `ml`, `md`…) que no son estrictamente comparables:
  las de mayor tamaño (`mww`, `mi`) son más fiables que las locales de eventos pequeños. Por eso el histórico se limita a M ≥ 4.0
  y la comparación del cuadro de mando entre *live* e histórico se hace solo con M ≥ 4.0.
- **Actualidad:** latencia = momento de ingesta − momento del evento. Solo tiene sentido en *live*; el histórico se cargó meses después.
"""),
    code(r"""
tipos = pd.crosstab(eventos_raw["mag_type"].fillna("ND"), eventos_raw["mode"])
tipos["% del total"] = (tipos.sum(axis=1) / tipos.sum().sum() * 100).round(1)
print("TIPOS DE MAGNITUD (nº de eventos por fuente)")
print(tipos.sort_values("% del total", ascending=False).head(10).to_string())

t_ms = pd.to_numeric(eventos_raw["time_ms"], errors="coerce")
lat_min = (pd.to_numeric(eventos_raw["ingested_at_ms"], errors="coerce") - t_ms) / 60000
rev_min = (pd.to_numeric(eventos_raw["updated_ms"], errors="coerce") - t_ms) / 60000
live = eventos_raw["mode"] == "live"
print("\nLATENCIA de ingesta en live (minutos): mediana %.1f · p95 %.1f · máx %.1f" % (
    lat_min[live].median(), lat_min[live].quantile(0.95), lat_min[live].max()))
print("Desfase entre el evento y su última revisión USGS (horas, mediana): histórico %.1f · live %.1f" % (
    (rev_min[~live] / 60).median(), (rev_min[live] / 60).median()))
"""),
    md(r"""
## 4. Limpieza y transformación

Reglas aplicadas y su justificación:

| Regla | Justificación |
|---|---|
| `time_ms` → `datetime` **UTC** | Las ventanas temporales deben ser homogéneas y sin ambigüedad horaria. |
| País/continente nulo → **«Sin país asignado»** | Evento real en el mar; se conserva el 100 % de los registros. |
| `mag`/`depth_km` nulos **no** se rellenan con 0 | Un 0 sería un dato falso (M0 o foco en superficie). Se dejan como `NaN` y se etiqueta `ND`. |
| Profundidad negativa se mantiene | Valor físico válido (foco sobre el nivel del mar). |
| Columnas derivadas | `mes`, `rango_magnitud`, `rango_profundidad`, `fuente`, `fecha_txt`, `celda` (8°×8°) y `region` para filtrar, agregar el mar y mostrar tooltips. |
"""),
    code(r"""
ORDEN_MAG = ["<4.0", "4.0–4.9", "5.0–5.9", "6.0–6.9", "≥7.0", "ND"]
ORDEN_PROF = ["Superficial (<70 km)", "Intermedia (70–300 km)", "Profunda (>300 km)", "ND"]
SIN_PAIS = "Sin país asignado"

ev = eventos_raw.copy()

# Fechas a datetime UTC
ev["event_time"] = pd.to_datetime(pd.to_numeric(ev["time_ms"], errors="coerce"), unit="ms", utc=True)
ev["ingested_time"] = pd.to_datetime(pd.to_numeric(ev["ingested_at_ms"], errors="coerce"), unit="ms", utc=True)

# Numéricos (NUMERIC de PostgreSQL puede llegar como Decimal/objeto)
for c in ("mag", "depth_km", "lat", "lon"):
    ev[c] = pd.to_numeric(ev[c], errors="coerce")

# Mar / sin país: se conserva y se nombra explícitamente
ev["pais"] = ev["pais"].fillna(SIN_PAIS)
ev["continente"] = ev["continente"].fillna("Sin continente (mar)")
ev["place"] = ev["place"].fillna("Lugar no disponible")

# Variables derivadas
ev["fuente"] = ev["mode"].map({"historico_2025": "Histórico 2025", "live": "Live (reciente)"}).fillna(ev["mode"])
ev["mes"] = ev["event_time"].dt.strftime("%Y-%m")
ev["rango_magnitud"] = pd.cut(
    ev["mag"], bins=[-np.inf, 4, 5, 6, 7, np.inf], labels=ORDEN_MAG[:5], right=False
).astype(object).where(ev["mag"].notna(), "ND")
ev["rango_profundidad"] = pd.cut(
    ev["depth_km"], bins=[-np.inf, 70, 300, np.inf], labels=ORDEN_PROF[:3], right=False
).astype(object).where(ev["depth_km"].notna(), "ND")
ev["fecha_txt"] = ev["event_time"].dt.strftime("%Y-%m-%d %H:%M UTC")
# Celda geográfica de 8°x8° (permite agregar también el MAR, que no tiene país) y región tomada del texto `place`
PASO_CELDA = 8
ev["celda"] = ((ev["lat"] + 90) // PASO_CELDA).astype(int).astype(str) + "," + ((ev["lon"] + 180) // PASO_CELDA).astype(int).astype(str)
ev["region"] = ev["place"].str.rsplit(", ", n=1).str[-1].str.strip()
ZLAB = ev.groupby("celda")["region"].agg(lambda x: x.value_counts().index[0])   # región más frecuente de cada celda
ev["mag_txt"] = ev["mag"].map(lambda v: "ND" if pd.isna(v) else f"{v:.1f}")
ev["prof_txt"] = ev["depth_km"].map(lambda v: "ND" if pd.isna(v) else f"{v:.1f}")

# Informe de calidad POSTERIOR (mismo código, mismas métricas)
ev_para_informe = ev.assign(pais=ev["pais"].replace(SIN_PAIS, np.nan), continente=ev["continente"].replace("Sin continente (mar)", np.nan))
calidad_despues = informe_calidad(ev_para_informe)
comparativa = pd.DataFrame({"antes": calidad_antes, "despues": calidad_despues})
comparativa.loc["pais_nulo", "despues"] = int((ev["pais"] == SIN_PAIS).sum())
comparativa["comentario"] = ""
comparativa.loc["pais_nulo", "comentario"] = "se reetiquetan como «Sin país asignado» (no se eliminan)"
comparativa.loc["mag_nula", "comentario"] = "se conservan como ND, sin rellenar con 0"
comparativa.loc["prof_negativa", "comentario"] = "se mantienen: foco sobre el nivel del mar (válido)"
comparativa.loc["filas", "comentario"] = "100 % de los eventos conservados"
assert len(ev) == len(eventos_raw), "La limpieza no debe perder eventos"
print(comparativa.to_string())
print("\nEventos por fuente:\n", ev["fuente"].value_counts().to_string())
"""),
    md(r"""
### Resultado de la limpieza
La tabla compara el estado **antes** y **después**. No se pierde ninguna fila: los eventos marítimos pasan a la categoría
explícita *«Sin país asignado»*, las magnitudes ausentes quedan como `ND` y el resto de decisiones están justificadas arriba.

## 5. Datos de cada visualización y KPIs

El dashboard de la sección 6 recalcula todo en el navegador cuando se mueve un filtro. Aquí se ve, **en pandas y paso a paso**,
qué cálculo hay detrás de cada gráfico con los filtros por defecto (periodo completo y **M ≥ 4.0**).

Por qué M ≥ 4.0 por defecto: el histórico 2025 solo contiene eventos M ≥ 4.0, mientras que el flujo *live* trae todas las magnitudes.
Mezclarlos sin filtrar inflaría los recuentos con sismos pequeños recientes. Los eventos sin magnitud (`ND`) **se conservan siempre**.

| Visualización | Dato que la alimenta |
|---|---|
| Mapa | un punto por evento (latitud, longitud, magnitud, profundidad) |
| Línea temporal | nº de eventos por día |
| Ranking de países / zonas | recuento por país (sin el mar) y por celda de 8°×8° (con el mar) |
| Lista de mayores terremotos | los 10 de mayor magnitud |
| Histograma | nº de eventos por tramo de profundidad o de magnitud |
| KPIs | valores del periodo; el último mes completo frente a la media mensual de 2025, o un umbral |
"""),
    code(r"""
# Punto de partida: los eventos que muestra el dashboard por defecto
UMBRAL_CRITICO = 7.0                                         # M 7 = gran terremoto (referencia del KPI de magnitud máxima)
BASE_2025 = ev[ev["fuente"] == "Histórico 2025"]             # año completo: es la referencia para comparar
d = ev[(ev["mag"] >= 4.0) | ev["mag"].isna()]                # M >= 4.0 (y los ND, que no se descartan)
pd.set_option("display.width", 200)
print(f"Eventos en el dashboard: {len(d):,} de {len(ev):,} · histórico 2025: {len(BASE_2025):,}")
"""),
    code(r"""
# MAPA: un punto por evento (color = profundidad, tamaño = magnitud); no hace falta agregar nada
mapa = d[["lat", "lon", "mag", "rango_profundidad", "place"]]
print(f"Mapa: {len(mapa):,} puntos")
print(mapa.head(3).to_string())

# LÍNEA TEMPORAL: eventos por día.
# Los días sin datos (el hueco entre el histórico y el live) no aparecen: en el gráfico son un hueco, nunca un 0.
por_dia = d.groupby(d["event_time"].dt.date).size().rename("eventos")
print(f"Línea temporal: {len(por_dia)} días con datos · media {por_dia.mean():.0f} eventos/día · pico {por_dia.idxmax()} ({por_dia.max()})")
"""),
    code(r"""
# RANKING DE PAÍSES: solo eventos con país asignado
por_pais = d[d["pais"] != SIN_PAIS]["pais"].value_counts().head(5).rename("eventos")
print(f"Ranking de países (no cuenta los {(d['pais'] == SIN_PAIS).sum():,} eventos en el mar):")
print(por_pais.to_string())

# RANKING DE ZONAS: celdas de 8°x8°. SÍ incluye el mar, que es donde ocurre la mayor parte de la sismicidad
por_zona = d.groupby("celda").size().nlargest(5).rename("eventos").to_frame()
por_zona["region"] = ZLAB.reindex(por_zona.index).values      # nombre más frecuente en el campo `place`
print("Ranking de zonas:")
print(por_zona.to_string())
"""),
    code(r"""
# LISTA DE MAYORES TERREMOTOS
mayores = d.nlargest(10, "mag")[["event_time", "mag", "depth_km", "pais", "place"]]
print("Los 3 mayores:")
print(mayores.head(3).to_string(index=False))

# HISTOGRAMAS: nº de eventos por tramo (la división entera agrupa cada valor en su tramo)
hist_prof = (d["depth_km"] // 25 * 25).value_counts().sort_index().rename("eventos")     # tramos de 25 km
hist_mag = (d["mag"] // 0.5 * 0.5).value_counts().sort_index().rename("eventos")         # tramos de 0,5
print(f"Profundidad: el tramo más frecuente es {hist_prof.idxmax():.0f}–{hist_prof.idxmax() + 25:.0f} km ({hist_prof.max():,} eventos)")
print(f"Magnitud: el tramo más frecuente es M {hist_mag.idxmax():.1f}–{hist_mag.idxmax() + 0.5:.1f} ({hist_mag.max():,} eventos)")
"""),
    code(r"""
# KPIs: cada valor lleva SU referencia; sin referencia un número no se puede interpretar.
# Comparar todo el periodo (casi todo 2025) con la media de 2025 daría siempre 0 %, así que
# se compara el ÚLTIMO MES COMPLETO con la media mensual de 2025.
con_mag = d[d["mag"].notna()]
dias_por_mes = con_mag.groupby(con_mag["event_time"].dt.strftime("%Y-%m"))["event_time"].agg(lambda t: t.dt.day.nunique())
completos = [m for m, n in dias_por_mes.items() if n == pd.Period(m).days_in_month]    # meses con datos todos sus días
MES_REF = max(completos)
del_mes = con_mag[con_mag["event_time"].dt.strftime("%Y-%m") == MES_REF]

media_mensual = len(BASE_2025) / 12
n_m6 = int((d["mag"] >= 6).sum())
mes_m6 = int((del_mes["mag"] >= 6).sum())
media_m6 = int((BASE_2025["mag"] >= 6).sum()) / 12
mayor = d.loc[d["mag"].idxmax()]
prof_ref = BASE_2025["depth_km"].median()

kpis = pd.DataFrame([
    ("Eventos en el periodo", f"{len(d):,}", f"{MES_REF}: {len(del_mes):,} · media mensual 2025: {media_mensual:,.0f}",
     f"{len(del_mes) / media_mensual - 1:+.1%}"),
    ("Magnitud máxima", f"M {mayor['mag']:.1f}", f"umbral crítico M {UMBRAL_CRITICO:.1f}",
     "alcanza el umbral" if mayor["mag"] >= UMBRAL_CRITICO else "por debajo"),
    ("Eventos M >= 6.0", f"{n_m6:,}", f"{MES_REF}: {mes_m6} · media mensual 2025: {media_m6:.1f}",
     f"{mes_m6 / media_m6 - 1:+.1%}"),
    ("Profundidad mediana", f"{d['depth_km'].median():.1f} km",
     f"{MES_REF}: {del_mes['depth_km'].median():.1f} km · mediana 2025: {prof_ref:.1f} km",
     f"{del_mes['depth_km'].median() - prof_ref:+.1f} km"),
], columns=["KPI", "valor", "referencia", "diferencia"])
print(f"Último mes completo con datos: {MES_REF}")
print(kpis.to_string(index=False))
"""),
    md(r"""
## 6. Cuadro de mando: la misma web de Netlify, dentro del cuaderno

Para no mantener **dos implementaciones** del cuadro de mando, esta celda toma la plantilla `dashboard/index.html` (la que
se publica en Netlify) y le incrusta los datos de este cuaderno. El resultado se muestra aquí mismo en un `iframe` y también se guarda como `cuadro_mando_instantanea.html`
(se abre en cualquier navegador sin servidor). Es **idéntico** a la web: mismos filtros, KPIs, pestañas y tooltips.

**Qué se puede hacer en él**
- **Filtros** (periodo, magnitud con presets, clase de profundidad y país o zona): actualizan **todo** a la vez, incluidos KPIs y frase resumen.
- **Clic en una barra** del ranking: filtra todo por ese país o por esa zona de 8°×8° (la pestaña *Zonas* incluye el mar). Otro clic lo quita.
- **Clic en un terremoto** de la lista: se marca y etiqueta en el mapa.
- **Línea temporal** por día, semana o mes, con M ≥ 5 y M ≥ 7 destacados; **histograma** de profundidad o de magnitud; botón ⓘ con fuentes y límites.
"""),
    code(r"""
import json
from datetime import datetime, timezone
from pathlib import Path

plantilla = next((c / "dashboard" / "index.html" for c in (Path.cwd(), Path.cwd().parent) if (c / "dashboard" / "index.html").exists()), None)
if plantilla is None:
    raise FileNotFoundError("No se encuentra dashboard/index.html: ejecuta el cuaderno dentro del repositorio")

e = ev.sort_values("time_ms")
paises_idx = sorted(e["pais"].unique(), key=lambda p: (p != SIN_PAIS, p))
fuentes_idx = ["Histórico 2025", "Live (reciente)"]
nulo = lambda serie, nd: [None if pd.isna(v) else round(float(v), nd) for v in serie]   # NaN -> null (ND, nunca 0)
datos = {
    "generado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    "fuentes": fuentes_idx, "paises": paises_idx,
    "t": e["time_ms"].astype("int64").tolist(),
    "mag": nulo(e["mag"], 2), "prof": nulo(e["depth_km"], 1),
    "lat": e["lat"].astype(float).round(3).tolist(), "lon": e["lon"].astype(float).round(3).tolist(),
    "pais": e["pais"].map({p: i for i, p in enumerate(paises_idx)}).tolist(),
    "fuente": e["fuente"].map({f: i for i, f in enumerate(fuentes_idx)}).fillna(-1).astype(int).tolist(),
    "lugar": e["place"].tolist(),
}
MARCA = "<script>" + chr(10) + chr(34) + "use strict" + chr(34)    # inicio del script principal de la plantilla
incrustado = "<script>window.DATOS=" + json.dumps(datos, ensure_ascii=False, separators=(",", ":")).replace("</", "<" + chr(92) + "/") + ";</script>" + chr(10)
html = plantilla.read_text(encoding="utf-8")
assert MARCA in html, "La plantilla cambió: no se encuentra el script principal"
html = html.replace(MARCA, incrustado + MARCA, 1)
destino = Path("cuadro_mando_instantanea.html")
destino.write_text(html, encoding="utf-8")
print(f"Instantánea guardada en {destino.name} ({destino.stat().st_size / 1024:.0f} KB) · {len(e):,} eventos incrustados")

import uuid
from IPython.display import display

# El HTML se carga en el iframe desde una URL blob: (un srcdoc rompe MapLibre: el mapa y los puntos no cargan).
# Se envía como HTML crudo (raw=True) para que IPython no avise de «usar IFrame», que no admite contenido incrustado.
marco = "cm_" + uuid.uuid4().hex[:8]
# MapLibre, dentro de un blob:, lee la dirección de la página que lo contiene; si el HTML exportado se abre con doble clic
# (file://) el navegador lo bloquea y el mapa no carga. Se le da una dirección vacía para que no tenga que leerla.
arreglo = "<script>if(location.protocol==='blob:'){window.parent={location:{href:''}};}</script>"
assert "<head>" in html, "La plantilla cambió: no se encuentra <head>"
contenido_js = json.dumps(html.replace("<head>", "<head>" + arreglo, 1)).replace("</", "<" + chr(92) + "/")   # evita cerrar el <script> antes de tiempo
display({"text/html": (
    f'<iframe id="{marco}" style="width:100%;height:860px;border:1px solid #e2e8f0;border-radius:6px" title="Cuadro de mando"></iframe>'
    f'<script>(function(){{var h={contenido_js};document.getElementById("{marco}").src=URL.createObjectURL(new Blob([h],{{type:"text/html"}}));}})();</script>'
)}, raw=True)
"""),
    md(r"""
## 7. Evidencias numéricas de las conclusiones

Cifras calculadas sobre el **histórico 2025** (independientes de los filtros del panel) en las que se apoyan las conclusiones.
"""),
    code(r"""
h = ev[ev["fuente"] == "Histórico 2025"]
n = len(h)
mensual = h.groupby("mes").size()
jul = h[h["mes"] == "2025-07"]
resto_m5 = h[h["mes"] != "2025-07"].groupby("mes").apply(lambda g: int((g["mag"] >= 5).sum()), include_groups=False).mean()

evid = {
    "Eventos 2025 (M ≥ 4.0)": n,
    "% superficiales (<70 km)": round((h["depth_km"] < 70).mean() * 100, 1),
    "% superficiales entre M ≥ 6": round((h[h["mag"] >= 6]["depth_km"] < 70).mean() * 100, 1),
    "% profundos (>300 km)": round((h["depth_km"] > 300).mean() * 100, 1),
    "% «Sin país asignado»": round((h["pais"] == SIN_PAIS).mean() * 100, 1),
    "% sin país entre M ≥ 5": round((h[h["mag"] >= 5]["pais"] == SIN_PAIS).mean() * 100, 1),
    "% sin país entre M ≥ 6": round((h[h["mag"] >= 6]["pais"] == SIN_PAIS).mean() * 100, 1),
    "% del total en los 5 países con más eventos": round(h[h["pais"] != SIN_PAIS]["pais"].value_counts().head(5).sum() / n * 100, 1),
    "Media mensual de eventos": round(mensual.mean()),
    "Mes pico": f"{mensual.idxmax()} ({mensual.max():,} eventos, {(mensual.max() / mensual.mean() - 1) * 100:+.0f}% sobre la media)",
    "Julio: eventos M ≥ 5 (resto de meses, media)": f"{int((jul['mag'] >= 5).sum())} ({resto_m5:.0f})",
    "Julio: eventos con 'Russia' en el lugar": int(jul["place"].str.contains("Russia", case=False).sum()),
    "Eventos M ≥ 4 / 5 / 6 / 7": " / ".join(f"{int((h['mag'] >= u).sum()):,}" for u in (4, 5, 6, 7)),
}
print(pd.Series(evid).to_string())
print("\nCinco mayores terremotos de 2025:")
print(h.nlargest(5, "mag")[["fecha_txt", "mag", "depth_km", "place"]].to_string(index=False))
"""),
    md(CONCLUSIONES),
    md(r"""
## 9. Reproducibilidad
- Ejecutar de arriba abajo con **Kernel → Restart & Run All**. Solo se necesita `SUPABASE_DB_URL` en el `.env` de la raíz.
- Dependencias: `pip install -r notebooks/requirements.txt` (la celda 0 instala las que falten).
- Los datos se refrescan con `python scripts/sincronizar_supabase.py` (copia de PostgreSQL local → Supabase).
- Este cuaderno se genera con `python scripts/_generar_notebook.py`.
"""),
]

nb = {
    "nbformat": 4,
    "nbformat_minor": 5,
    "metadata": {
        "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
        "language_info": {"name": "python", "pygments_lexer": "ipython3"},
    },
    "cells": cells,
}

ruta = Path(__file__).resolve().parents[1] / "notebooks" / "cuadro_mando.ipynb"
ruta.parent.mkdir(parents=True, exist_ok=True)
ruta.write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")
print(ruta, len(cells), "celdas")
