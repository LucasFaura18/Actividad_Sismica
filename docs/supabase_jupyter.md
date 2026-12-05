# Supabase + cuaderno Jupyter

PostgreSQL de Docker sigue siendo el del pipeline. Supabase es una **copia de lectura** para el cuaderno de análisis.

1. SQL Editor de Supabase: `sql/supabase_schema.sql` (esquema) y `sql/supabase_lectura_colab.sql` (permisos de lectura).
2. En `.env`: `SUPABASE_DB_URL` (URI de Postgres; si tu red no alcanza IPv6, la del *Session pooler*).
3. Copiar los datos locales a Supabase: `python scripts/sincronizar_supabase.py` (con `POSTGRES_PORT=5433` si tu PostgreSQL local usa ese puerto).
4. Dependencias del cuaderno: `pip install -r notebooks/requirements.txt`.
5. Abrir `notebooks/cuadro_mando.ipynb` en JupyterLab o VS Code y ejecutar con **Restart & Run All**.
   Genera además `notebooks/cuadro_mando_instantanea.html`, una copia del cuadro de mando que se abre en cualquier navegador.

El cuaderno se regenera con `python scripts/_generar_notebook.py` (las conclusiones están en `scripts/_conclusiones.md`).

## Dashboard web (Netlify)

La versión web, independiente del cuaderno, está en `dashboard/` (HTML estático + `datos.json`).
Para refrescar sus datos: `python scripts/exportar_cuadro_mando.py` y hacer commit/push de `dashboard/datos.json`.
