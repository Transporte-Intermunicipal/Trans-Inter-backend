-- =====================================================================
-- Trans-Inter · 00_instalar_todo.sql
-- Script maestro: instala el esquema completo de PostgreSQL desde cero.
--
-- USO (desde la carpeta bd/sql/, sobre una base de datos VACIA):
--   psql -h localhost -U postgres -d trans_inter -f 00_instalar_todo.sql
--
-- Aborta ante el primer error (ON_ERROR_STOP). Todo corre en UNA transaccion:
-- si algo falla, no queda una base a medias. \ir resuelve las rutas relativas
-- a este archivo, asi que funciona sin importar desde donde se lance psql.
--
-- Requisitos: PostgreSQL con psql. Probado en PostgreSQL 16.15 y 19.0 (no se probo en 14, 15, 17 ni 18).
-- Debe poder crearse la extension btree_gist (viene con PostgreSQL; basta ser dueño de la base).
-- Despues de instalar, verifica con:  psql -d trans_inter -f 06_validaciones_smoke.sql
-- =====================================================================

\set ON_ERROR_STOP on
\encoding UTF8

\echo '>> Trans-Inter: iniciando instalacion...'

BEGIN;

SET LOCAL timezone = 'UTC';

\echo '>> [1/5] Esquema N1 (19 tablas)'
\ir 01_esquema_n1.sql

\echo '>> [2/5] Restricciones N1 (indices unicos parciales, exclusiones, triggers)'
\ir 02_restricciones_n1.sql

\echo '>> [3/5] Esquema y reglas N2 (5 tablas)'
\ir 03_esquema_y_reglas_n2.sql

\echo '>> [4/5] Funciones y vistas'
\ir 04_funciones_y_vistas.sql

\echo '>> [5/5] Semillas iniciales'
\ir 05_semillas_iniciales.sql

COMMIT;

\echo '>> Instalacion completada. Verifica con: psql -d <base> -f 06_validaciones_smoke.sql'
