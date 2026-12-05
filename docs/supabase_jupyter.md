# Supabase + cuaderno Jupyter

PostgreSQL de Docker sigue siendo el del pipeline. Supabase es una **copia de lectura** para el cuaderno de análisis.

1. SQL Editor de Supabase: `sql/supabase_schema.sql` (esquema) y `sql/supabase_lectura_colab.sql` (permisos de lectura).
2. En `.env`: `SUPABASE_DB_URL` (URI de Postgres; si tu red no alcanza IPv6, la del *Session pooler*).
3. Copiar los datos locales a Supabase: `python scripts/sincronizar_supabase.py` (con `POSTGRES_PORT=5433` si tu PostgreSQL local usa ese puerto).
4. Dependencias del cuaderno: `pip install -r notebooks/requirements.txt`.
5. Abrir `notebooks/cuadro_mando.ipynb` en JupyterLab o VS Code y ejecutar con **Restart & Run All**.
   Genera además `notebooks/cuadro_mando_instantanea.html`: la **misma web** (`dashboard/index.html`) con los datos del cuaderno incrustados, que se abre en cualquier navegador sin servidor. Así solo hay una implementación del cuadro de mando que mantener.
El cuaderno también lee `eventos_raw` (GeoJSON original del live, 7 días) y extrae las coordenadas con operadores JSONB en SQL, contrastándolas con las columnas normalizadas. `sincronizar_supabase.py` ya sube esa tabla (la crea si falta).

El cuaderno se regenera con `python scripts/_generar_notebook.py` (las conclusiones están en `scripts/_conclusiones.md`).

## Dashboard web (Netlify)

La versión web, independiente del cuaderno, está en `dashboard/` (HTML estático + `datos.json`).
Para refrescar sus datos: `python scripts/exportar_cuadro_mando.py` y hacer commit/push de `dashboard/datos.json`.
