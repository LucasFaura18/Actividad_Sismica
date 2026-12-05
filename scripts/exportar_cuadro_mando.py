#!/usr/bin/env python3
"""Exporta los eventos a un JSON estático para el cuadro de mando web (Netlify).

Rúbrica: Extracción SQL (solo columnas necesarias, LEFT JOIN con dim_pais para
conservar el 100 % de los eventos, credenciales solo desde el entorno).

La página `dashboard/index.html` lee este archivo, así que el
cuadro de mando funciona sin API, sin ngrok y sin el PC encendido.

Uso (PowerShell, desde la raíz):
    $env:POSTGRES_PORT="5433"          # solo si lees de PostgreSQL local
    python scripts/exportar_cuadro_mando.py            # lee SUPABASE_DB_URL del .env
    python scripts/exportar_cuadro_mando.py --local    # lee del PostgreSQL de Docker
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, text

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [exportar] %(message)s")
log = logging.getLogger("exportar")

RAIZ = Path(__file__).resolve().parents[1]
DESTINO = RAIZ / "dashboard" / "datos.json"
SIN_PAIS = "Sin país asignado"
FUENTES = {"historico_2025": "Histórico 2025", "live": "Live (reciente)"}

SQL_EVENTOS = """
SELECT e.time_ms, e.mag, e.depth_km, e.lat, e.lon, e.place, e.mode, p.country_name AS pais
FROM eventos_actuales e
LEFT JOIN dim_pais p ON p.country_id = e.country_id
ORDER BY e.time_ms
"""


def dsn(local: bool) -> str:
    if local:
        u, c = os.environ.get("POSTGRES_USER", "observatorio"), os.environ.get("POSTGRES_PASSWORD", "observatorio_local")
        h = os.environ.get("POSTGRES_HOST_LOCAL", "127.0.0.1")
        return f"postgresql+psycopg2://{u}:{c}@{h}:{os.environ.get('POSTGRES_PORT', '5433')}/{os.environ.get('POSTGRES_DB', 'observatorio')}"
    url = os.environ.get("SUPABASE_DB_URL", "").strip()
    if not url:
        log.error("Falta SUPABASE_DB_URL en el .env (o usa --local)")
        sys.exit(1)
    for prefijo in ("postgresql://", "postgres://"):
        if url.startswith(prefijo):
            url = "postgresql+psycopg2://" + url[len(prefijo):]
    return url + ("&" if "?" in url else "?") + "sslmode=require" if "sslmode=" not in url else url


def main() -> None:
    parser = argparse.ArgumentParser(description="Exporta datos para el cuadro de mando web")
    parser.add_argument("--local", action="store_true", help="Leer del PostgreSQL local en vez de Supabase")
    args = parser.parse_args()
    if load_dotenv:
        load_dotenv(RAIZ / ".env")

    engine = create_engine(dsn(args.local))
    try:
        with engine.connect() as conn:
            total = conn.execute(text("SELECT COUNT(*) FROM eventos_actuales")).scalar()
            df = pd.read_sql_query(text(SQL_EVENTOS), conn)
    except Exception:
        log.exception("No se pudieron leer los eventos")
        raise
    finally:
        engine.dispose()

    assert len(df) == total, f"El JOIN altera el nº de eventos ({len(df)} vs {total})"

    df["pais"] = df["pais"].fillna(SIN_PAIS)          # el mar se conserva, nunca se descarta
    paises = sorted(df["pais"].unique(), key=lambda p: (p != SIN_PAIS, p))
    idx_pais = {p: i for i, p in enumerate(paises)}
    fuentes = list(FUENTES.values())
    nulo = lambda s: [None if pd.isna(v) else v for v in s]  # noqa: E731  (NaN -> null en JSON)

    datos = {
        "generado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "fuentes": fuentes,
        "paises": paises,
        "t": df["time_ms"].astype("int64").tolist(),
        "mag": nulo(pd.to_numeric(df["mag"], errors="coerce").round(2)),
        "prof": nulo(pd.to_numeric(df["depth_km"], errors="coerce").round(1)),
        "lat": df["lat"].astype(float).round(3).tolist(),
        "lon": df["lon"].astype(float).round(3).tolist(),
        "pais": df["pais"].map(idx_pais).tolist(),
        "fuente": df["mode"].map({k: fuentes.index(v) for k, v in FUENTES.items()}).fillna(-1).astype(int).tolist(),
        "lugar": df["place"].fillna("Lugar no disponible").tolist(),
    }
    DESTINO.parent.mkdir(parents=True, exist_ok=True)
    DESTINO.write_text(json.dumps(datos, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    log.info("Exportados %d eventos → %s (%.0f KB)", len(df), DESTINO, DESTINO.stat().st_size / 1024)


if __name__ == "__main__":
    main()
