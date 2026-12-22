-- =====================================================================
--  Constraint verification - venues, courts, matches (Ramazan Keskin)
--  Report section 3.3. Every test runs in its own transaction as the
--  application role mm_app and is ROLLED BACK (T6 is rejected at COMMIT),
--  so no test row stays in the database; the last query proves it.
--
--    docker compose exec -T db psql -U mm_app -d matchmakers -f /db/crud/venues_matches_constraint_tests.sql
--
--  Expected: every test prints an ERROR naming the constraint, and the
--  final check prints t | t | t.
-- =====================================================================
\set ON_ERROR_STOP off
\set VERBOSITY default
\set SHOW_CONTEXT never
\pset footer off
SET TimeZone = 'Europe/Istanbul';
SELECT current_user AS connected_as \gset
\echo connected as :connected_as
-- test data: an upcoming scheduled match, its court and organizer; a free player of the same sport
SELECT m.match_id AS up_id, m.court_id AS up_court, m.organizer_id AS up_org,
       to_char(m.starts_at + interval '30 minutes', 'YYYY-MM-DD HH24:MI') AS clash_start
  FROM matches m WHERE m.status = 'scheduled' AND m.starts_at > now() + interval '1 day' ORDER BY m.match_id LIMIT 1 \gset
SELECT v.venue_id AS v1, v.name AS v1_name, v.district AS v1_district FROM venues v WHERE venue_id = 1 \gset
SELECT c.sport_id AS c1_sport, upper(c.name) AS c1_upper FROM courts c WHERE c.venue_id = 1 ORDER BY c.court_id LIMIT 1 \gset
-- a venue whose name has a dotless ı, written in capitals as a Turkish user types it (ı -> I, i -> İ)
SELECT v.name AS v2_name, v.district AS v2_district,
       translate(upper(translate(v.name, 'iı', 'İI')), 'ı', 'I') AS v2_upper,
       translate(v.name, 'ıİ', 'iI') AS v2_ascii
  FROM venues v WHERE v.name LIKE '%ı%' AND v.city = 'İstanbul' AND v.is_active ORDER BY v.venue_id LIMIT 1 \gset
SELECT count(*) AS m_before FROM matches \gset
SELECT count(*) AS v_before FROM venues \gset
SELECT count(*) AS c_before FROM courts \gset

\echo
\echo '[T1] BR-18 matches_court_no_overlap: second match on court' :up_court 'starting 30 minutes after match' :up_id
BEGIN;
INSERT INTO matches (organizer_id, court_id, title, starts_at, ends_at, capacity, court_cost)
VALUES (:up_org, :up_court, 'Clash test', :'clash_start', (:'clash_start')::timestamptz + interval '1 hour', 10, 2000);
ROLLBACK;

\echo
\echo '[T2] BR-08 matches_capacity_chk: capacity 40'
BEGIN;
INSERT INTO matches (organizer_id, court_id, title, starts_at, ends_at, capacity, court_cost)
VALUES (:up_org, :up_court, 'Capacity test', now() + interval '60 days', now() + interval '60 days 1 hour', 40, 2000);
ROLLBACK;

\echo
\echo '[T3] BR-08 matches_time_chk: a 7-hour match'
BEGIN;
INSERT INTO matches (organizer_id, court_id, title, starts_at, ends_at, capacity, court_cost)
VALUES (:up_org, :up_court, 'Duration test', now() + interval '60 days', now() + interval '60 days 7 hours', 10, 2000);
ROLLBACK;

\echo
\echo '[T4] BR-08 matches_skill_chk: min_skill 4 > max_skill 2'
BEGIN;
INSERT INTO matches (organizer_id, court_id, title, starts_at, ends_at, capacity, court_cost, min_skill, max_skill)
VALUES (:up_org, :up_court, 'Skill test', now() + interval '60 days', now() + interval '60 days 1 hour', 10, 2000, 4, 2);
ROLLBACK;

\echo
\echo '[T5] BR-19 matches_cost_chk: court cost 60,000 TL'
BEGIN;
INSERT INTO matches (organizer_id, court_id, title, starts_at, ends_at, capacity, court_cost)
VALUES (:up_org, :up_court, 'Cost test', now() + interval '60 days', now() + interval '60 days 1 hour', 10, 60000);
ROLLBACK;

\echo
\echo '[T6] BR-21 matches_organizer_fk (deferred): a valid match without the organizer participation row, then COMMIT'
BEGIN;
INSERT INTO matches (organizer_id, court_id, title, starts_at, ends_at, capacity, court_cost)
VALUES (:up_org, :up_court, 'Organizer FK test', now() + interval '60 days', now() + interval '60 days 1 hour', 10, 2000)
RETURNING match_id, fee_per_player;
COMMIT;

\echo
\echo '[T7] FR-14 matches_result_chk: a score on a scheduled match'
BEGIN;
UPDATE matches SET score_a = 2, score_b = 1 WHERE match_id = :up_id;
ROLLBACK;

\echo
\echo '[T8] BR-15 matches.court_id ON DELETE RESTRICT: delete court' :up_court 'that has matches'
BEGIN;
DELETE FROM courts WHERE court_id = :up_court;
ROLLBACK;

\echo
\echo '[T9] NFR-03 column privileges: mm_app writes the derived confirmed_count'
BEGIN;
UPDATE matches SET confirmed_count = 0 WHERE match_id = :up_id;
ROLLBACK;

\echo
\echo '[T10] NFR-03 column privileges: mm_app changes a court''s sport'
BEGIN;
UPDATE courts SET sport_id = 2 WHERE court_id = :up_court;
ROLLBACK;

\echo
\echo '[T11] BR-07 venues_name_uq: venue' :'v1_name' 'again in' :v1_district 'in lower case'
BEGIN;
INSERT INTO venues (name, city, district) VALUES (lower(:'v1_name'), 'İstanbul', :'v1_district');
ROLLBACK;

\echo
\echo '[T12] venues_coords_chk: latitude without longitude'
BEGIN;
INSERT INTO venues (name, city, district, latitude) VALUES ('Coordinate Test', 'İstanbul', 'Kadıköy', 40.99);
ROLLBACK;

\echo
\echo '[T13] FR-31 venues_osm_chk: OSM id without the element type'
BEGIN;
INSERT INTO venues (name, city, district, osm_id) VALUES ('OSM Test', 'İstanbul', 'Kadıköy', '123456');
ROLLBACK;

\echo
\echo '[T14] BR-07 courts_name_uq: a second court' :'c1_upper' 'in venue 1'
BEGIN;
INSERT INTO courts (venue_id, sport_id, name) VALUES (1, :c1_sport, :'c1_upper');
ROLLBACK;

\echo
\echo '[T15] BR-07 venues_name_uq with Turkish letters: ' :'v2_name' 'typed as' :'v2_upper' 'and as' :'v2_ascii'
BEGIN;
INSERT INTO venues (name, city, district) VALUES (:'v2_upper', 'İstanbul', :'v2_district');
ROLLBACK;
BEGIN;
INSERT INTO venues (name, city, district) VALUES (:'v2_ascii', 'İstanbul', :'v2_district');
ROLLBACK;

\echo
\echo '[check] row counts unchanged after all tests (matches, venues, courts):'
SELECT (SELECT count(*) FROM matches) = :m_before AS matches_unchanged,
       (SELECT count(*) FROM venues)  = :v_before AS venues_unchanged,
       (SELECT count(*) FROM courts)  = :c_before AS courts_unchanged;
