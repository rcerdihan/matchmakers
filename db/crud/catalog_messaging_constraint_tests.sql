-- =====================================================================
--  Constraint verification - sports, positions, messages (Eren Yahya Yöndeş)
--  Report section 3.3. Every test runs in its own transaction as the
--  application role mm_app and is ROLLED BACK, so no test row stays in
--  the database; the last query proves it.
--
--    docker compose exec -T db psql -U mm_app -d matchmakers -f /db/crud/catalog_messaging_constraint_tests.sql
--
--  Expected: T1-T12 print an ERROR naming the constraint (T9 names the
--  column type), T13 and T14 show what the referential actions do, and
--  the final check prints t | t | t.
-- =====================================================================
\set ON_ERROR_STOP off
\set VERBOSITY default
\set SHOW_CONTEXT never
\pset footer off
SET TimeZone = 'Europe/Istanbul';
SELECT current_user AS connected_as \gset
\echo connected as :connected_as
-- test data: a match with its organizer, a team with its captain, a player who prefers a football position
SELECT match_id AS m_id, organizer_id AS m_org FROM matches WHERE status = 'scheduled' ORDER BY match_id LIMIT 1 \gset
SELECT team_id AS t_id, captain_id AS t_cap FROM teams ORDER BY team_id LIMIT 1 \gset
SELECT count(*) AS s_before FROM sports \gset
SELECT count(*) AS p_before FROM positions \gset
SELECT count(*) AS msg_before FROM messages \gset

\echo
\echo '[T1] BR-05 sports_name_uq: a second sport called FOOTBALL (case-insensitive)'
BEGIN;
INSERT INTO sports (name, default_team_size) VALUES ('FOOTBALL', 7);
ROLLBACK;

\echo
\echo '[T2] BR-05 sports_team_size_chk: default team size 12'
BEGIN;
INSERT INTO sports (name, default_team_size) VALUES ('Rugby', 12);
ROLLBACK;

\echo
\echo '[T3] BR-05 positions_code_uq: a second GK position for football'
BEGIN;
INSERT INTO positions (sport_id, code, name) VALUES (1, 'GK', 'Keeper');
ROLLBACK;

\echo
\echo '[T4] FR-07 positions_sport_id_fkey: a position for sport 999, which does not exist'
BEGIN;
INSERT INTO positions (sport_id, code, name) VALUES (999, 'X', 'Nobody');
ROLLBACK;

\echo
\echo '[T5] ON DELETE RESTRICT: deleting football, which courts, teams and players use'
BEGIN;
DELETE FROM sports WHERE sport_id = 1;
ROLLBACK;

\echo
\echo '[T6] BR-24 msg_room_chk: one message in a match room AND a team room'
BEGIN;
INSERT INTO messages (match_id, team_id, sender_id, body) VALUES (:m_id, :t_id, :m_org, 'both rooms');
ROLLBACK;

\echo
\echo '[T7] BR-24 msg_system_chk: a system message that has a sender'
BEGIN;
INSERT INTO messages (match_id, sender_id, kind, body) VALUES (:m_id, :m_org, 'system', 'fake system message');
ROLLBACK;

\echo
\echo '[T8] BR-24 msg_body_chk: an empty message'
BEGIN;
INSERT INTO messages (match_id, sender_id, body) VALUES (:m_id, :m_org, '');
ROLLBACK;

\echo
\echo '[T9] NFR-01 body VARCHAR(1000): a message of 1001 characters'
BEGIN;
INSERT INTO messages (match_id, sender_id, body) VALUES (:m_id, :m_org, repeat('a', 1001));
ROLLBACK;

\echo
\echo '[T10] FR-27 msg_self_chk: a private message to oneself'
BEGIN;
INSERT INTO messages (team_id, sender_id, recipient_id, body) VALUES (:t_id, :t_cap, :t_cap, 'note to self');
ROLLBACK;

\echo
\echo '[T11] msg_kind_chk: kind ''bot'''
BEGIN;
INSERT INTO messages (match_id, sender_id, kind, body) VALUES (:m_id, :m_org, 'bot', 'hello');
ROLLBACK;

\echo
\echo '[T12] FR-27 msg_deleted_chk: deleted before it was written'
BEGIN;
UPDATE messages SET deleted_at = created_at - interval '1 minute'
WHERE message_id = (SELECT min(message_id) FROM messages WHERE kind = 'user');
ROLLBACK;

\echo
\echo '[T13] BR-06 deleting the Goalkeeper position of football: ps_position_fk sets only the preference to NULL'
BEGIN;
SELECT count(*) AS football_players, count(*) FILTER (WHERE preferred_position_id = 1) AS preferring_gk,
       count(*) FILTER (WHERE preferred_position_id IS NULL) AS without_preference
FROM player_sports WHERE sport_id = 1;
DELETE FROM positions WHERE position_id = 1 RETURNING position_id, code, name;
SELECT count(*) AS football_players, count(*) FILTER (WHERE preferred_position_id = 1) AS preferring_gk,
       count(*) FILTER (WHERE preferred_position_id IS NULL) AS without_preference
FROM player_sports WHERE sport_id = 1;
ROLLBACK;

\echo
\echo '[T14] FR-07 ON DELETE CASCADE: deleting a new, unused sport also deletes its positions'
BEGIN;
WITH s AS (INSERT INTO sports (name, default_team_size) VALUES ('Handball', 7) RETURNING sport_id)
INSERT INTO positions (sport_id, code, name)
SELECT sport_id, v.code, v.name FROM s, (VALUES ('GK', 'Goalkeeper'), ('PV', 'Pivot')) AS v(code, name)
RETURNING position_id, code;
DELETE FROM sports WHERE name = 'Handball' RETURNING sport_id, name;
SELECT count(*) AS handball_positions_left FROM positions p
WHERE NOT EXISTS (SELECT 1 FROM sports s WHERE s.sport_id = p.sport_id);
ROLLBACK;

\echo
\echo '[check] nothing was left behind: sports, positions and messages have their old row counts'
SELECT (SELECT count(*) FROM sports)    = :s_before   AS sports_unchanged,
       (SELECT count(*) FROM positions) = :p_before   AS positions_unchanged,
       (SELECT count(*) FROM messages)  = :msg_before AS messages_unchanged;
