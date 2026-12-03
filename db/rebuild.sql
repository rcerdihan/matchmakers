-- =====================================================================
--  One-command database rebuild (NFR-08)
--  Drops everything in the public schema and recreates it from the
--  versioned SQL files. Run from the project root:
--
--    docker compose exec -T db psql -U mm_owner -d matchmakers -v ON_ERROR_STOP=1 -f /db/rebuild.sql
-- =====================================================================
\set ON_ERROR_STOP on
SET client_min_messages = warning;

DROP SCHEMA IF EXISTS public CASCADE;
CREATE SCHEMA public;

\echo '== schema'
\i /db/schema_m2.sql
\echo '== roles'
\i /db/roles_m2.sql

\echo '== tables'
SELECT count(*) AS tables FROM information_schema.tables
 WHERE table_schema = 'public' AND table_type = 'BASE TABLE';

-- Optional seed data: add  -v with_seed=1  to the command above.
-- db/seed/seed.sql is produced by  python db/seed/generate_seed.py  (see db/seed/README.md).
\if :{?with_seed}
\echo '== seed data'
\i /db/seed/seed.sql
\endif
