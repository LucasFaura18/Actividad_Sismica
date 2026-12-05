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

## Cómo leerlo (patrón en Z)
1. **Arriba:** 4 KPIs, cada uno comparado con una referencia (media de 2025 o un umbral crítico).
2. **Centro:** mapa interactivo (dónde) y línea temporal (cuándo).
3. **Abajo:** países/zonas con más sismos y distribución de magnitud y profundidad.

Todos los filtros (periodo, magnitud, país/zona) actualizan **todo** el cuadro de mando.

## Decisiones de diseño
- **Color con significado:** rojo = superficial (<70 km, más dañino), ámbar = intermedia, azul = profunda;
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

MODULOS = {"plotly": "plotly", "sqlalchemy": "sqlalchemy", "psycopg2-binary": "psycopg2", "pandas": "pandas",
           "numpy": "numpy", "ipywidgets": "ipywidgets", "python-dotenv": "dotenv", "nbformat": "nbformat", "anywidget": "anywidget"}
faltan = [paquete for paquete, modulo in MODULOS.items() if importlib.util.find_spec(modulo) is None]
if faltan:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", *faltan])
    print("Instalado:", faltan, "· si algún import falla, reinicia el kernel")

import plotly
assert tuple(int(x) for x in plotly.__version__.split(".")[:2]) >= (5, 24), "Se necesita plotly >= 5.24 para el mapa"
print("Entorno listo · plotly", plotly.__version__)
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
- Las coordenadas son columnas nativas (`lon`, `lat`) de `eventos_actuales`. El JSON original solo se conserva para los
  eventos en **cuarentena**, y de ahí sí se extraen las coordenadas directamente en SQL (operadores `JSONB`).
- La conexión se **cierra siempre** (`engine.dispose()`) al terminar.
"""),
    code(r"""
import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text

SQL_EVENTOS = '''
SELECT e.id, e.time_ms, e.updated_ms, e.ingested_at_ms,
       e.mag, e.mag_type, e.place, e.lon, e.lat, e.depth_km,
       e.mode, e.country_id,
       p.country_name AS pais, p.continent AS continente
FROM eventos_actuales e
LEFT JOIN dim_pais p ON p.country_id = e.country_id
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
### Coordenadas extraídas del JSONB (verificación cruzada)

`eventos_raw` conserva el **GeoJSON original** del flujo live (retención de 7 días). Las coordenadas se extraen **directamente en SQL**
con los operadores `->` / `->>` de JSONB y se contrastan con las columnas ya normalizadas (dimensión de **Exactitud**).
El `LEFT JOIN` parte de `eventos_actuales`, así que se conserva el 100 % de los eventos aunque no tengan JSON (el histórico 2025
se cargó desde ficheros GeoJSON locales y no guarda el payload).
"""),
    code(r"""
SQL_COORD_JSON = '''
SELECT e.id, e.lon, e.lat, e.depth_km,
       (r.payload -> 'geometry' -> 'coordinates' ->> 0)::float AS lon_json,
       (r.payload -> 'geometry' -> 'coordinates' ->> 1)::float AS lat_json,
       (r.payload -> 'geometry' -> 'coordinates' ->> 2)::float AS prof_json
FROM eventos_actuales e
LEFT JOIN eventos_raw r ON r.id = e.id AND r.updated_ms = e.updated_ms
'''
engine = create_engine(DB_URL, pool_pre_ping=True)
try:
    with engine.connect() as conn:
        coord = pd.read_sql_query(text(SQL_COORD_JSON), conn)
except Exception as exc:
    raise RuntimeError(f"No se pudo leer eventos_raw: {exc}") from exc
finally:
    engine.dispose()

assert len(coord) == total_bd, "El LEFT JOIN con eventos_raw no debe alterar el nº de eventos"
con_json = coord.dropna(subset=["lon_json", "lat_json"])
dif = pd.DataFrame({"lon": (con_json["lon"] - con_json["lon_json"]).abs(), "lat": (con_json["lat"] - con_json["lat_json"]).abs(),
                    "profundidad": (con_json["depth_km"] - con_json["prof_json"]).abs()}).max()
print(f"Eventos con JSON original: {len(con_json):,} de {len(coord):,} ({len(con_json) / len(coord):.1%}; el resto es histórico 2025 sin payload)")
print("Diferencia máxima columna vs JSONB (grados / km):")
print(dif.round(6).to_string())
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

## 5. Preparación del cuadro de mando

Antes de dibujar cada gráfico se construye un **DataFrame agregado específico** (serie temporal, ranking de países,
histogramas, referencia 2025 para los KPIs). Las funciones son puras (reciben el filtro y devuelven datos), de modo que
cualquier cambio de filtro recalcula todo.
"""),
    code(r"""
import plotly.graph_objects as go
from plotly.subplots import make_subplots

# Paleta con significado (5 colores): riesgo por profundidad + neutros
COL_SUP, COL_INT, COL_PRO = "#d7301f", "#f0a030", "#2b6cb0"
COL_NEUTRO, COL_GRIS = "#4a5568", "#a0aec0"
COLOR_PROF = {ORDEN_PROF[0]: COL_SUP, ORDEN_PROF[1]: COL_INT, ORDEN_PROF[2]: COL_PRO, "ND": COL_GRIS}
UMBRAL_CRITICO_MAG = 7.0
CLASES_PROF = ORDEN_PROF[:3]   # clases de profundidad con filtro (ND siempre se conserva)
FONT = dict(family="Arial, sans-serif", size=12, color="#2d3748")

BASE_2025 = ev[ev["fuente"] == "Histórico 2025"]
DIAS_2025 = 365


def filtrar(desde, hasta, mag_min: float, mag_max: float, incluir_nd: bool, zona: str, celda: str | None = None, clases: list[str] | None = None) -> pd.DataFrame:
    # Aplica los filtros del panel (periodo, magnitud, país/zona y celda geográfica). Usa SIEMPRE ambas fuentes.
    d = ev[(ev["event_time"].dt.date >= desde) & (ev["event_time"].dt.date <= hasta)]
    d = d[d["mag"].between(mag_min, mag_max) | (d["mag"].isna() & incluir_nd)]
    if zona != "Todas":
        d = d[d["pais"] == zona]
    if celda is not None:
        d = d[d["celda"] == celda]
    if clases is not None:   # clases de profundidad activas; los eventos sin profundidad (ND) nunca se descartan
        d = d[d["rango_profundidad"].isin(clases) | (d["rango_profundidad"] == "ND")]
    return d


def referencia_2025(mag_min: float, mag_max: float, incluir_nd: bool, zona: str, celda: str | None = None, clases: list[str] | None = None) -> pd.DataFrame:
    # Eventos de 2025 con los MISMOS filtros de magnitud, zona y celda: base justa para comparar un periodo.
    b = BASE_2025
    b = b[b["mag"].between(mag_min, mag_max) | (b["mag"].isna() & incluir_nd)]
    if zona != "Todas":
        b = b[b["pais"] == zona]
    if celda is not None:
        b = b[b["celda"] == celda]
    if clases is not None:
        b = b[b["rango_profundidad"].isin(clases) | (b["rango_profundidad"] == "ND")]
    return b


def rango_fechas():
    # Periodo completo disponible (todas las fuentes), para precargar los filtros de fecha.
    return ev["event_time"].min().date(), ev["event_time"].max().date()


# Cobertura temporal de cada fuente: fuera de ella NO hay medición (no es «cero eventos»)
COBERTURA = [(g.min().tz_convert(None).normalize(), g.max().tz_convert(None).normalize() + pd.Timedelta(days=1))
             for _, g in ev.groupby("fuente")["event_time"]]


def dias_cubiertos(desde, hasta) -> float:
    # Días del periodo en los que realmente hay datos (suma de la cobertura de cada fuente dentro del periodo).
    a, b = pd.Timestamp(desde), pd.Timestamp(hasta) + pd.Timedelta(days=1)
    total = sum(max((min(b, c1) - max(a, c0)).total_seconds(), 0) / 86400 for c0, c1 in COBERTURA)
    return max(total, 1.0)


def fmt_esp(v: float) -> str:
    # Valores esperados: sin decimales cuando son cifras grandes (más legible).
    return f"{v:,.0f}" if v >= 100 else f"{v:,.1f}"


def delta_txt(actual: float, esperado: float, unidad: str = "") -> tuple[str, str]:
    # Texto de contexto comparando con la referencia; devuelve (texto, color).
    if not esperado or np.isnan(esperado):
        return "sin referencia en 2025 con estos filtros", COL_GRIS
    pct = (actual - esperado) / esperado * 100
    if abs(pct) < 1:
        return f"● en la media 2025 ({fmt_esp(esperado)}{unidad})", COL_NEUTRO
    flecha = "▲" if pct > 0 else "▼"
    color = COL_SUP if pct > 10 else (COL_PRO if pct < -10 else COL_NEUTRO)
    return f"{flecha} {pct:+.0f}% vs. media 2025 ({fmt_esp(esperado)}{unidad} esperados)", color


def calcular_kpis(d: pd.DataFrame, ref: pd.DataFrame, dias: int) -> list[dict]:
    # KPIs del periodo, cada uno con su contexto (media 2025 o umbral crítico).
    tasa = len(ref) / DIAS_2025            # eventos/día en 2025 con los mismos filtros
    n = len(d)
    # El histórico 2025 solo contiene M >= 4.0: para comparar de forma justa se usan solo los eventos M >= 4.0 del periodo
    d4 = d[d["mag"] >= 4.0]
    esperado_n = tasa * dias
    t_n, c_n = delta_txt(len(d4), esperado_n)
    if len(d4) != n:
        t_n += f"<br><span style='color:{COL_GRIS}'>comparación con los {len(d4):,} eventos M ≥ 4.0</span>"

    mag_ok = d.dropna(subset=["mag"])
    if len(mag_ok):
        fila = mag_ok.loc[mag_ok["mag"].idxmax()]
        mag_max, lugar = f"M {fila['mag']:.1f}", f"{fila['place']} · {fila['fecha_txt'][:10]}"
        cm = COL_SUP if fila["mag"] >= UMBRAL_CRITICO_MAG else COL_NEUTRO
        t_m = (f"{'alcanza' if fila['mag'] >= UMBRAL_CRITICO_MAG else 'por debajo del'} umbral crítico M{UMBRAL_CRITICO_MAG:.1f}"
               f"<br><span style='color:{COL_GRIS}'>{lugar}</span>")
    else:
        mag_max, t_m, cm = "ND", "sin magnitudes en el filtro", COL_GRIS

    m6 = int((d["mag"] >= 6).sum())
    esperado_m6 = float((ref["mag"] >= 6).sum()) / DIAS_2025 * dias
    t_6, c_6 = delta_txt(m6, esperado_m6)

    # Mediana (no media): la distribución es muy asimétrica y unos pocos focos profundos arrastran la media
    prof = d["depth_km"].dropna()
    prof_med = float(prof.median()) if len(prof) else float("nan")
    prof_comp = float(d4["depth_km"].dropna().median()) if d4["depth_km"].notna().any() else float("nan")
    prof_ref = float(ref["depth_km"].dropna().median()) if ref["depth_km"].notna().any() else float("nan")
    if np.isnan(prof_med):
        t_p, c_p, v_p = "sin profundidades en el filtro", COL_GRIS, "ND"
    else:
        dif = prof_comp - prof_ref if not (np.isnan(prof_ref) or np.isnan(prof_comp)) else float("nan")
        v_p = f"{prof_med:.1f} km"
        t_p = ("sin referencia en 2025" if np.isnan(dif)
               else f"● en la mediana 2025 ({prof_ref:.1f} km)" if abs(dif) < 0.5
               else f"{'▲' if dif > 0 else '▼'} {dif:+.1f} km vs. mediana 2025 ({prof_ref:.1f} km"
                    + (", ambas M ≥ 4.0)" if len(d4) != n else ")"))
        c_p = COL_NEUTRO

    return [
        {"titulo": "Eventos en el periodo", "valor": f"{n:,}", "ctx": t_n, "color": c_n},
        {"titulo": "Magnitud máxima", "valor": mag_max, "ctx": t_m, "color": cm},
        {"titulo": "Eventos M ≥ 6.0", "valor": f"{m6:,}", "ctx": t_6, "color": c_6},
        {"titulo": "Profundidad mediana", "valor": v_p, "ctx": t_p, "color": c_p},
    ]


def html_kpis(kpis: list[dict]) -> str:
    # Tarjetas KPI sin fondos pesados ni bordes: solo una línea fina superior.
    tarjetas = "".join(
        f"<div style='flex:1;min-width:210px;padding:6px 14px;border-top:3px solid {k['color']}'>"
        f"<div style='font:600 12px Arial;color:#718096;text-transform:uppercase;letter-spacing:.04em'>{k['titulo']}</div>"
        f"<div style='font:700 34px Arial;color:#1a202c;margin:2px 0'>{k['valor']}</div>"
        f"<div style='font:12px Arial;color:{k['color']}'>{k['ctx']}</div></div>"
        for k in kpis
    )
    return f"<div style='display:flex;flex-wrap:wrap;gap:18px;margin:6px 0 14px'>{tarjetas}</div>"


def fila_mayor(g: pd.DataFrame) -> pd.Series:
    # Evento de mayor magnitud de un grupo (para los tooltips agregados).
    g = g.dropna(subset=["mag"])
    return g.loc[g["mag"].idxmax()] if len(g) else pd.Series({"mag_txt": "ND", "place": "—", "fecha_txt": "—", "prof_txt": "ND"})


GRANULARIDAD = {"Día": ("D", "D", "día"), "Semana": ("W", "W-MON", "semana"), "Mes": ("M", "MS", "mes")}


def df_serie_temporal(d: pd.DataFrame, gran: str = "Día") -> tuple[pd.DataFrame, str]:
    # Eventos por día/semana/mes (n), de ellos M>=5 (n5) y M>=7 (n7), con el mayor evento de cada tramo.
    # Los tramos fuera de la cobertura de las fuentes quedan en NaN (hueco), NO en cero.
    per, freq, etiqueta = GRANULARIDAD[gran]
    x = d.assign(per=d["event_time"].dt.tz_convert(None).dt.to_period(per).dt.start_time)
    n = x.groupby("per").size().rename("n")
    out = pd.DataFrame(index=pd.date_range(n.index.min(), n.index.max(), freq=freq)).join(n)
    out["n5"] = x[x["mag"] >= 5].groupby("per").size()
    out["n7"] = x[x["mag"] >= 7].groupby("per").size()
    out = out.fillna(0)
    fin = out.index + (pd.offsets.MonthBegin(1) if gran == "Mes" else pd.Timedelta(days=7 if gran == "Semana" else 1))
    cubierto = np.zeros(len(out), dtype=bool)
    for c0, c1 in COBERTURA:
        cubierto |= np.asarray((fin > c0) & (out.index < c1))
    out.loc[~cubierto, ["n", "n5", "n7"]] = np.nan
    mayores = x.groupby("per").apply(fila_mayor, include_groups=False)
    out = out.join(mayores[["mag_txt", "place", "prof_txt"]])
    g7 = x[x["mag"] >= 7]
    if len(g7):
        out = out.join(g7.groupby("per").apply(fila_mayor, include_groups=False)[["mag_txt", "place", "fecha_txt"]].add_suffix("_7"))
    out[["mag_txt", "place", "prof_txt"]] = out[["mag_txt", "place", "prof_txt"]].fillna("—")
    return out, etiqueta


def df_ranking_paises(d: pd.DataFrame, top: int = 10) -> pd.DataFrame:
    # Top de países/zonas por nº de eventos, con su mayor sismo.
    r = d.groupby("pais").size().rename("n").to_frame()
    mayores = d.groupby("pais").apply(fila_mayor, include_groups=False)
    r = r.join(mayores[["mag_txt", "place", "fecha_txt", "prof_txt"]])
    return r.sort_values("n", ascending=False).head(top).sort_values("n", ascending=True)


def df_ranking_zonas(d: pd.DataFrame, top: int = 10) -> pd.DataFrame:
    # Top de celdas de 8°x8° (INCLUYE el mar) con su región más frecuente, centro y mayor sismo.
    r = d.groupby("celda").size().rename("n").to_frame()
    r = r.join(d.groupby("celda").apply(fila_mayor, include_groups=False)[["mag_txt", "place", "fecha_txt", "prof_txt"]])
    r = r.sort_values("n", ascending=False).head(top)
    ij = r.index.to_series().str.split(",", expand=True).astype(int)
    lat, lon = ij[0] * PASO_CELDA - 90 + PASO_CELDA / 2, ij[1] * PASO_CELDA - 180 + PASO_CELDA / 2
    r["coord"] = [f"{abs(a):.0f}°{'S' if a < 0 else 'N'} {abs(b):.0f}°{'O' if b < 0 else 'E'}" for a, b in zip(lat, lon)]
    r["region"] = ZLAB.reindex(r.index).values
    rep = r["region"].duplicated(keep=False)           # nombres repetidos se desambiguan con las coordenadas
    r["etiqueta"] = np.where(rep, r["region"] + " (" + r["coord"] + ")", r["region"])
    return r.sort_values("n", ascending=True)


def df_histograma(d: pd.DataFrame, col: str, borde_min: float, borde_max: float, paso: float) -> pd.DataFrame:
    # Histograma precalculado (conteo por tramo) con el mayor evento de cada tramo para el tooltip.
    x = d.dropna(subset=[col]).copy()
    bordes = np.arange(borde_min, borde_max + paso, paso)
    x["tramo"] = pd.cut(x[col], bins=bordes, right=False, include_lowest=True)
    g = x.groupby("tramo", observed=False).size().rename("n").to_frame()
    mayores = x.groupby("tramo", observed=True).apply(fila_mayor, include_groups=False)
    g = g.join(mayores[["mag_txt", "place", "fecha_txt", "prof_txt"]])
    g["inicio"] = [i.left for i in g.index]
    g["centro"] = g["inicio"] + paso / 2
    return g.fillna({"mag_txt": "—", "place": "—", "fecha_txt": "—", "prof_txt": "—"})
"""),
    md(r"""
### DataFrames agregados que alimentan cada visualización

Con los filtros por defecto (periodo completo, **M ≥ 4.0**) estos son los datos que recibe cada gráfico. Los eventos
de magnitud menor que 4 solo existen en el flujo *live*; el filtro por defecto evita que inflen los recuentos al compararlos con el histórico.
"""),
    code(r"""
d_ej = filtrar(*rango_fechas(), 4.0, 10.0, True, "Todas")
serie_ej, _ = df_serie_temporal(d_ej, "Mes")
pd.set_option("display.width", 200)
print(f"Eventos tras el filtro por defecto: {len(d_ej):,} de {len(ev):,}\n")
print("① Serie temporal mensual (n = eventos, n5 = M≥5, n7 = M≥7):")
print(serie_ej[["n", "n5", "n7", "mag_txt", "place"]].head(6).to_string())
print("\n② Ranking de países (sin el mar):")
print(df_ranking_paises(d_ej[d_ej["pais"] != SIN_PAIS], 5)[["n", "mag_txt", "place"]].to_string())
print("\n③ Ranking de zonas de 8°×8° (incluye el mar):")
print(df_ranking_zonas(d_ej, 5)[["n", "etiqueta", "coord", "mag_txt"]].to_string())
print("\n④ Histograma de profundidad (tramos de 25 km, primeros 5):")
print(df_histograma(d_ej, "depth_km", 0, 725, 25)[["inicio", "n", "mag_txt"]].head(5).to_string())
print("\n⑤ Los 10 mayores terremotos:")
print(d_ej.dropna(subset=["mag"]).nlargest(10, "mag")[["fecha_txt", "mag", "depth_km", "pais", "place"]].to_string(index=False))
"""),
    md(r"""
## 6. Cuadro de mando: la misma web de Netlify, dentro del cuaderno

Para no mantener **dos implementaciones** del cuadro de mando, esta celda toma la plantilla `dashboard/index.html` (la que
se publica en Netlify) y le incrusta los datos de este cuaderno. El resultado se muestra aquí mismo en un `iframe` y también se guarda como `cuadro_mando_instantanea.html`
(se abre en cualquier navegador sin servidor). Es **idéntico** a la web: mismos filtros, KPIs, pestañas y tooltips. (Más abajo hay una versión alternativa construida con widgets de Python.)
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
print(f"Instantánea guardada en {destino.resolve()} ({destino.stat().st_size / 1024:.0f} KB) · {len(e):,} eventos incrustados")

import uuid
from IPython.display import display

# El HTML se carga en el iframe desde una URL blob: (un srcdoc rompe MapLibre: el mapa y los puntos no cargan).
# Se envía como HTML crudo (raw=True) para que IPython no avise de «usar IFrame», que no admite contenido incrustado.
marco = "cm_" + uuid.uuid4().hex[:8]
contenido_js = json.dumps(html).replace("</", "<" + chr(92) + "/")   # evita cerrar el <script> antes de tiempo
display({"text/html": (
    f'<iframe id="{marco}" style="width:100%;height:860px;border:1px solid #e2e8f0;border-radius:6px" title="Cuadro de mando"></iframe>'
    f'<script>(function(){{var h={contenido_js};document.getElementById("{marco}").src=URL.createObjectURL(new Blob([h],{{type:"text/html"}}));}})();</script>'
)}, raw=True)
"""),
    md(r"""
### 6b. Versión alternativa con widgets de Python

Cinco visualizaciones: **mapa** y **línea temporal** (día / semana / mes) en la zona central; **ranking de países o de zonas**, **lista de los 10 mayores
terremotos** e **histograma de profundidad** en la zona derecha. No hay selector de fuente: se usan siempre el histórico 2025 **y** el flujo live. Pasa el cursor sobre cualquier elemento para ver el detalle
(lugar, fecha, magnitud y profundidad exacta).

**Interacción además de los filtros:**
- **Clic en una barra del ranking** → todo el cuadro de mando se filtra a ese país (otro clic sobre él lo quita).
- **Clic en un terremoto de la lista** → se marca y etiqueta en el mapa, que se centra en él (otro clic lo quita).

- **Pestaña «Zonas»** → ranking por celdas de 8°×8° que **sí incluye el mar**; un clic filtra todo por esa celda (otro clic, o el botón «Quitar zona», la libera).

El ranking de **países** solo cuenta eventos con país asignado; los eventos en el mar («Sin país asignado») no se eliminan,
simplemente se ven en la pestaña de zonas (el subtítulo indica cuántos son). Por defecto **M ≥ 4.0**: el histórico solo contiene M ≥ 4.0 y el
*live* trae todas las magnitudes; baja el deslizador para ver los eventos pequeños recientes.
"""),
    code(r"""
import logging
import traceback
import ipywidgets as widgets
from IPython.display import HTML, Markdown, clear_output, display

log = logging.getLogger("cuadro_mando")
CONFIG_PLOTLY = {"responsive": True, "displaylogo": False}
COLOR_BOTON = {ORDEN_PROF[0]: "#fbd5d0", ORDEN_PROF[1]: "#fde8c4", ORDEN_PROF[2]: "#cfe0f1", "ND": "#edf2f7"}


def figura_mapa(d: pd.DataFrame, sel: pd.Series | None = None) -> go.Figure:
    # Mapa interactivo: color = profundidad (riesgo), tamaño = magnitud. Si hay terremoto seleccionado se enmarca y etiqueta.
    fig = go.Figure()
    if sel is not None:   # halo oscuro bajo los puntos normales: el punto queda "enmarcado"
        tam_sel = float(np.clip((np.nan_to_num(sel["mag"], nan=3.0) - 2.5) * 3.2 + 3, 3, 32)) + 18
        fig.add_trace(go.Scattermap(
            lat=[sel["lat"]], lon=[sel["lon"]], mode="markers+text", showlegend=False, hoverinfo="skip",
            marker=dict(size=tam_sel, color="#1a202c", opacity=0.9),
            text=[f"M {sel['mag_txt']} · {sel['place']}"], textposition="top center", textfont=dict(size=12, color="#1a202c"),
        ))
    x = d.dropna(subset=["lat", "lon"])
    for clase in ORDEN_PROF:
        s = x[x["rango_profundidad"] == clase]
        if s.empty:
            continue
        tam = np.clip((s["mag"].fillna(3.0) - 2.5) * 3.2 + 3, 3, 32)
        fig.add_trace(go.Scattermap(
            lat=s["lat"], lon=s["lon"], mode="markers", name=clase,
            marker=dict(size=tam, color=COLOR_PROF[clase], opacity=0.65),
            customdata=np.stack([s["place"], s["fecha_txt"], s["mag_txt"], s["prof_txt"], s["pais"]], axis=-1),
            hovertemplate=("<b>%{customdata[0]}</b><br>%{customdata[1]}<br>Magnitud: M %{customdata[2]}"
                           "<br>Profundidad: %{customdata[3]} km<br>%{customdata[4]}<extra></extra>"),
        ))
    if len(x):
        lat_span, lon_span = x["lat"].max() - x["lat"].min(), x["lon"].max() - x["lon"].min()
        zoom = float(np.clip(np.log2(360 / max(lon_span, lat_span * 1.8, 4)) + 0.4, 0.9, 7))
        centro = dict(lat=float(x["lat"].median()) if zoom > 2 else 15, lon=float(x["lon"].median()) if zoom > 2 else 0)
    else:
        zoom, centro = 1, dict(lat=15, lon=0)
    if sel is not None:
        centro, zoom = dict(lat=float(sel["lat"]), lon=float(sel["lon"])), max(zoom, 4.5)
    fig.update_layout(
        title=dict(text=f"<b>¿Dónde? El {(d['pais'] == SIN_PAIS).mean() * 100:.0f} % ocurre en el mar</b> · color = profundidad · tamaño = magnitud", x=0.01, font=dict(size=14)),
        map=dict(style="carto-positron", center=centro, zoom=zoom),
        legend=dict(title="Profundidad", x=0.01, y=0.02, yanchor="bottom", bgcolor="rgba(255,255,255,0.8)"),
        margin=dict(l=0, r=0, t=36, b=0), height=500, font=FONT,
    )
    return fig


def figura_linea(d: pd.DataFrame, gran: str = "Día") -> go.Figure:
    # Evolución temporal (líneas, eje Y desde 0): todos los eventos, M>=5 y marcas M>=7; huecos donde no hay medición.
    serie, unidad = df_serie_temporal(d, gran)
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=serie.index, y=serie["n"], mode="lines" if gran == "Día" else "lines+markers", connectgaps=False,
        line=dict(color=COL_NEUTRO, width=2), marker=dict(size=5), name="Todos",
        customdata=np.stack([serie["mag_txt"], serie["place"], serie["prof_txt"]], axis=-1),
        hovertemplate=("%{x|%Y-%m-%d}<br><b>%{y:,} eventos</b><br>Mayor: M %{customdata[0]} · %{customdata[1]}"
                       "<br>Profundidad: %{customdata[2]} km<extra></extra>"),
    ))
    fig.add_trace(go.Scatter(x=serie.index, y=serie["n5"], mode="lines", connectgaps=False, name="M ≥ 5",
                             line=dict(color=COL_INT, width=2),
                             hovertemplate="%{x|%Y-%m-%d}<br><b>%{y:,} eventos M ≥ 5</b><extra></extra>"))
    if "mag_txt_7" in serie:
        s7 = serie[serie["n7"] > 0]
        fig.add_trace(go.Scatter(
            x=s7.index, y=s7["n"], mode="markers", name="M ≥ 7", marker=dict(symbol="diamond", size=11, color=COL_SUP, line=dict(color="white", width=1)),
            customdata=np.stack([s7["mag_txt_7"], s7["place_7"], s7["fecha_txt_7"]], axis=-1),
            hovertemplate="<b>M ≥ 7 · M %{customdata[0]}</b><br>%{customdata[1]}<br>%{customdata[2]}<extra></extra>"))
    pico = serie["n"].idxmax()
    fig.add_annotation(x=pico, y=serie.loc[pico, "n"], text=f"<b>Pico: {serie.loc[pico, 'n']:,.0f}</b>", showarrow=True,
                       arrowcolor=COL_GRIS, ax=0, ay=-28, font=dict(color=COL_SUP))
    media = serie["n"].mean()
    fig.add_hline(y=media, line=dict(color=COL_GRIS, dash="dot"), annotation_text=f"media {media:,.0f}/{unidad}",
                  annotation_position="bottom right", annotation_font_color="#718096")
    fig.update_layout(
        title=dict(text=f"<b>¿Cuándo? Pico {'en ' + pico.strftime('%Y-%m') if gran == 'Mes' else 'el ' + pico.strftime('%Y-%m-%d')}</b> · eventos por {unidad} · ámbar = M ≥ 5 · ◆ = M ≥ 7", x=0.01, font=dict(size=14)),
        yaxis=dict(title="Nº de eventos", rangemode="tozero", gridcolor="#edf2f7"), xaxis=dict(title=None),
        template="plotly_white", margin=dict(l=60, r=20, t=40, b=30), height=280, font=FONT, showlegend=False,
    )
    return fig


def figura_pais(d_rank: pd.DataFrame, zona: str, celda: str | None = None, tab: str = "Países", top: int = 10) -> go.Figure:
    # Ranking en barras ordenadas (eje desde 0). Pestaña Países: solo eventos con país. Pestaña Zonas: celdas 8°x8° incluyendo el mar.
    fig = go.Figure()
    if tab == "Zonas":
        r = df_ranking_zonas(d_rank, top)
        etiquetas, ids, sel = r["etiqueta"], r.index.to_series(), celda
        sub = f"celdas de {PASO_CELDA}° · incluye el mar · clic para filtrar"
        extra = r["coord"]
    else:
        con_pais = d_rank[d_rank["pais"] != SIN_PAIS]
        r = df_ranking_paises(con_pais, top) if len(con_pais) else pd.DataFrame()
        sub = f"sin contar {len(d_rank) - len(con_pais):,} eventos en el mar · clic para filtrar"
        etiquetas, ids, sel = (r.index.to_series(), r.index.to_series(), zona) if len(r) else (None, None, None)
        extra = pd.Series("", index=r.index) if len(r) else None
    if len(r):
        hay_sel = sel in set(ids)
        fig.add_trace(go.Bar(
            x=r["n"], y=etiquetas, orientation="h", text=r["n"].map("{:,}".format), textposition="outside", cliponaxis=False,
            marker_color=["#cbd5e0" if (hay_sel and i != sel) else COL_NEUTRO for i in ids],
            customdata=np.stack([r["mag_txt"], r["place"], r["fecha_txt"], r["prof_txt"], extra, ids], axis=-1),
            hovertemplate=("<b>%{y}</b> %{customdata[4]}: %{x:,} eventos<br>Mayor: M %{customdata[0]} · %{customdata[1]}"
                           "<br>%{customdata[2]} · prof. %{customdata[3]} km<br><i>clic para filtrar</i><extra></extra>"),
        ))
        fig.update_xaxes(range=[0, r["n"].max() * 1.2])
    fig.update_layout(
        title=dict(text=f"<b>{'Zonas' if tab == 'Zonas' else 'Países'} con más sismos</b><br><sup>{sub}</sup>",
                   x=0.01, font=dict(size=14)),
        xaxis=dict(title="Nº de eventos", gridcolor="#edf2f7"), yaxis=dict(automargin=True),
        template="plotly_white", showlegend=False, height=330, font=FONT, margin=dict(l=10, r=40, t=60, b=40),
    )
    return fig


def figura_profundidad(d: pd.DataFrame, modo: str = "Profundidad") -> go.Figure:
    # Histograma de profundidad (color = clase, igual que el mapa) o de magnitud (rojo = umbral crítico M7).
    if modo == "Magnitud":
        mags = d["mag"].dropna()
        hp = df_histograma(d, "mag", np.floor(mags.min() * 2) / 2 if len(mags) else 4.0, (np.ceil(mags.max() * 2) / 2 if len(mags) else 5.0) + 0.5, 0.5)
        paso, colores = 0.5, [COL_SUP if i >= UMBRAL_CRITICO_MAG else COL_NEUTRO for i in hp["inicio"]]
        titulo = f"Magnitud mediana M {mags.median():.1f}" if len(mags) else "Sin magnitudes"
        et_x, et_h = "Magnitud", "Magnitud %{customdata[0]:.1f}–%{customdata[1]:.1f}"
    else:
        hp = df_histograma(d, "depth_km", 0, max(float(d["depth_km"].max()) if d["depth_km"].notna().any() else 100, 100) + 25, 25)
        paso, colores = 25, [COL_SUP if c < 70 else (COL_INT if c < 300 else COL_PRO) for c in hp["centro"]]
        con_prof = d["depth_km"].notna()
        titulo = f"{(d.loc[con_prof, 'depth_km'] < 70).mean() * 100:.0f} % superficiales (<70 km)" if con_prof.any() else "Sin profundidades"
        et_x, et_h = "Profundidad (km)", "Profundidad %{customdata[0]:.0f}–%{customdata[1]:.0f} km"
    fig = go.Figure(go.Bar(
        x=hp["centro"], y=hp["n"], width=paso * 0.96, marker_color=colores,
        customdata=np.stack([hp["inicio"], hp["inicio"] + paso, hp["mag_txt"], hp["place"], hp["fecha_txt"]], axis=-1),
        hovertemplate=(et_h + ": <b>%{y:,} eventos</b><br>Mayor del tramo: M %{customdata[2]} · %{customdata[3]}<br>%{customdata[4]}<extra></extra>"),
    ))
    fig.update_layout(
        title=dict(text=f"<b>{titulo}</b>", x=0.01, font=dict(size=14)),
        xaxis=dict(title=et_x), yaxis=dict(title="Nº de eventos", rangemode="tozero", gridcolor="#edf2f7"),
        template="plotly_white", showlegend=False, height=270, font=FONT, bargap=0.03, margin=dict(l=60, r=20, t=40, b=40),
    )
    return fig


def top_terremotos(d: pd.DataFrame, n: int = 10) -> pd.DataFrame:
    # Los n terremotos de mayor magnitud del filtro (los ND no compiten).
    return d.dropna(subset=["mag"]).sort_values(["mag", "event_time"], ascending=[False, True]).head(n)


def frase_resumen(d: pd.DataFrame, desde, hasta, mag_min: float, mag_max: float) -> str:
    # Una frase que resume el filtro actual (se recalcula con cada filtro).
    mar = (d["pais"] == SIN_PAIS).mean() * 100
    cp = d.dropna(subset=["depth_km"])
    rango = f"M ≥ {mag_min:g}" if mag_max >= 10 else f"M {mag_min:g}–{mag_max:g}"
    txt = f"Entre <b>{desde}</b> y <b>{hasta}</b> hay <b>{len(d):,}</b> eventos ({rango}): el <b>{mar:.0f} %</b> ocurre en el mar"
    if len(cp):
        txt += f" y el <b>{(cp['depth_km'] < 70).mean() * 100:.0f} %</b> son superficiales (&lt;70 km)"
    mm = d.dropna(subset=["mag"])
    if len(mm):
        f = mm.loc[mm["mag"].idxmax()]
        txt += f". El mayor fue <b>M {f['mag']:.1f}</b> en {f['place']} ({f['fecha_txt'][:10]})."
    return txt


PRESETS_MAG = [(-1.0, "Todas"), (4.0, "≥ 4"), (5.0, "≥ 5"), (6.0, "≥ 6"), (7.0, "≥ 7")]


def contadores(desde, hasta, mag_min, mag_max, zona, celda, clases) -> dict:
    # Nº de eventos que dejaría cada opción de filtro manteniendo el resto (para mostrarlo en los botones).
    por_mag = {m: len(filtrar(desde, hasta, m, 10.0, True, zona, celda, clases)) for m, _ in PRESETS_MAG}
    base = filtrar(desde, hasta, mag_min, mag_max, True, zona, celda, None)
    return {"mag": por_mag, "prof": base["rango_profundidad"].value_counts().to_dict()}


def preparar_panel(desde, hasta, mag_min, mag_max, zona, celda=None, tab="Países", clases=None):
    # Calcula los datos de TODO el cuadro de mando para un filtro. Devuelve None si no hay eventos.
    # Los eventos sin magnitud (ND) se incluyen siempre: nunca se descartan ni se rellenan con 0.
    d = filtrar(desde, hasta, mag_min, mag_max, True, zona, celda, clases)
    if d.empty:
        return None
    # El ranking ignora su propio filtro (así conserva el contexto): países ignora «zona», zonas ignora «celda»
    d_rank = (d if celda is None else filtrar(desde, hasta, mag_min, mag_max, True, zona, None, clases)) if tab == "Zonas" \
        else (d if zona == "Todas" else filtrar(desde, hasta, mag_min, mag_max, True, "Todas", celda, clases))
    ref = referencia_2025(mag_min, mag_max, True, zona, celda, clases)
    zona_txt = zona if celda is None else f"{zona} · celda {ZLAB.get(celda, celda)}"
    return {
        "resumen": f"{len(d):,} de {len(ev):,} eventos · {desde} → {hasta} · M {mag_min:.1f}–{mag_max:.1f} · zona: {zona_txt}",
        "frase": frase_resumen(d, desde, hasta, mag_min, mag_max),
        "kpis_html": html_kpis(calcular_kpis(d, ref, dias_cubiertos(desde, hasta))),
        "d": d, "d_rank": d_rank, "top": top_terremotos(d),
    }
"""),
    code(r"""
# ---- Controles (todos actualizan todo el cuadro de mando) ----
ranking_zonas = ev["pais"].value_counts().index.tolist()
zonas = ["Todas", SIN_PAIS] + [p for p in ranking_zonas if p != SIN_PAIS]
estilo = {"description_width": "90px"}

w_desde = widgets.DatePicker(description="Desde", style=estilo, layout=widgets.Layout(width="230px"))
w_hasta = widgets.DatePicker(description="Hasta", style=estilo, layout=widgets.Layout(width="230px"))
w_mag = widgets.FloatRangeSlider(value=[4.0, 10.0], min=-1.0, max=10.0, step=0.1, description="Magnitud", style=estilo,
                                 continuous_update=False, readout_format=".1f", layout=widgets.Layout(width="360px"))
w_zona = widgets.Dropdown(options=zonas, value="Todas", description="País / zona", style=estilo, layout=widgets.Layout(width="300px"))
w_gran = widgets.ToggleButtons(options=["Día", "Semana", "Mes"], value="Día", description="Línea", style={"description_width": "50px", "button_width": "70px"})
w_rank = widgets.ToggleButtons(options=["Países", "Zonas"], value="Países", description="Ranking", style={"description_width": "60px", "button_width": "80px"})
ACERCA_HTML = '''
<b>Fuentes.</b> Histórico 2025: USGS, M ≥ 4.0 de todo el mundo (por meses, deduplicado por id). Live: feed <i>all_day</i> de USGS cada 60 s, todas las magnitudes y solo
«earthquake». Países: <i>paises.geojson</i> (ADM0_A3) cruzado por punto en polígono.<br>
<b>Método.</b> Epicentro sin país → «Sin país asignado» (nunca el país más cercano). Sin magnitud → ND (nunca 0). KPIs comparados con el ritmo medio de 2025 (eventos/365)
para los mismos filtros y solo con M ≥ 4.0. Profundidad resumida con la <b>mediana</b> (distribución asimétrica).<br>
<b>Límites.</b> Entre el histórico y el live no hay medición (hueco, no ceros). Por defecto M ≥ 4.0 para no mezclar sismos pequeños del live con el histórico. Las escalas
de magnitud de USGS (mww, mb, ml…) no son estrictamente comparables. Las zonas son celdas de 8°×8° (aproximadas).
'''

w_presets = [widgets.Button(description=t, layout=widgets.Layout(width="104px")) for _, t in PRESETS_MAG]
w_cls = [widgets.Checkbox(value=True, description=c.split(" ")[0], indent=False, layout=widgets.Layout(width="150px")) for c in CLASES_PROF]
w_hist = widgets.ToggleButtons(options=["Profundidad", "Magnitud"], value="Profundidad", description="Histograma", style={"description_width": "80px", "button_width": "100px"})
lbl_frase = widgets.HTML()
acerca = widgets.Accordion(children=[widgets.HTML(ACERCA_HTML)], selected_index=None)
acerca.set_title(0, "ⓘ Acerca de estos datos: fuentes, método y límites")
w_quitar = widgets.Button(description="Quitar zona", icon="times", layout=widgets.Layout(width="140px", display="none"))
w_reset = widgets.Button(description="Restablecer", icon="refresh", layout=widgets.Layout(width="130px"))

lbl_resumen = widgets.HTML()
kpi_html = widgets.HTML()
out_mapa, out_linea, out_pais, out_prof = (widgets.Output() for _ in range(4))
caja_lista = widgets.VBox(layout=widgets.Layout(width="100%"))


# sel = índice del terremoto marcado · celda = celda 8°x8° elegida en el ranking de zonas
estado = {"d": None, "d_rank": None, "top": pd.DataFrame(), "sel": None, "celda": None}


def pintar_mapa() -> None:
    sel = ev.loc[estado["sel"]] if estado["sel"] is not None else None
    with out_mapa:
        clear_output(wait=True)
        figura_mapa(estado["d"], sel).show(config=CONFIG_PLOTLY)


def pintar_hist(_=None) -> None:
    if estado["d"] is None or estado["d"].empty:
        return
    with out_prof:
        clear_output(wait=True)
        figura_profundidad(estado["d"], w_hist.value).show(config=CONFIG_PLOTLY)


def clases_activas() -> list[str]:
    return [c for c, w in zip(CLASES_PROF, w_cls) if w.value]


def fijar_preset(m: float) -> None:
    w_mag.value = (m, 10.0)


def pintar_linea(_=None) -> None:
    if estado["d"] is None or estado["d"].empty:
        return
    with out_linea:
        clear_output(wait=True)
        figura_linea(estado["d"], w_gran.value).show(config=CONFIG_PLOTLY)


def seleccionar(idx) -> None:
    # Clic en un terremoto de la lista: se marca en el mapa (otro clic sobre el mismo lo quita).
    estado["sel"] = None if estado["sel"] == idx else idx
    pintar_lista()
    pintar_mapa()


def pintar_lista() -> None:
    botones = []
    for idx, r in estado["top"].iterrows():
        activo = idx == estado["sel"]
        pais = "en el mar" if r["pais"] == SIN_PAIS else r["pais"]
        b = widgets.Button(description=f"M {r['mag_txt']}  ·  {r['place']}  ·  {r['fecha_txt'][:10]}  ·  {r['prof_txt']} km  ·  {pais}",
                           icon="map-marker" if activo else "", tooltip="Clic: ver en el mapa (otro clic lo quita)",
                           layout=widgets.Layout(width="100%", height="30px"))
        b.style.button_color = "#1a202c" if activo else COLOR_BOTON[r["rango_profundidad"]]
        b.style.text_color = "white" if activo else "#1a202c"
        b.on_click(lambda _b, i=idx: seleccionar(i))
        botones.append(b)
    caja_lista.children = [widgets.HTML("<b>Mayores terremotos</b> <span style='color:#718096;font-size:12px'>"
                                        "los 10 de mayor magnitud · clic para verlo en el mapa</span>")] + botones


def clic_pais(trace, points, state) -> None:
    # Clic en una barra del ranking: filtra todo por ese país (pestaña Países) o por esa celda (pestaña Zonas). Otro clic lo quita.
    if not points.point_inds:
        return
    ident = trace.customdata[points.point_inds[0]][-1]
    estado["sel"] = None
    if w_rank.value == "Zonas":
        estado["celda"] = None if estado["celda"] == ident else ident
        pintar()
    else:
        w_zona.value = "Todas" if w_zona.value == ident else ident


def pintar_pais() -> None:
    fig = figura_pais(estado["d_rank"], w_zona.value, estado["celda"], w_rank.value)
    with out_pais:
        clear_output(wait=True)
        try:
            fw = go.FigureWidget(fig)
            if len(fw.data):
                fw.data[0].on_click(clic_pais)
            display(fw)
        except Exception:   # sin FigureWidget (falta anywidget) el clic no está disponible: queda el selector País / zona
            log.warning("FigureWidget no disponible; se muestra el ranking sin clic")
            fig.show(config=CONFIG_PLOTLY)


def pintar(_=None) -> None:
    # Repinta KPIs, mapa, línea, ranking, lista y profundidad con los valores actuales de los controles.
    try:
        if w_desde.value is None or w_hasta.value is None:
            return
        panel = preparar_panel(w_desde.value, w_hasta.value, w_mag.value[0], w_mag.value[1], w_zona.value, estado["celda"], w_rank.value, clases_activas())
        cont = contadores(w_desde.value, w_hasta.value, w_mag.value[0], w_mag.value[1], w_zona.value, estado["celda"], clases_activas())
        for (m, t), b in zip(PRESETS_MAG, w_presets):   # botones con contador; el activo se resalta
            b.description = f"{t} ({cont['mag'][m]:,})"
            b.button_style = "info" if (w_mag.value[0] == m and w_mag.value[1] == 10.0) else ""
        for c, w in zip(CLASES_PROF, w_cls):
            w.description = f"{c.split(' ')[0]} ({cont['prof'].get(c, 0):,})"
        w_quitar.layout.display = "none" if estado["celda"] is None else "inline-flex"
        if estado["celda"] is not None:
            w_quitar.description = f"Zona: {ZLAB.get(estado['celda'], '')} ✕"
        if panel is None:
            lbl_resumen.value = "<b>Sin eventos para esta combinación de filtros.</b> Amplía el periodo o el rango de magnitud."
            kpi_html.value, lbl_frase.value, caja_lista.children = "", "", []
            estado["d"] = None
            for o in (out_mapa, out_linea, out_pais, out_prof):
                with o:
                    clear_output()
            return
        estado.update(d=panel["d"], d_rank=panel["d_rank"], top=panel["top"])
        if estado["sel"] not in panel["d"].index:   # la selección desaparece si ya no cumple los filtros
            estado["sel"] = None
        lbl_resumen.value = f"<b>Mostrando:</b> {panel['resumen']}"
        kpi_html.value = panel["kpis_html"]
        lbl_frase.value = panel["frase"]
        pintar_lista()
        pintar_mapa()
        pintar_linea()
        pintar_pais()
        pintar_hist()
    except Exception:
        log.exception("Fallo al pintar el cuadro de mando")
        lbl_resumen.value = "<b>Error al pintar el cuadro de mando</b><pre>" + traceback.format_exc() + "</pre>"


def quitar_zona(_=None) -> None:
    estado["celda"] = None
    pintar()


def restablecer(_=None) -> None:
    # Restaura todos los controles y repinta UNA sola vez.
    estado.update(sel=None, celda=None)
    controles = (w_desde, w_hasta, w_mag, w_zona, w_rank, *w_cls)
    for w in controles:
        w.unobserve(pintar, names="value")
    w_desde.value, w_hasta.value = rango_fechas()
    w_mag.value, w_zona.value, w_rank.value, w_gran.value, w_hist.value = (4.0, 10.0), "Todas", "Países", "Día", "Profundidad"
    for w in w_cls:
        w.value = True
    for w in controles:
        w.observe(pintar, names="value")
    pintar()


w_desde.value, w_hasta.value = rango_fechas()
for w in (w_desde, w_hasta, w_mag, w_zona, w_rank, *w_cls):
    w.observe(pintar, names="value")
for (m, _t), b in zip(PRESETS_MAG, w_presets):
    b.on_click(lambda _b, m=m: fijar_preset(m))
w_hist.observe(pintar_hist, names="value")
w_gran.observe(pintar_linea, names="value")     # cambiar la granularidad solo repinta la línea
w_reset.on_click(restablecer)
w_quitar.on_click(quitar_zona)

display(widgets.VBox([
    widgets.HBox([w_desde, w_hasta, w_zona], layout=widgets.Layout(flex_flow="row wrap")),
    widgets.HBox([w_mag, *w_presets], layout=widgets.Layout(flex_flow="row wrap")),
    widgets.HBox([widgets.HTML("<b>Profundidad:</b>&nbsp;"), *w_cls], layout=widgets.Layout(flex_flow="row wrap", align_items="center")),
    widgets.HBox([w_gran, w_rank, w_hist, w_quitar, w_reset], layout=widgets.Layout(flex_flow="row wrap")),
    lbl_resumen, kpi_html, lbl_frase,
    widgets.HBox([
        widgets.VBox([out_mapa, out_linea], layout=widgets.Layout(width="60%")),
        widgets.VBox([out_pais, caja_lista, out_prof], layout=widgets.Layout(width="40%")),
    ]),
    acerca,
]))
pintar()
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
