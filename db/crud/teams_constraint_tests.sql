-- =====================================================================
--  Constraint verification - teams, team_members
--  Report section 3.3 (Regaip Cuma Erdihan's tables). Every test runs in
--  its own transaction as the application role mm_app and is ROLLED BACK
--  (T3 is rejected at COMMIT), so no test row stays in the database; the
--  last query proves it.
--
--    docker compose exec -T db psql -U mm_app -d matchmakers -f /db/crud/teams_constraint_tests.sql
--
--  Expected: T1-T10 print an ERROR naming the constraint or the trigger,
--  T11 and T12 show the statement-level rules (0 rows) and the cascade,
--  and the final check prints t | t | t.
-- =====================================================================
\set ON_ERROR_STOP off
\set VERBOSITY default
\set SHOW_CONTEXT never
\pset footer off
SET TimeZone = 'Europe/Istanbul';
SELECT current_user AS connected_as \gset
\echo connected as :connected_as
-- test data: the team with the most pending requests, its captain, one active member
-- and a football player who has no row in that team
SELECT t.team_id AS t_id, t.name AS t_name, t.sport_id AS t_sport, t.captain_id AS t_cap
  FROM teams t
 ORDER BY (SELECT count(*) FROM team_members m WHERE m.team_id = t.team_id AND m.status = 'pending') DESC, t.team_id
 LIMIT 1 \gset
SELECT user_id AS t_member FROM team_members
 WHERE team_id = :t_id AND status = 'active' AND user_id <> :t_cap ORDER BY user_id LIMIT 1 \gset
SELECT ps.user_id AS outsider FROM player_sports ps
 WHERE ps.sport_id = :t_sport
   AND NOT EXISTS (SELECT 1 FROM team_members m WHERE m.team_id = :t_id AND m.user_id = ps.user_id)
 ORDER BY ps.user_id LIMIT 1 \gset
\echo team :t_id :t_name ', captain' :t_cap ', member' :t_member ', outsider' :outsider
SELECT count(*) AS t_before FROM teams \gset
SELECT count(*) AS tm_before FROM team_members \gset
SELECT count(*) AS msg_before FROM messages \gset

\echo
\echo '[T1] BR-14 teams_name_uq: the same team name in lower case with i and ı swapped, same sport'
BEGIN;
WITH t AS (
    INSERT INTO teams (name, sport_id, captain_id, city)
    VALUES (translate(lower(:'t_name'), 'iı', 'ıi'), :t_sport, :outsider, 'İstanbul') RETURNING team_id, captain_id)
INSERT INTO team_members (team_id, user_id, status, joined_at) SELECT team_id, captain_id, 'active', now() FROM t;
ROLLBACK;

\echo
\echo '[T2] BR-14 teams_max_members_chk: a team of 50'
BEGIN;
INSERT INTO teams (name, sport_id, captain_id, city, max_members)
VALUES ('Elli Kişilik Takım', :t_sport, :outsider, 'İstanbul', 50);
ROLLBACK;

\echo
\echo '[T3] BR-13 teams_captain_fk (deferred): a team whose captain has no membership row, rejected at COMMIT'
BEGIN;
INSERT INTO teams (name, sport_id, captain_id, city)
VALUES ('Kaptansız Takım', :t_sport, :outsider, 'İstanbul') RETURNING team_id, captain_id;
COMMIT;

\echo
\echo '[T4] FR-22 tm_status_chk / tm_dates_chk: status ''banned'' (no date rule allows it either)'
BEGIN;
INSERT INTO team_members (team_id, user_id, status) VALUES (:t_id, :outsider, 'banned');
ROLLBACK;

\echo
\echo '[T5] BR-23 tm_dates_chk: an active member without a joined_at date'
BEGIN;
INSERT INTO team_members (team_id, user_id, status) VALUES (:t_id, :outsider, 'active');
ROLLBACK;

\echo
\echo '[T6] BR-23 tm_order_chk: joined a day before the request'
BEGIN;
INSERT INTO team_members (team_id, user_id, status, requested_at, joined_at)
VALUES (:t_id, :outsider, 'active', now(), now() - interval '1 day');
ROLLBACK;

\echo
\echo '[T7] PRIMARY KEY (team_id, user_id): a second row for an existing member'
BEGIN;
INSERT INTO team_members (team_id, user_id) VALUES (:t_id, :t_member);
ROLLBACK;

\echo
\echo '[T8] team_members_user_id_fkey: a request by user 999999, who does not exist'
BEGIN;
INSERT INTO team_members (team_id, user_id) VALUES (:t_id, 999999);
ROLLBACK;

\echo
\echo '[T9] BR-13 trigger tm_protect_captain: the captain leaves the team'
BEGIN;
UPDATE team_members SET status = 'left', ended_at = now()
WHERE team_id = :t_id AND user_id = :t_cap;
ROLLBACK;

\echo
\echo '[T10] teams_sport_id_fkey: a team for sport 999'
BEGIN;
INSERT INTO teams (name, sport_id, captain_id, city) VALUES ('Hayalet Takım', 999, :outsider, 'İstanbul');
ROLLBACK;

\echo
\echo '[T11] BR-14 in the statements: U1 with max_members below the active members, U2 by a removed player -> 0 rows'
BEGIN;
SELECT count(*) AS active_members FROM team_members WHERE team_id = :t_id AND status = 'active';
UPDATE teams t SET max_members = 2
WHERE t.team_id = :t_id AND t.captain_id = :t_cap
  AND 2 >= (SELECT count(*) FROM team_members WHERE team_id = t.team_id AND status = 'active')
RETURNING t.team_id;
UPDATE team_members SET status = 'removed', ended_at = now()
WHERE team_id = :t_id AND user_id = :t_member;
INSERT INTO team_members (team_id, user_id, status, requested_at)
SELECT t.team_id, :t_member, 'pending', now() FROM teams t WHERE t.team_id = :t_id
ON CONFLICT (team_id, user_id) DO UPDATE
SET status = 'pending', requested_at = now(), joined_at = NULL, ended_at = NULL
WHERE team_members.status IN ('left', 'rejected', 'expired')
RETURNING team_id, user_id, status;
ROLLBACK;

\echo
\echo '[T12] FR-21 ON DELETE CASCADE: deleting the team deletes its memberships and team-room messages'
BEGIN;
SELECT (SELECT count(*) FROM team_members WHERE team_id = :t_id) AS memberships,
       (SELECT count(*) FROM messages     WHERE team_id = :t_id) AS room_messages;
DELETE FROM teams WHERE team_id = :t_id AND captain_id = :t_cap RETURNING team_id, name;
SELECT (SELECT count(*) FROM team_members WHERE team_id = :t_id) AS memberships,
       (SELECT count(*) FROM messages     WHERE team_id = :t_id) AS room_messages;
ROLLBACK;

\echo
\echo '[check] nothing was left behind: teams, team_members and messages have their old row counts'
SELECT (SELECT count(*) FROM teams)        = :t_before   AS teams_unchanged,
       (SELECT count(*) FROM team_members) = :tm_before  AS members_unchanged,
       (SELECT count(*) FROM messages)     = :msg_before AS messages_unchanged;
