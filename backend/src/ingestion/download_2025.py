"""
Ingesta del histórico USGS 2025 (mundial, M >= 4.0, tipo earthquake).

Rúbrica: Extracción (histórico particionado y deduplicado), Modelado
(UPSERT idempotente) y Calidad (cuarentena con payload original).

Este módulo es independiente del flujo live: no usa Kafka, no toca el
productor ni el consumidor, y solo escribe filas con ``mode = 'historico_2025'``.
Nunca sobrescribe un evento que ya pertenezca a otro modo (live / replay).

Fases:
  1. Descarga mensual desde USGS (con subdivisión automática si un rango
     supera 20.000 eventos) y caché local en ``datos/historico/YYYY-MM.geojson``.
  2. Deduplicación por ``id`` entre los límites mensuales.
  3. PIP contra ``paises.geojson`` + UPSERT en PostgreSQL.

Ejecución dentro de Docker (los servicios deben estar levantados):

    docker compose run --rm --no-deps \\
        -v "${PWD}/datos/historico:/app/datos/historico" \\
        consumidor python -m src.ingestion.download_2025

Opciones: ``--solo-descarga`` o ``--solo-carga``.
"""

import argparse
import asyncio
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import asyncpg
import httpx

from src.config import ajustes, esperar
from src.geografia import CatalogoGeografico

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [historico-2025] %(message)s",
)
log = logging.getLogger("historico_2025")

URL_QUERY = "https://earthquake.usgs.gov/fdsnws/event/1/query"
URL_COUNT = "https://earthquake.usgs.gov/fdsnws/event/1/count"
LIMITE_USGS = 20_000  # Máximo de eventos por consulta que admite la API
MAG_MINIMA = "4.0"
FORMATO_FECHA = "%Y-%m-%dT%H:%M:%S"

SOURCE = "usgs_historico_2025"
MODE = "historico_2025"
TAMANO_LOTE = 500

DIRECTORIO = Path(os.environ.get("HISTORICO_DIR", "/app/datos/historico"))
RUTA_PAISES = Path(os.environ.get("PAISES_GEOJSON", "/app/datos/paises.geojson"))

# Intervalos [inicio, fin) por mes natural de 2025
MESES_2025: list[tuple[datetime, datetime, str]] = [
    (
        datetime(2025, m, 1, tzinfo=timezone.utc),
        datetime(2025 + (m == 12), (m % 12) + 1, 1, tzinfo=timezone.utc),
        f"2025-{m:02d}",
    )
    for m in range(1, 13)
]


# ---------------------------------------------------------------------------
# Fase 1: descarga
# ---------------------------------------------------------------------------

def _parametros(inicio: datetime, fin: datetime) -> dict[str, str]:
    return {
        "format": "geojson",
        "eventtype": "earthquake",
        "minmagnitude": MAG_MINIMA,
        "orderby": "time-asc",
        "starttime": inicio.strftime(FORMATO_FECHA),
        "endtime": fin.strftime(FORMATO_FECHA),
    }


async def _get_con_reintentos(cliente: httpx.AsyncClient, url: str, params: dict[str, str]) -> httpx.Response:
    """GET con reintentos y espera exponencial ante fallos de red o 5xx."""
    espera = 2.0
    for intento in range(1, 6):
        try:
            resp = await cliente.get(url, params=params, timeout=120)
            if resp.status_code >= 500:
                raise httpx.HTTPStatusError("error del servidor", request=resp.request, response=resp)
            return resp
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            log.warning("USGS falló (%s/5): %s. Reintento en %.0fs", intento, exc, espera)
            if intento == 5:
                raise
            await asyncio.sleep(espera)
            espera *= 2
    raise RuntimeError("inalcanzable")


async def descargar_rango(cliente: httpx.AsyncClient, inicio: datetime, fin: datetime) -> list[dict[str, Any]]:
    """
    Descarga [inicio, fin). Consulta primero /count: si supera LIMITE_USGS
    parte el rango por la mitad y recursa, para no truncar ni recibir un 400.
    """
    params = _parametros(inicio, fin)
    resp_count = await _get_con_reintentos(cliente, URL_COUNT, {k: v for k, v in params.items() if k not in ("format", "orderby")})
    resp_count.raise_for_status()
    total = int(resp_count.text.strip())

    if total > LIMITE_USGS:
        mitad = inicio + (fin - inicio) / 2
        mitad = mitad.replace(microsecond=0)
        log.warning("%s → %s: %d eventos > %d. Subdividiendo en dos mitades", inicio, fin, total, LIMITE_USGS)
        izquierda = await descargar_rango(cliente, inicio, mitad)
        derecha = await descargar_rango(cliente, mitad, fin)
        return izquierda + derecha

    t0 = time.monotonic()
    resp = await _get_con_reintentos(cliente, URL_QUERY, params)
    resp.raise_for_status()
    features: list[dict[str, Any]] = resp.json().get("features", [])
    log.info("%s → %s: %d eventos (esperados %d) en %.1fs", inicio.date(), fin.date(), len(features), total, time.monotonic() - t0)
    return features


def _deduplicar(features: list[dict[str, Any]], vistos: set[str]) -> tuple[list[dict[str, Any]], int]:
    """
    Elimina ids ya vistos (límites mensuales / subintervalos). Si un id se
    repite dentro del mismo bloque conserva el de mayor ``updated``.
    """
    mejores: dict[str, dict[str, Any]] = {}
    for f in features:
        eid = f.get("id")
        if not eid or eid in vistos:
            continue
        previo = mejores.get(eid)
        if previo is None or (f.get("properties", {}).get("updated") or 0) > (previo.get("properties", {}).get("updated") or 0):
            mejores[eid] = f
    unicos = list(mejores.values())
    return unicos, len(features) - len(unicos)


async def fase_descarga() -> list[Path]:
    """Descarga los 12 meses (o reutiliza la caché local) y devuelve los archivos."""
    DIRECTORIO.mkdir(parents=True, exist_ok=True)
    vistos: set[str] = set()
    archivos: list[Path] = []
    resumen: list[dict[str, Any]] = []

    async with httpx.AsyncClient(headers={"User-Agent": "observatorio-sismico-master/1.0"}) as cliente:
        for inicio, fin, etiqueta in MESES_2025:
            archivo = DIRECTORIO / f"{etiqueta}.geojson"
            if archivo.exists():
                try:
                    features = json.loads(archivo.read_text(encoding="utf-8")).get("features", [])
                    vistos |= {f["id"] for f in features if f.get("id")}
                    log.info("%s ya en caché (%d eventos): no se vuelve a descargar", archivo.name, len(features))
                    archivos.append(archivo)
                    resumen.append({"mes": etiqueta, "eventos": len(features), "cache": True})
                    continue
                except (json.JSONDecodeError, OSError) as exc:
                    log.warning("Caché %s ilegible (%s): se vuelve a descargar", archivo.name, exc)

            try:
                brutos = await descargar_rango(cliente, inicio, fin)
            except Exception:
                log.exception("No se pudo descargar %s; se aborta para no dejar un mes incompleto", etiqueta)
                raise

            unicos, duplicados = _deduplicar(brutos, vistos)
            if duplicados:
                log.info("%s: %d duplicados eliminados en límites de intervalo", etiqueta, duplicados)
            vistos |= {f["id"] for f in unicos}

            coleccion = {
                "type": "FeatureCollection",
                "metadata": {
                    "mes": etiqueta,
                    "descargado_en": datetime.now(timezone.utc).isoformat(),
                    "eventos": len(unicos),
                    "duplicados_eliminados": duplicados,
                    "filtros": {"minmagnitude": MAG_MINIMA, "eventtype": "earthquake"},
                },
                "features": unicos,
            }
            # Escritura atómica: un corte a mitad no deja un mes corrupto en caché
            tmp = archivo.with_suffix(".tmp")
            tmp.write_text(json.dumps(coleccion, ensure_ascii=False), encoding="utf-8")
            tmp.replace(archivo)
            archivos.append(archivo)
            resumen.append({"mes": etiqueta, "eventos": len(unicos), "duplicados": duplicados, "cache": False})
            await asyncio.sleep(1.0)  # cortesía con la API pública

    manifiesto = {
        "descripcion": "Histórico USGS 2025 · mundial · M>=4.0 · earthquake",
        "total_eventos_unicos": len(vistos),
        "meses": resumen,
    }
    (DIRECTORIO / "manifest.json").write_text(json.dumps(manifiesto, indent=2, ensure_ascii=False), encoding="utf-8")
    log.info("Descarga completa: %d eventos únicos en %d archivos", len(vistos), len(archivos))
    return archivos


# ---------------------------------------------------------------------------
# Fase 2: PIP + UPSERT
# ---------------------------------------------------------------------------

def _finito(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and v not in (float("inf"), float("-inf"))


def feature_a_evento(f: dict[str, Any]) -> dict[str, Any]:
    """Convierte un Feature USGS al mismo formato de evento que usa el consumidor."""
    props = f.get("properties") or {}
    coords = (f.get("geometry") or {}).get("coordinates") or []
    return {
        "id": f.get("id"),
        "time": props.get("time"),
        "updated": props.get("updated"),
        "mag": props.get("mag"),
        "magType": props.get("magType"),
        "place": props.get("place"),
        "lon": coords[0] if len(coords) > 0 else None,
        "lat": coords[1] if len(coords) > 1 else None,
        "depth_km": coords[2] if len(coords) > 2 else None,
    }


def validar(ev: dict[str, Any]) -> list[str]:
    """Mismas reglas de cuarentena que el consumidor live."""
    motivos: list[str] = []
    if not ev["id"] or not isinstance(ev["id"], str):
        motivos.append("ID_AUSENTE_O_INVALIDO")
    if not isinstance(ev["time"], int) or ev["time"] <= 0:
        motivos.append("TIME_INVALIDO")
    if not isinstance(ev["updated"], int) or ev["updated"] <= 0:
        motivos.append("UPDATED_INVALIDO")
    if not _finito(ev["lon"]) or not (-180.0 <= ev["lon"] <= 180.0):
        motivos.append("LONGITUD_FUERA_DE_RANGO")
    if not _finito(ev["lat"]) or not (-90.0 <= ev["lat"] <= 90.0):
        motivos.append("LATITUD_FUERA_DE_RANGO")
    return motivos


SQL_UPSERT_ACTUAL = """
INSERT INTO eventos_actuales (
    id, time_ms, updated_ms, ingested_at_ms,
    mag, mag_type, place, lon, lat, depth_km,
    country_id, country_name, continent, subregion,
    source, mode,
    mag_nula, mag_negativa, depth_nula, depth_negativa, place_nulo, sin_pais
) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,$21,$22)
ON CONFLICT (id) DO UPDATE SET
    time_ms = EXCLUDED.time_ms, updated_ms = EXCLUDED.updated_ms,
    ingested_at_ms = EXCLUDED.ingested_at_ms, procesado_en = NOW(),
    mag = EXCLUDED.mag, mag_type = EXCLUDED.mag_type, place = EXCLUDED.place,
    lon = EXCLUDED.lon, lat = EXCLUDED.lat, depth_km = EXCLUDED.depth_km,
    country_id = EXCLUDED.country_id, country_name = EXCLUDED.country_name,
    continent = EXCLUDED.continent, subregion = EXCLUDED.subregion,
    source = EXCLUDED.source, mode = EXCLUDED.mode,
    mag_nula = EXCLUDED.mag_nula, mag_negativa = EXCLUDED.mag_negativa,
    depth_nula = EXCLUDED.depth_nula, depth_negativa = EXCLUDED.depth_negativa,
    place_nulo = EXCLUDED.place_nulo, sin_pais = EXCLUDED.sin_pais
-- Solo se pisa una fila de este mismo modo y únicamente con un 'updated' más reciente
WHERE eventos_actuales.mode = EXCLUDED.mode
  AND EXCLUDED.updated_ms > eventos_actuales.updated_ms
RETURNING (xmax = 0) AS insertado
"""

SQL_VERSION = """
INSERT INTO eventos_versiones (id, updated_ms, source, mode, mag, mag_type, place, lon, lat, depth_km)
VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)
ON CONFLICT (id, updated_ms) DO NOTHING
"""

# JSON original (GeoJSON) de cada evento: permite extraer coordenadas con operadores JSONB en SQL (rúbrica del cuadro de mando)
SQL_RAW = """
INSERT INTO eventos_raw (id, updated_ms, fuente, payload)
VALUES ($1,$2,$3,$4::jsonb)
ON CONFLICT (id, updated_ms) DO NOTHING
"""

SQL_CUARENTENA = """
INSERT INTO eventos_cuarentena (id, updated_ms, motivo, detalle, source, payload_raw)
VALUES ($1,$2,$3,$4,$5,$6::jsonb)
"""


async def procesar_lote(
    conn: asyncpg.Connection,
    catalogo: CatalogoGeografico,
    lote: list[dict[str, Any]],
    ingested_at: int,
    stats: dict[str, int],
) -> None:
    """Valida, enriquece con PIP y hace UPSERT de un lote en una única transacción."""
    eventos = [(f, feature_a_evento(f)) for f in lote]

    # Ids que ya pertenecen a otro modo (live/replay): no se tocan
    ids = [ev["id"] for _, ev in eventos if isinstance(ev["id"], str)]
    ajenos = {
        r["id"]
        for r in await conn.fetch("SELECT id FROM eventos_actuales WHERE id = ANY($1::text[]) AND mode <> $2", ids, MODE)
    }

    async with conn.transaction():
        for feature, ev in eventos:
            motivos = validar(ev)
            if motivos:
                await conn.execute(
                    SQL_CUARENTENA,
                    ev["id"] if isinstance(ev["id"], str) else None,
                    ev["updated"] if isinstance(ev["updated"], int) else None,
                    "; ".join(motivos),
                    f"lon={ev['lon']}, lat={ev['lat']}, time={ev['time']}",
                    SOURCE,
                    json.dumps(feature, ensure_ascii=False),
                )
                stats["cuarentena"] += 1
                continue

            if ev["id"] in ajenos:
                stats["omitidos_otro_modo"] += 1
                continue

            # Magnitud/profundidad ausentes se conservan como NULL (ND), nunca como 0
            mag = float(ev["mag"]) if _finito(ev["mag"]) else None
            depth = float(ev["depth_km"]) if _finito(ev["depth_km"]) else None
            place = ev["place"].strip() if isinstance(ev["place"], str) and ev["place"].strip() else None

            geo = catalogo.buscar(ev["lon"], ev["lat"])
            sin_pais = geo["country_id"] is None  # "Sin país asignado": nunca el más cercano
            if sin_pais:
                stats["sin_pais"] += 1

            fila = await conn.fetchrow(
                SQL_UPSERT_ACTUAL,
                ev["id"], ev["time"], ev["updated"], ingested_at,
                mag, ev["magType"], place, float(ev["lon"]), float(ev["lat"]), depth,
                geo["country_id"], geo["country_name"], geo["continent"], geo["subregion"],
                SOURCE, MODE,
                mag is None, mag is not None and mag < 0, depth is None,
                depth is not None and depth < 0, place is None, sin_pais,
            )
            if fila is None:
                stats["omitidos_duplicado"] += 1  # versión igual o anterior: solo historial
            elif fila["insertado"]:
                stats["insertados"] += 1
            else:
                stats["actualizados"] += 1

            await conn.execute(
                SQL_VERSION,
                ev["id"], ev["updated"], SOURCE, MODE, mag, ev["magType"], place,
                float(ev["lon"]), float(ev["lat"]), depth,
            )
            await conn.execute(SQL_RAW, ev["id"], ev["updated"], SOURCE, json.dumps(feature, ensure_ascii=False))


async def fase_carga(archivos: list[Path]) -> None:
    catalogo = CatalogoGeografico(RUTA_PAISES)

    async def crear_pool() -> asyncpg.Pool:
        return await asyncpg.create_pool(ajustes.postgres_dsn, min_size=1, max_size=2)

    pool: asyncpg.Pool = await esperar("PostgreSQL", crear_pool)
    stats = {
        "insertados": 0, "actualizados": 0, "omitidos_duplicado": 0,
        "omitidos_otro_modo": 0, "cuarentena": 0, "sin_pais": 0,
    }
    total = 0
    ingested_at = int(time.time() * 1000)

    try:
        async with pool.acquire() as conn:
            for archivo in archivos:
                features = json.loads(archivo.read_text(encoding="utf-8")).get("features", [])
                for i in range(0, len(features), TAMANO_LOTE):
                    lote = features[i : i + TAMANO_LOTE]
                    try:
                        await procesar_lote(conn, catalogo, lote, ingested_at, stats)
                    except Exception:
                        log.exception("Falló el lote %s[%d:%d]; la transacción se revirtió", archivo.name, i, i + len(lote))
                        raise
                    total += len(lote)
                log.info("%s cargado (acumulado %d)", archivo.name, total)

            await conn.execute(
                """
                INSERT INTO transformaciones_log (
                    lote_size, insertados, actualizados, omitidos_duplicado, cuarentena, sin_pais
                ) VALUES ($1,$2,$3,$4,$5,$6)
                """,
                total, stats["insertados"], stats["actualizados"],
                stats["omitidos_duplicado"], stats["cuarentena"], stats["sin_pais"],
            )
    finally:
        await pool.close()

    log.info("Carga terminada: %d eventos leídos · %s", total, stats)


async def main() -> None:
    parser = argparse.ArgumentParser(description="Ingesta del histórico USGS 2025")
    grupo = parser.add_mutually_exclusive_group()
    grupo.add_argument("--solo-descarga", action="store_true", help="Solo descarga y cachea los GeoJSON")
    grupo.add_argument("--solo-carga", action="store_true", help="Solo carga la caché local en PostgreSQL")
    args = parser.parse_args()

    if args.solo_carga:
        archivos = sorted(DIRECTORIO.glob("2025-??.geojson"))
        if not archivos:
            raise SystemExit(f"No hay GeoJSON en {DIRECTORIO}; ejecuta primero la descarga")
    else:
        archivos = await fase_descarga()

    if not args.solo_descarga:
        await fase_carga(archivos)


if __name__ == "__main__":
    asyncio.run(main())
