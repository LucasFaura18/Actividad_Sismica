#!/usr/bin/env python3
"""Genera notebooks/cuadro_mando_colab.ipynb."""

from __future__ import annotations

import json
from pathlib import Path


def md(text: str) -> dict:
    lines = text.strip("\n").split("\n")
    return {"cell_type": "markdown", "metadata": {}, "source": [line + "\n" for line in lines]}


def code(text: str) -> dict:
    lines = text.strip("\n").split("\n")
    source = [line + "\n" for line in lines[:-1]]
    if lines:
        source.append(lines[-1])
    return {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {},
        "outputs": [],
        "source": source,
    }


cells = [
    md("# Observatorio sísmico — Cuadro de mando\n\nDatos desde Supabase (REST)."),
    md("## 0. Instalación"),
    code(
        """!pip -q install pandas plotly folium python-dotenv requests ipywidgets
from google.colab import output
output.enable_custom_widget_manager()
print("OK")"""
    ),
    md("## 1. Credenciales\n\nSecrets: `SUPABASE_URL`, `SUPABASE_KEY`."),
    code(
        """import os
from getpass import getpass

def secret(nombre: str) -> str:
    try:
        from google.colab import userdata
        v = userdata.get(nombre)
        if v:
            return "".join(v.split())
    except Exception:
        pass
    v = os.environ.get(nombre, "")
    if v:
        return "".join(v.split())
    return "".join(getpass(f"{nombre}: ").split())

SUPABASE_URL = secret("SUPABASE_URL").rstrip("/")
SUPABASE_KEY = secret("SUPABASE_KEY")
assert SUPABASE_URL and SUPABASE_KEY
print(SUPABASE_URL)"""
    ),
    md("## 2. Carga de datos"),
    code(
        """from datetime import datetime, timezone, timedelta
import pandas as pd
import numpy as np
import requests
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from IPython.display import display, Markdown, clear_output
import ipywidgets as widgets

HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Accept": "application/json",
}

def cargar_tabla(nombre: str, order: str | None = None) -> pd.DataFrame:
    filas, inicio, tam = [], 0, 1000
    while True:
        params = {"select": "*"}
        if order:
            params["order"] = order
        r = requests.get(
            f"{SUPABASE_URL}/rest/v1/{nombre}",
            headers={**HEADERS, "Range": f"{inicio}-{inicio + tam - 1}"},
            params=params,
            timeout=60,
        )
        if r.status_code not in (200, 206):
            raise RuntimeError(f"{nombre}: {r.status_code} {r.text[:200]}")
        lote = r.json()
        filas.extend(lote)
        if len(lote) < tam:
            break
        inicio += tam
    return pd.DataFrame(filas)

eventos = cargar_tabla("eventos_actuales")
versiones = cargar_tabla("eventos_versiones")
cuarentena = cargar_tabla("eventos_cuarentena")
paises = cargar_tabla("dim_pais")
logs = cargar_tabla("transformaciones_log", order="log_id.desc")

for col in ("time_ms", "updated_ms", "ingested_at_ms"):
    if col in eventos.columns:
        eventos[col] = pd.to_numeric(eventos[col], errors="coerce")

eventos["event_time"] = pd.to_datetime(eventos["time_ms"], unit="ms", utc=True, errors="coerce")
eventos["mag"] = pd.to_numeric(eventos["mag"], errors="coerce")
eventos["depth_km"] = pd.to_numeric(eventos["depth_km"], errors="coerce")
eventos["country_name"] = eventos["country_name"].fillna("Marítimo / sin país")
eventos["continent"] = eventos["continent"].fillna("Marítimo / sin continente")

print(len(eventos), "eventos")
eventos.head(2)"""
    ),
    md("## 3. Cuadro de mando"),
    code(
        """df = eventos.copy()
ahora = datetime.now(timezone.utc)
h24 = ahora - timedelta(hours=24)

mag0 = float(df["mag"].min(skipna=True)) if df["mag"].notna().any() else 0.0
mag1 = float(df["mag"].max(skipna=True)) if df["mag"].notna().any() else 10.0
continentes = ["Todos"] + sorted(df["continent"].dropna().unique().tolist())
paises_opts = ["Todos"] + sorted(df["country_name"].dropna().unique().tolist())

w_mag = widgets.FloatSlider(
    value=mag0, min=np.floor(mag0 * 10) / 10, max=np.ceil(mag1 * 10) / 10,
    step=0.1, description="Mag. mín", continuous_update=False,
    layout=widgets.Layout(width="280px"),
)
w_cont = widgets.Dropdown(options=continentes, value="Todos", description="Continente",
                          layout=widgets.Layout(width="220px"))
w_pais = widgets.Dropdown(options=paises_opts, value="Todos", description="País",
                          layout=widgets.Layout(width="240px"))
w_m4 = widgets.Checkbox(value=False, description="Solo M ≥ 4")
btn = widgets.Button(description="Actualizar", button_style="primary")
out = widgets.Output()

def filtrar():
    d = df.copy()
    d = d[d["mag"].isna() | (d["mag"] >= w_mag.value)]
    if w_m4.value:
        d = d[d["mag"] >= 4]
    if w_cont.value != "Todos":
        d = d[d["continent"] == w_cont.value]
    if w_pais.value != "Todos":
        d = d[d["country_name"] == w_pais.value]
    return d

def pintar(_=None):
    with out:
        clear_output(wait=True)
        d = filtrar()
        n = len(d)
        if n == 0:
            display(Markdown("Sin datos"))
            return

        n24 = int((d["event_time"] >= h24).sum())
        mag_media = d["mag"].mean(skipna=True)
        m4 = int((d["mag"] >= 4).sum())
        pct_m4 = (100 * m4 / n) if n else 0

        d30 = d[d["event_time"] >= (ahora - timedelta(days=30))] if d["event_time"].notna().any() else d.iloc[0:0]
        por_dia = (
            d30.dropna(subset=["event_time"])
               .assign(dia=lambda x: x["event_time"].dt.floor("D"))
               .groupby("dia").size().reset_index(name="eventos")
        )
        top_pais = (
            d.groupby("country_name").size().reset_index(name="eventos")
             .sort_values("eventos", ascending=True).tail(8)
        )
        superf = int(((d["depth_km"].notna()) & (d["depth_km"] < 70)).sum())
        resto = int(((d["depth_km"].notna()) & (d["depth_km"] >= 70)).sum())

        top_mag = (
            d.dropna(subset=["mag"])
             .nlargest(5, "mag")[["mag", "place", "country_name", "event_time"]]
             .copy()
        )
        top_mag["etiqueta"] = (
            top_mag["country_name"].fillna("Marítimo / sin país").astype(str)
            + " (" + top_mag["mag"].round(1).astype(str) + ")"
        )

        fig = make_subplots(
            rows=3, cols=4,
            specs=[
                [{"type": "indicator"}, {"type": "indicator"},
                 {"type": "indicator"}, {"type": "indicator"}],
                [{"type": "scatter", "colspan": 2}, None,
                 {"type": "bar", "colspan": 2}, None],
                [{"type": "bar", "colspan": 2}, None,
                 {"type": "bar", "colspan": 2}, None],
            ],
            subplot_titles=(
                "", "", "", "",
                "Evolución (últimos 30 días)", "Top países / zonas",
                "Profundidad (nº de eventos)", "Mayores magnitudes",
            ),
            vertical_spacing=0.14,
            horizontal_spacing=0.12,
            row_heights=[0.26, 0.37, 0.37],
        )

        fig.add_trace(go.Indicator(
            mode="number", value=n,
            title={"text": "Eventos<br><span style='font-size:0.65em;color:#666'>selección</span>"},
            number={"font": {"size": 40}},
        ), row=1, col=1)
        fig.add_trace(go.Indicator(
            mode="number", value=n24,
            title={"text": "Últimas 24 h<br><span style='font-size:0.65em;color:#666'>recuento</span>"},
            number={"font": {"size": 40}},
        ), row=1, col=2)
        fig.add_trace(go.Indicator(
            mode="number",
            value=float(mag_media) if pd.notna(mag_media) else 0,
            title={"text": "Mag. media<br><span style='font-size:0.65em;color:#666'>sin nulos</span>"},
            number={"valueformat": ".2f", "font": {"size": 40}},
        ), row=1, col=3)
        fig.add_trace(go.Indicator(
            mode="number", value=m4,
            title={"text": f"M ≥ 4<br><span style='font-size:0.65em;color:#666'>{pct_m4:.1f}% del total</span>"},
            number={"font": {"size": 40}},
        ), row=1, col=4)

        if not por_dia.empty:
            fig.add_trace(go.Scatter(
                x=por_dia["dia"], y=por_dia["eventos"],
                mode="lines+markers",
                line=dict(color="#1f77b4", width=3),
                marker=dict(size=5), showlegend=False,
            ), row=2, col=1)

        fig.add_trace(go.Bar(
            x=top_pais["eventos"], y=top_pais["country_name"],
            orientation="h", marker_color="#1f77b4",
            text=top_pais["eventos"], textposition="outside", showlegend=False,
        ), row=2, col=3)

        fig.add_trace(go.Bar(
            x=[superf, resto],
            y=["Superficial (<70 km)", "Resto (≥70 km)"],
            orientation="h",
            marker_color=["#2ca02c", "#ff7f0e"],
            text=[superf, resto], textposition="inside", showlegend=False,
        ), row=3, col=1)

        fig.add_trace(go.Bar(
            x=top_mag["mag"][::-1], y=top_mag["etiqueta"][::-1],
            orientation="h", marker_color="#2ca02c",
            text=top_mag["mag"].round(1)[::-1], textposition="outside", showlegend=False,
        ), row=3, col=3)

        fig.update_layout(
            title={"text": "Observatorio de actividad sísmica — Cuadro de mando", "x": 0.5, "font": {"size": 20}},
            height=1000,
            template="plotly_white",
            showlegend=False,
            margin=dict(t=70, b=40, l=110, r=50),
        )
        fig.update_yaxes(title_text="Eventos", row=2, col=1)
        fig.update_xaxes(title_text="Eventos", row=2, col=3)
        fig.update_xaxes(title_text="Nº eventos", row=3, col=1)
        fig.update_xaxes(
            title_text="Magnitud",
            range=[0, max(6.5, float(top_mag["mag"].max()) + 0.8)],
            row=3, col=3,
        )
        fig.show()

        tabla = top_mag.copy()
        tabla["event_time"] = pd.to_datetime(tabla["event_time"], utc=True).dt.strftime("%Y-%m-%d %H:%M")
        tabla = tabla.rename(columns={
            "event_time": "UTC", "mag": "Mag", "place": "Lugar", "country_name": "País"
        })[["UTC", "Mag", "Lugar", "País"]]
        display(Markdown("#### 5 mayores magnitudes"))
        display(tabla.reset_index(drop=True))

btn.on_click(pintar)
display(widgets.HBox([w_mag, w_cont, w_pais, w_m4, btn],
                     layout=widgets.Layout(flex_flow="row wrap", gap="8px")))
display(out)
pintar()"""
    ),
    md("## 4. Mapa"),
    code(
        """import folium
from folium.plugins import MarkerCluster

d_mapa = filtrar().dropna(subset=["lat", "lon"]).copy()
mapa = folium.Map(location=[20, 0], zoom_start=2, tiles="OpenStreetMap")
cluster = MarkerCluster().add_to(mapa)

def color_mag(m):
    if pd.isna(m):
        return "gray"
    if m < 2:
        return "green"
    if m < 4:
        return "orange"
    if m < 6:
        return "red"
    return "darkred"

MAX_MARKERS = 1200
if len(d_mapa) > MAX_MARKERS:
    d_mapa = (
        d_mapa.nlargest(MAX_MARKERS, "mag", keep="all")
        if d_mapa["mag"].notna().any()
        else d_mapa.head(MAX_MARKERS)
    )

for _, r in d_mapa.iterrows():
    popup = f"<b>{r.get('place') or r['id']}</b><br>Mag: {r['mag']}<br>{r['country_name']}"
    folium.CircleMarker(
        location=[float(r["lat"]), float(r["lon"])],
        radius=4 + (0 if pd.isna(r["mag"]) else min(float(r["mag"]), 8)),
        color=color_mag(r["mag"]),
        fill=True,
        fill_opacity=0.75,
        popup=folium.Popup(popup, max_width=260),
    ).add_to(cluster)

print(len(d_mapa), "marcadores")
mapa"""
    ),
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

out = Path(__file__).resolve().parents[1] / "notebooks" / "cuadro_mando_colab.ipynb"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(nb, ensure_ascii=False, indent=2), encoding="utf-8")
print(out, len(cells))
