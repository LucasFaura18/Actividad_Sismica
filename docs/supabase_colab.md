# Supabase + Colab

PostgreSQL de Docker sigue siendo el del pipeline. Supabase es copia para el notebook.

1. SQL Editor: `sql/supabase_schema.sql` (o 001–004) + `sql/supabase_lectura_colab.sql`
2. En `.env`: `SUPABASE_DB_URL` (URI Direct de Postgres)
3. `pip install -r scripts/requirements-analisis.txt`
4. `python scripts/sincronizar_supabase.py`
5. Colab Secrets: `SUPABASE_URL` + `SUPABASE_KEY` (`service_role` / `sb_secret_...`)
6. Notebook: `notebooks/cuadro_mando_colab.ipynb`
