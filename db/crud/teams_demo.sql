-- =====================================================================
--  teams / team_members CRUD walkthrough with seed data (Regaip Cuma Erdihan)
--  The statements are those of db/crud/teams.sql with the parameters
--  filled in. Everything runs in ONE transaction that is rolled back at
--  the end, so the database is left unchanged.
--
--  Run (as the application role, to show it has enough privileges):
--    docker compose exec -T db psql -U mm_app -d matchmakers -f /db/crud/teams_demo.sql
--  or open the file in DBeaver and use "Execute SQL Script" (Alt+X).
--
--  Players (seed data, football players in Kadıköy without any team):
--    17  Zeren Güneş       -> creates the team, captain
--    440 Zafer Avcı        -> requests, is approved, becomes captain
--    657 Batuhan Altıntaş  -> requests, is rejected
--  Existing team for the read examples: 10 Fenerbahçe Parkı Aslanlar
-- =====================================================================

BEGIN;

-- R1  recruiting football teams in İstanbul with an average level of at least 3
SELECT t.team_id, t.name, t.district, t.max_members,
       COUNT(tm.user_id)             AS active_members,
       round(AVG(ps.skill_level), 1) AS avg_level,
       pp.first_name || ' ' || pp.last_name AS captain
FROM teams t
JOIN team_members tm         ON tm.team_id = t.team_id AND tm.status = 'active'
LEFT JOIN player_sports ps   ON ps.user_id = tm.user_id AND ps.sport_id = t.sport_id
LEFT JOIN player_profiles pp ON pp.user_id = t.captain_id
WHERE t.sport_id = 1 AND t.is_recruiting AND t.city = 'İstanbul'
GROUP BY t.team_id, pp.first_name, pp.last_name
HAVING AVG(ps.skill_level) >= 3
ORDER BY active_members DESC, t.name
LIMIT 5;

-- R2 + R3  team page of team 10
SELECT t.team_id, t.name, s.name AS sport, t.district, t.max_members,
       pp.first_name || ' ' || pp.last_name AS captain
FROM teams t
JOIN sports s                ON s.sport_id = t.sport_id
LEFT JOIN player_profiles pp ON pp.user_id = t.captain_id
WHERE t.team_id = 10;

SELECT tm.user_id, pp.first_name || ' ' || pp.last_name AS player,
       ps.skill_level, pos.name AS preferred_position,
       (tm.user_id = t.captain_id) AS is_captain
FROM team_members tm
JOIN teams t                 ON t.team_id = tm.team_id
LEFT JOIN player_profiles pp ON pp.user_id = tm.user_id
LEFT JOIN player_sports ps   ON ps.user_id = tm.user_id AND ps.sport_id = t.sport_id
LEFT JOIN positions pos      ON pos.position_id = ps.preferred_position_id
WHERE tm.team_id = 10 AND tm.status = 'active'
ORDER BY is_captain DESC, tm.joined_at;

-- C1  user 17 creates "Moda Sahil Spor" (team + captain membership in one statement)
WITH new_team AS (
    INSERT INTO teams (name, sport_id, captain_id, city, district,
                       description, is_recruiting, max_members)
    SELECT 'Moda Sahil Spor', 1, 17, 'İstanbul', 'Kadıköy',
           'Hafta içi akşam halı saha', TRUE, 12
    WHERE EXISTS (SELECT 1 FROM player_sports WHERE user_id = 17 AND sport_id = 1)
    RETURNING team_id, captain_id
)
INSERT INTO team_members (team_id, user_id, status, joined_at)
SELECT team_id, captain_id, 'active', now() FROM new_team
RETURNING team_id, user_id, status;

-- U2  users 440 and 657 request to join
INSERT INTO team_members (team_id, user_id, status, requested_at)
SELECT t.team_id, u.user_id, 'pending', now()
FROM teams t
CROSS JOIN (VALUES (440), (657)) AS u(user_id)
WHERE t.name = 'Moda Sahil Spor' AND t.sport_id = 1
  AND t.is_recruiting
  AND EXISTS (SELECT 1 FROM player_sports ps
              WHERE ps.user_id = u.user_id AND ps.sport_id = t.sport_id)
ON CONFLICT (team_id, user_id) DO UPDATE
SET    status = 'pending', requested_at = now(), joined_at = NULL, ended_at = NULL
WHERE  team_members.status IN ('left', 'rejected', 'expired')
RETURNING team_id, user_id, status;

-- R4  the captain (17) sees the pending requests
SELECT tm.user_id, pp.first_name || ' ' || pp.last_name AS player,
       ps.skill_level, tm.status
FROM team_members tm
JOIN teams t                 ON t.team_id = tm.team_id
LEFT JOIN player_profiles pp ON pp.user_id = tm.user_id
LEFT JOIN player_sports ps   ON ps.user_id = tm.user_id AND ps.sport_id = t.sport_id
WHERE t.name = 'Moda Sahil Spor' AND t.captain_id = 17 AND tm.status = 'pending'
ORDER BY tm.user_id;

-- U3  the captain approves 440 (team row locked first, then capacity checked)
SELECT team_id, max_members FROM teams
WHERE name = 'Moda Sahil Spor' AND captain_id = 17
FOR UPDATE;

UPDATE team_members tm
SET    status = 'active', joined_at = now()
WHERE  tm.team_id = (SELECT team_id FROM teams WHERE name = 'Moda Sahil Spor' AND sport_id = 1)
  AND  tm.user_id = 440
  AND  tm.status  = 'pending'
  AND  tm.requested_at > now() - INTERVAL '14 days'
  AND  EXISTS (SELECT 1 FROM teams t WHERE t.team_id = tm.team_id AND t.captain_id = 17)
  AND  (SELECT COUNT(*) FROM team_members a WHERE a.team_id = tm.team_id AND a.status = 'active')
     < (SELECT max_members FROM teams WHERE team_id = tm.team_id)
RETURNING tm.user_id, tm.status;

-- U4  the captain rejects 657
UPDATE team_members tm
SET    status = 'rejected', ended_at = now()
WHERE  tm.team_id = (SELECT team_id FROM teams WHERE name = 'Moda Sahil Spor' AND sport_id = 1)
  AND  tm.user_id = 657
  AND  tm.status  = 'pending'
  AND  EXISTS (SELECT 1 FROM teams t WHERE t.team_id = tm.team_id AND t.captain_id = 17)
RETURNING tm.user_id, tm.status;

-- U1  the captain edits the team: no longer recruiting, room for 14
UPDATE teams t
SET    description = 'Salı ve perşembe 20:00, Moda', is_recruiting = FALSE, max_members = 14
WHERE  t.name = 'Moda Sahil Spor' AND t.sport_id = 1
  AND  t.captain_id = 17
  AND  14 >= (SELECT COUNT(*) FROM team_members WHERE team_id = t.team_id AND status = 'active')
RETURNING t.team_id, t.is_recruiting, t.max_members;

-- BR-13  the captain tries to leave: the trigger tm_protect_captain rejects it
SAVEPOINT before_leave;
UPDATE team_members
SET    status = 'left', ended_at = now()
WHERE  team_id = (SELECT team_id FROM teams WHERE name = 'Moda Sahil Spor' AND sport_id = 1)
  AND  user_id = 17 AND status = 'active';
ROLLBACK TO SAVEPOINT before_leave;

-- U7  captaincy goes to 440, then U6: 17 can leave
UPDATE teams t
SET    captain_id = 440
WHERE  t.name = 'Moda Sahil Spor' AND t.sport_id = 1
  AND  t.captain_id = 17
  AND  EXISTS (SELECT 1 FROM team_members tm
               WHERE tm.team_id = t.team_id AND tm.user_id = 440 AND tm.status = 'active')
RETURNING t.team_id, t.captain_id;

UPDATE team_members
SET    status = 'left', ended_at = now()
WHERE  team_id = (SELECT team_id FROM teams WHERE name = 'Moda Sahil Spor' AND sport_id = 1)
  AND  user_id = 17 AND status = 'active'
RETURNING user_id, status;

-- R5  membership history of the team (rows are kept, BR-23)
SELECT tm.user_id, pp.first_name || ' ' || pp.last_name AS player, tm.status,
       tm.joined_at IS NOT NULL AS joined, tm.ended_at IS NOT NULL AS ended,
       (t.captain_id = tm.user_id) AS is_captain
FROM team_members tm
JOIN teams t                 ON t.team_id = tm.team_id
LEFT JOIN player_profiles pp ON pp.user_id = tm.user_id
WHERE t.name = 'Moda Sahil Spor' AND t.sport_id = 1
ORDER BY tm.user_id;

-- U8  a request that waited 15 days expires (FR-30, BR-22)
SAVEPOINT before_expiry;
INSERT INTO team_members (team_id, user_id, status, requested_at)
SELECT team_id, 4, 'pending', now() - INTERVAL '15 days'
FROM teams WHERE name = 'Moda Sahil Spor' AND sport_id = 1;

UPDATE team_members
SET    status = 'expired', ended_at = now()
WHERE  status = 'pending'
  AND  requested_at <= now() - INTERVAL '14 days'
RETURNING team_id, user_id, status;
ROLLBACK TO SAVEPOINT before_expiry;

-- U9a  if 440 deleted the account now: no other active member is left, so
--      nobody can take over (0 rows) and U9b would delete the team
UPDATE teams t
SET    captain_id = (SELECT tm.user_id FROM team_members tm
                     WHERE tm.team_id = t.team_id AND tm.status = 'active'
                       AND tm.user_id <> t.captain_id
                     ORDER BY tm.joined_at, tm.user_id
                     LIMIT 1)
WHERE  t.captain_id = 440
  AND  EXISTS (SELECT 1 FROM team_members tm
               WHERE tm.team_id = t.team_id AND tm.status = 'active'
                 AND tm.user_id <> t.captain_id)
RETURNING t.team_id, t.captain_id;

-- D2  the new captain (440) deletes the team; memberships are removed by CASCADE
DELETE FROM teams
WHERE  name = 'Moda Sahil Spor' AND sport_id = 1
  AND  (captain_id = 440
        OR EXISTS (SELECT 1 FROM users a
                   WHERE a.user_id = 440 AND a.role = 'admin' AND a.status = 'active'))
RETURNING team_id, name;

SELECT COUNT(*) AS rows_left_for_deleted_team
FROM team_members
WHERE user_id IN (17, 440, 657);

ROLLBACK;
