#!/usr/bin/env python3
"""Genera notebooks/cuadro_mando_colab.ipynb (cuadro de mando analítico).

Uso:  python scripts/_generar_notebook_colab.py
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

Todos los filtros (fuente, periodo, magnitud, zona) actualizan **todo** el cuadro de mando.

## Decisiones de diseño
- **Color con significado:** rojo = superficial (<70 km, más dañino), ámbar = intermedia, azul = profunda;
  gris pizarra = valores neutros; gris claro = «Sin país asignado».
- **Sin gráficos 3D ni sectores.** Barras y ejes de conteo siempre desde 0.
- **«Sin país asignado» nunca se elimina:** es sismicidad real en el mar, no un error de datos.
"""),
    md("## 0. Instalación y entorno"),
    code(r"""
!pip -q install "plotly>=5.24" sqlalchemy psycopg2-binary pandas numpy ipywidgets python-dotenv

try:  # En Colab hay que activar el gestor de widgets personalizado
    from google.colab import output
    output.enable_custom_widget_manager()
except ImportError:
    pass
print("Entorno listo")
"""),
    md(r"""
## 1. Credenciales (solo desde variables de entorno / secretos)

La conexión **nunca** lleva la contraseña escrita en el cuaderno. Se lee de:
1. los *Secrets* de Colab (🔑 en la barra lateral) → nombre **`SUPABASE_DB_URL`**, o
2. una variable de entorno / archivo `.env` (ejecución local).

> **Importante en Colab:** el host directo `db.<ref>.supabase.co` solo tiene IPv6 y Colab no siempre lo alcanza.
> Si da `Network is unreachable`, copia en el secreto la URI del **Session pooler** (Supabase → *Connect* →
> *Session pooler*), que es IPv4.
"""),
    code(r"""
import os
from getpass import getpass

try:
    from dotenv import load_dotenv
    load_dotenv()          # ejecución local: lee .env si existe
except ImportError:
    pass


def leer_secreto(nombre: str) -> str:
    # Busca el secreto en Colab, luego en el entorno y, si no, lo pide sin mostrarlo.
    try:
        from google.colab import userdata
        valor = userdata.get(nombre)
        if valor:
            return "".join(valor.split())
    except Exception:
        pass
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
## 4. Limpieza y transformación

Reglas aplicadas y su justificación:

| Regla | Justificación |
|---|---|
| `time_ms` → `datetime` **UTC** | Las ventanas temporales deben ser homogéneas y sin ambigüedad horaria. |
| País/continente nulo → **«Sin país asignado»** | Evento real en el mar; se conserva el 100 % de los registros. |
| `mag`/`depth_km` nulos **no** se rellenan con 0 | Un 0 sería un dato falso (M0 o foco en superficie). Se dejan como `NaN` y se etiqueta `ND`. |
| Profundidad negativa se mantiene | Valor físico válido (foco sobre el nivel del mar). |
| Columnas derivadas | `mes`, `rango_magnitud`, `rango_profundidad`, `fuente`, `fecha_txt` para filtrar y para los tooltips. |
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
FUENTES = ["Histórico 2025", "Live (reciente)", "Ambas"]
FONT = dict(family="Arial, sans-serif", size=12, color="#2d3748")

BASE_2025 = ev[ev["fuente"] == "Histórico 2025"]
DIAS_2025 = 365


def filtrar(fuente: str, desde, hasta, mag_min: float, mag_max: float, incluir_nd: bool, zona: str) -> pd.DataFrame:
    # Aplica los filtros del panel (fuente, periodo, magnitud, zona) y devuelve los eventos resultantes.
    d = ev if fuente == "Ambas" else ev[ev["fuente"] == fuente]
    d = d[(d["event_time"].dt.date >= desde) & (d["event_time"].dt.date <= hasta)]
    en_rango = d["mag"].between(mag_min, mag_max)
    d = d[en_rango | (d["mag"].isna() & incluir_nd)]
    if zona != "Todas":
        d = d[d["pais"] == zona]
    return d


def referencia_2025(mag_min: float, mag_max: float, incluir_nd: bool, zona: str) -> pd.DataFrame:
    # Eventos de 2025 con los MISMOS filtros de magnitud y zona: base justa para comparar un periodo.
    b = BASE_2025
    b = b[b["mag"].between(mag_min, mag_max) | (b["mag"].isna() & incluir_nd)]
    if zona != "Todas":
        b = b[b["pais"] == zona]
    return b


def delta_txt(actual: float, esperado: float, unidad: str = "") -> tuple[str, str]:
    # Texto de contexto comparando con la referencia; devuelve (texto, color).
    if not esperado or np.isnan(esperado):
        return "sin referencia en 2025 con estos filtros", COL_GRIS
    pct = (actual - esperado) / esperado * 100
    if abs(pct) < 1:
        return f"● en la media 2025 ({esperado:,.1f}{unidad})", COL_NEUTRO
    flecha = "▲" if pct > 0 else "▼"
    color = COL_SUP if pct > 10 else (COL_PRO if pct < -10 else COL_NEUTRO)
    return f"{flecha} {pct:+.0f}% vs. media 2025 ({esperado:,.1f}{unidad} esperados)", color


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

    prof = d["depth_km"].dropna()
    prof_media = float(prof.mean()) if len(prof) else float("nan")
    prof_comp = float(d4["depth_km"].dropna().mean()) if d4["depth_km"].notna().any() else float("nan")
    prof_ref = float(ref["depth_km"].dropna().mean()) if ref["depth_km"].notna().any() else float("nan")
    if np.isnan(prof_media):
        t_p, c_p, v_p = "sin profundidades en el filtro", COL_GRIS, "ND"
    else:
        dif = prof_comp - prof_ref if not (np.isnan(prof_ref) or np.isnan(prof_comp)) else float("nan")
        v_p = f"{prof_media:.0f} km"
        t_p = ("sin referencia en 2025" if np.isnan(dif)
               else f"{'▲' if dif > 0 else '▼'} {dif:+.0f} km vs. media 2025 ({prof_ref:.0f} km"
                    + (", ambas M ≥ 4.0)" if len(d4) != n else ")"))
        c_p = COL_NEUTRO

    return [
        {"titulo": "Eventos en el periodo", "valor": f"{n:,}", "ctx": t_n, "color": c_n},
        {"titulo": "Magnitud máxima", "valor": mag_max, "ctx": t_m, "color": cm},
        {"titulo": "Eventos M ≥ 6.0", "valor": f"{m6:,}", "ctx": t_6, "color": c_6},
        {"titulo": "Profundidad media", "valor": v_p, "ctx": t_p, "color": c_p},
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


def df_serie_temporal(d: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    # Eventos por día (periodos cortos) o por mes (periodos largos), con el mayor evento de cada tramo.
    dias = (d["event_time"].max() - d["event_time"].min()).days + 1
    freq, etiqueta = ("MS", "mes") if dias > 120 else ("D", "día")
    x = d.assign(per=d["event_time"].dt.tz_convert(None).dt.to_period("M" if freq == "MS" else "D").dt.start_time)
    serie = x.groupby("per").size().rename("n")
    serie = serie.reindex(pd.date_range(serie.index.min(), serie.index.max(), freq=freq), fill_value=0)
    mayores = x.groupby("per").apply(fila_mayor, include_groups=False)
    out = serie.to_frame().join(mayores[["mag_txt", "place", "prof_txt"]])
    out[["mag_txt", "place", "prof_txt"]] = out[["mag_txt", "place", "prof_txt"]].fillna({"mag_txt": "—", "place": "—", "prof_txt": "—"})
    return out, etiqueta


def df_ranking_paises(d: pd.DataFrame, top: int = 10) -> pd.DataFrame:
    # Top de países/zonas por nº de eventos, con su mayor sismo.
    r = d.groupby("pais").size().rename("n").to_frame()
    mayores = d.groupby("pais").apply(fila_mayor, include_groups=False)
    r = r.join(mayores[["mag_txt", "place", "fecha_txt", "prof_txt"]])
    return r.sort_values("n", ascending=False).head(top).sort_values("n", ascending=True)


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
## 6. Cuadro de mando interactivo

Cinco visualizaciones: **mapa** y **línea temporal** en la zona central, **ranking de países**, **histograma de magnitud**
y **histograma de profundidad** en la zona inferior. Pasa el cursor sobre cualquier elemento para ver el detalle
(lugar, fecha, magnitud y profundidad exacta del evento más relevante).
"""),
    code(r"""
import logging
import traceback
import ipywidgets as widgets
from IPython.display import HTML, Markdown, clear_output, display

log = logging.getLogger("cuadro_mando")


def figura_mapa(d: pd.DataFrame) -> go.Figure:
    # Mapa interactivo: color = profundidad (riesgo), tamaño = magnitud.
    fig = go.Figure()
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
    fig.update_layout(
        title=dict(text="<b>¿Dónde ocurren?</b> Color = profundidad del foco · tamaño = magnitud", x=0.01, font=dict(size=15)),
        map=dict(style="carto-positron", center=centro, zoom=zoom),
        legend=dict(title="Profundidad", x=0.01, y=0.02, yanchor="bottom", bgcolor="rgba(255,255,255,0.8)"),
        margin=dict(l=0, r=0, t=40, b=0), height=520, font=FONT,
    )
    return fig


def figura_linea(d: pd.DataFrame) -> go.Figure:
    # Evolución temporal (gráfico de líneas, eje Y desde 0) con etiqueta directa en el pico y en la media.
    serie, unidad = df_serie_temporal(d)
    fig = go.Figure(go.Scatter(
        x=serie.index, y=serie["n"], mode="lines+markers", line=dict(color=COL_NEUTRO, width=2.5), marker=dict(size=6),
        customdata=np.stack([serie["mag_txt"], serie["place"], serie["prof_txt"]], axis=-1),
        hovertemplate=("%{x|%Y-%m-%d}<br><b>%{y:,} eventos</b><br>Mayor: M %{customdata[0]} · %{customdata[1]}"
                       "<br>Profundidad: %{customdata[2]} km<extra></extra>"),
    ))
    pico = serie["n"].idxmax()
    fig.add_annotation(x=pico, y=serie.loc[pico, "n"], text=f"<b>Pico: {serie.loc[pico, 'n']:,}</b>", showarrow=True,
                       arrowcolor=COL_GRIS, ax=0, ay=-28, font=dict(color=COL_SUP))
    media = serie["n"].mean()
    fig.add_hline(y=media, line=dict(color=COL_GRIS, dash="dot"), annotation_text=f"media {media:,.0f}/{unidad}",
                  annotation_position="bottom right", annotation_font_color="#718096")
    fig.update_layout(
        title=dict(text=f"<b>¿Cuándo?</b> Eventos por {unidad}", x=0.01, font=dict(size=15)),
        yaxis=dict(title="Nº de eventos", rangemode="tozero", gridcolor="#edf2f7"), xaxis=dict(title=None),
        template="plotly_white", margin=dict(l=60, r=20, t=45, b=30), height=300, font=FONT, showlegend=False,
    )
    return fig


def figura_detalle(d: pd.DataFrame) -> go.Figure:
    # Fila inferior: ranking de países (barras) + histograma de magnitud + histograma de profundidad.
    fig = make_subplots(rows=1, cols=3, column_widths=[0.38, 0.31, 0.31], horizontal_spacing=0.09,
                        subplot_titles=("<b>Países / zonas con más sismos</b>", "<b>Distribución de magnitud</b>",
                                        "<b>Distribución de profundidad</b>"))
    # 1. Ranking de países (barras ordenadas, eje desde 0)
    r = df_ranking_paises(d)
    fig.add_trace(go.Bar(
        x=r["n"], y=r.index, orientation="h", text=r["n"].map("{:,}".format), textposition="outside", cliponaxis=False,
        marker_color=[COL_GRIS if p == SIN_PAIS else COL_NEUTRO for p in r.index],
        customdata=np.stack([r["mag_txt"], r["place"], r["fecha_txt"], r["prof_txt"]], axis=-1),
        hovertemplate=("<b>%{y}</b>: %{x:,} eventos<br>Mayor: M %{customdata[0]} · %{customdata[1]}"
                       "<br>%{customdata[2]} · prof. %{customdata[3]} km<extra></extra>"),
    ), row=1, col=1)
    fig.update_xaxes(range=[0, r["n"].max() * 1.22 if len(r) else 1], title_text="Nº de eventos", row=1, col=1)

    # 2. Histograma de magnitud
    hm = df_histograma(d, "mag", 0, max(float(d["mag"].max()) if d["mag"].notna().any() else 8, 8) + 0.2, 0.2)
    fig.add_trace(go.Bar(
        x=hm["centro"], y=hm["n"], width=0.19, marker_color=COL_NEUTRO,
        customdata=np.stack([hm["inicio"].round(1), (hm["inicio"] + 0.2).round(1), hm["mag_txt"], hm["place"], hm["fecha_txt"], hm["prof_txt"]], axis=-1),
        hovertemplate=("Magnitud %{customdata[0]}–%{customdata[1]}: <b>%{y:,} eventos</b><br>Mayor del tramo: M %{customdata[2]} · "
                       "%{customdata[3]}<br>%{customdata[4]} · prof. %{customdata[5]} km<extra></extra>"),
    ), row=1, col=2)
    n6 = int((d["mag"] >= 6).sum())
    fig.add_vline(x=6, line=dict(color=COL_SUP, dash="dash"), annotation_text=f"M6 umbral crítico · {n6:,} eventos ≥ M6",
                  annotation_font_color=COL_SUP, annotation_position="top right", row=1, col=2)
    if d["mag"].notna().any():
        fig.update_xaxes(range=[np.floor(d["mag"].min()) - 0.4, max(float(d["mag"].max()), 6.5) + 0.6], row=1, col=2)
    fig.update_xaxes(title_text="Magnitud", row=1, col=2)
    fig.update_yaxes(title_text="Nº de eventos", rangemode="tozero", row=1, col=2)

    # 3. Histograma de profundidad (color = clase de profundidad, igual que el mapa)
    hp = df_histograma(d, "depth_km", 0, max(float(d["depth_km"].max()) if d["depth_km"].notna().any() else 100, 100) + 25, 25)
    colores = [COL_SUP if c < 70 else (COL_INT if c < 300 else COL_PRO) for c in hp["centro"]]
    fig.add_trace(go.Bar(
        x=hp["centro"], y=hp["n"], width=24, marker_color=colores,
        customdata=np.stack([hp["inicio"], hp["inicio"] + 25, hp["mag_txt"], hp["place"], hp["fecha_txt"]], axis=-1),
        hovertemplate=("Profundidad %{customdata[0]:.0f}–%{customdata[1]:.0f} km: <b>%{y:,} eventos</b><br>Mayor del tramo: "
                       "M %{customdata[2]} · %{customdata[3]}<br>%{customdata[4]}<extra></extra>"),
    ), row=1, col=3)
    fig.update_xaxes(title_text="Profundidad (km)", row=1, col=3)
    fig.update_yaxes(title_text="Nº de eventos", rangemode="tozero", row=1, col=3)

    fig.update_layout(template="plotly_white", showlegend=False, height=420, font=FONT, bargap=0.03,
                      margin=dict(l=10, r=20, t=50, b=40))
    fig.update_yaxes(gridcolor="#edf2f7")
    fig.update_yaxes(automargin=True, row=1, col=1)
    return fig


def construir(fuente, desde, hasta, mag_min, mag_max, incluir_nd, zona):
    # Calcula TODO el cuadro de mando para un filtro; devuelve (resumen, kpis_html, fig_mapa, fig_linea, fig_detalle).
    d = filtrar(fuente, desde, hasta, mag_min, mag_max, incluir_nd, zona)
    if d.empty:
        return None
    dias = max((hasta - desde).days + 1, 1)
    if fuente == "Live (reciente)":
        # El feed live cubre una ventana móvil de ~24 h: se usa la ventana real de datos, no los días naturales
        dias = max((d["event_time"].max() - d["event_time"].min()).total_seconds() / 86400, 1.0)
    ref = referencia_2025(mag_min, mag_max, incluir_nd, zona)
    resumen = f"{len(d):,} eventos · {fuente} · {desde} → {hasta} · M {mag_min:.1f}–{mag_max:.1f} · zona: {zona}"
    return resumen, html_kpis(calcular_kpis(d, ref, dias)), figura_mapa(d), figura_linea(d), figura_detalle(d)
"""),
    code(r"""
# ---- Controles (todos actualizan todo el cuadro de mando) ----
ranking_zonas = ev["pais"].value_counts().index.tolist()
zonas = ["Todas", SIN_PAIS] + [p for p in ranking_zonas if p != SIN_PAIS]
estilo = {"description_width": "90px"}

w_fuente = widgets.Dropdown(options=FUENTES, value="Histórico 2025", description="Fuente", style=estilo, layout=widgets.Layout(width="260px"))
w_desde = widgets.DatePicker(description="Desde", style=estilo, layout=widgets.Layout(width="230px"))
w_hasta = widgets.DatePicker(description="Hasta", style=estilo, layout=widgets.Layout(width="230px"))
w_mag = widgets.FloatRangeSlider(value=[0.0, 10.0], min=0.0, max=10.0, step=0.1, description="Magnitud", style=estilo,
                                 continuous_update=False, readout_format=".1f", layout=widgets.Layout(width="360px"))
w_nd = widgets.Checkbox(value=True, description="Incluir magnitud ND", indent=False, layout=widgets.Layout(width="190px"))
w_zona = widgets.Dropdown(options=zonas, value="Todas", description="País / zona", style=estilo, layout=widgets.Layout(width="300px"))
salida = widgets.Output(layout=widgets.Layout(width="100%"))


def rango_fechas(fuente: str):
    # Fechas mínima y máxima de la fuente elegida (para precargar el periodo).
    base = ev if fuente == "Ambas" else ev[ev["fuente"] == fuente]
    return base["event_time"].min().date(), base["event_time"].max().date()


def pintar(_=None):
    # Repinta KPIs, mapa, línea y detalle con los valores actuales de los controles.
    with salida:
        clear_output(wait=True)
        try:
            if w_desde.value is None or w_hasta.value is None:
                return
            res = construir(w_fuente.value, w_desde.value, w_hasta.value, w_mag.value[0], w_mag.value[1], w_nd.value, w_zona.value)
            if res is None:
                display(Markdown("### Sin eventos para esta combinación de filtros. Amplía el periodo o el rango de magnitud."))
                return
            resumen, kpis, f_mapa, f_linea, f_detalle = res
            display(Markdown(f"**Mostrando:** {resumen}"))
            display(HTML(kpis))                       # zona superior: KPIs
            f_mapa.show(config={"responsive": True})  # zona central: mapa
            f_linea.show(config={"responsive": True})  # zona central: línea temporal
            f_detalle.show(config={"responsive": True})  # zona inferior: detalle
        except Exception:
            log.exception("Fallo al pintar el cuadro de mando")
            display(Markdown("### Error al pintar el cuadro de mando\n```\n" + traceback.format_exc() + "\n```"))


def al_cambiar_fuente(_=None):
    # Al cambiar de fuente se reajusta el periodo a sus fechas reales y se repinta una sola vez.
    d0, d1 = rango_fechas(w_fuente.value)
    w_desde.unobserve(pintar, names="value"); w_hasta.unobserve(pintar, names="value")
    w_desde.value, w_hasta.value = d0, d1
    w_desde.observe(pintar, names="value"); w_hasta.observe(pintar, names="value")
    pintar()


w_desde.value, w_hasta.value = rango_fechas(w_fuente.value)
w_fuente.observe(al_cambiar_fuente, names="value")
for w in (w_desde, w_hasta, w_mag, w_nd, w_zona):
    w.observe(pintar, names="value")

display(widgets.VBox([
    widgets.HBox([w_fuente, w_desde, w_hasta], layout=widgets.Layout(flex_flow="row wrap")),
    widgets.HBox([w_mag, w_nd, w_zona], layout=widgets.Layout(flex_flow="row wrap")),
]))
display(salida)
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
- Ejecutar de arriba abajo con **Entorno → Ejecutar todo**. Solo se necesita el secreto `SUPABASE_DB_URL`.
- Los datos se refrescan con `python scripts/sincronizar_supabase.py` (copia de PostgreSQL local → Supabase).
- Este cuaderno se genera con `python scripts/_generar_notebook_colab.py`.
"""),
]

nb = {
    "nbformat": 4,
    "nbformat_minor": 5,
    "metadata": {
        "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
        "language_info": {"name": "python", "pygments_lexer": "ipython3"},
        "colab": {"provenance": [], "toc_visible": True},
    },
    "cells": cells,
}

ruta = Path(__file__).resolve().parents[1] / "notebooks" / "cuadro_mando_colab.ipynb"
ruta.parent.mkdir(parents=True, exist_ok=True)
ruta.write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")
print(ruta, len(cells), "celdas")
