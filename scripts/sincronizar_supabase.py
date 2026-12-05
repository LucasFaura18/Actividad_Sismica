#!/usr/bin/env python3
"""Exporta tablas de análisis desde PostgreSQL local a Supabase."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

import pandas as pd
from psycopg2.extras import Json
from sqlalchemy import create_engine, text

# JSON original del flujo live (eventos_raw): se crea en Supabase si no existe todavía
DDL_EVENTOS_RAW = """
CREATE TABLE IF NOT EXISTS eventos_raw (
    id          TEXT        NOT NULL,
    updated_ms  BIGINT      NOT NULL,
    recibido_en TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    fuente      TEXT        NOT NULL DEFAULT 'usgs_live',
    payload     JSONB       NOT NULL,
    PRIMARY KEY (id, updated_ms)
)
"""

TABLAS = (
    "dim_pais",
    "eventos_actuales",
    "eventos_versiones",
    "eventos_cuarentena",
    "eventos_raw",
    "transformaciones_log",
)


def _preparar_jsonb(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.copy()
    for col in out.columns:
        muestra = out[col].dropna()
        if muestra.empty:
            continue
        if isinstance(muestra.iloc[0], (dict, list)):
            out[col] = out[col].map(
                lambda v: Json(v)
                if isinstance(v, (dict, list))
                else (Json(json.loads(v)) if isinstance(v, str) and v[:1] in "{[" else v)
            )
    return out


def _raiz() -> Path:
    return Path(__file__).resolve().parents[1]


def _cargar_env() -> None:
    if load_dotenv is None:
        return
    load_dotenv(_raiz() / ".env")


def _dsn_local() -> str:
    host = os.environ.get("POSTGRES_HOST_LOCAL", "127.0.0.1")
    port = os.environ.get("POSTGRES_PORT", "5432")
    db = os.environ.get("POSTGRES_DB", "observatorio")
    user = os.environ.get("POSTGRES_USER", "observatorio")
    password = os.environ.get("POSTGRES_PASSWORD", "observatorio_local")
    if host == "postgres":
        host = "127.0.0.1"
    return f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{db}"


def _dsn_supabase() -> str:
    url = os.environ.get("SUPABASE_DB_URL", "").strip()
    if not url:
        print("Falta SUPABASE_DB_URL en .env", file=sys.stderr)
        sys.exit(1)
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg2://", 1)
    elif url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql+psycopg2://", 1)
    if "sslmode=" not in url:
        url += ("&" if "?" in url else "?") + "sslmode=require"
    return url


def sincronizar() -> None:
    _cargar_env()
    origen = create_engine(_dsn_local())
    destino = create_engine(_dsn_supabase())

    print("Comprobando PostgreSQL local…")
    with origen.connect() as conn:
        n = conn.execute(text("SELECT COUNT(*) FROM eventos_actuales")).scalar()
    print(f"  eventos_actuales: {n}")

    print("Comprobando Supabase…")
    with destino.begin() as conn:
        conn.execute(text("SELECT 1"))
        conn.execute(text(DDL_EVENTOS_RAW))
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS sync_meta (
                    clave TEXT PRIMARY KEY,
                    valor TEXT NOT NULL,
                    actualizado_en TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
        )
    print("  OK")

    for tabla in TABLAS:
        print(f"Sincronizando {tabla}…")
        df = _preparar_jsonb(pd.read_sql_query(f"SELECT * FROM {tabla}", origen))
        with destino.begin() as conn:
            conn.execute(text(f"TRUNCATE TABLE {tabla} RESTART IDENTITY CASCADE"))
            if not df.empty:
                df.to_sql(tabla, conn, if_exists="append", index=False, method="multi", chunksize=500)
        print(f"  → {len(df)} filas")

    ahora = datetime.now(timezone.utc).isoformat()
    with destino.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO sync_meta (clave, valor, actualizado_en)
                VALUES ('ultima_sincronizacion', :valor, NOW())
                ON CONFLICT (clave) DO UPDATE
                SET valor = EXCLUDED.valor, actualizado_en = EXCLUDED.actualizado_en
                """
            ),
            {"valor": ahora},
        )
    print(f"Listo: {ahora}")


if __name__ == "__main__":
    sincronizar()
