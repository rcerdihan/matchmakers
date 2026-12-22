-- =====================================================================
--  CRUD operations for teams and team_members  (Regaip Cuma Erdihan)
--  FR-20 – FR-24, FR-30 · BR-13, BR-14, BR-22, BR-23
--
--  Raw SQL with psycopg named parameters %(name)s. The Flask app loads
--  each statement by its -- @TAG (app/sql.py), so this file is exactly
--  what the routes in app/teams.py execute. Every user value is a bound
--  parameter (NFR-03), and the current user (%(me)s) is part of every
--  WHERE clause that checks ownership (NFR-02). A statement that returns
--  no row means "not allowed or not found" and the route shows an error.
--
--  A runnable walkthrough with real seed data: db/crud/teams_demo.sql
-- =====================================================================


-- ---------------------------------------------------------------------
-- @C1  Create a team (FR-20)
--     The team and the captain's active membership are inserted by ONE
--     statement. teams.captain_id -> team_members is DEFERRABLE, so it
--     is checked at COMMIT, when both rows exist (BR-13).
--     The creator must play the team's sport (BR-14).
--     Duplicate name in the same sport -> unique violation (teams_name_uq,
--     which ignores case and treats I, İ, ı and i alike: name_key).
-- ---------------------------------------------------------------------
WITH new_team AS (
    INSERT INTO teams (name, sport_id, captain_id, city, district,
                       description, is_recruiting, max_members)
    SELECT %(name)s, %(sport_id)s, %(me)s, %(city)s, %(district)s,
           %(description)s, %(is_recruiting)s, %(max_members)s
    WHERE EXISTS (SELECT 1 FROM player_sports
                  WHERE user_id = %(me)s AND sport_id = %(sport_id)s)
    RETURNING team_id, captain_id
)
INSERT INTO team_members (team_id, user_id, status, joined_at)
SELECT team_id, captain_id, 'active', now()
FROM new_team
RETURNING team_id;


-- ---------------------------------------------------------------------
-- @R1  Team search (FR-22): teams of a sport with optional city, district,
--     recruiting-only and average-level filters. The average level is an
--     aggregate over the active members, so its filter is in HAVING, and
--     so is "recruiting only": a full team is not recruiting.
--     Keyset pagination: the next page starts after the (active_members,
--     name) of the last row shown; a name is unique within a sport. A page
--     has 20 teams, and the 21st row only tells that there is a next page.
-- ---------------------------------------------------------------------
SELECT t.team_id, t.name, t.city, t.district, t.is_recruiting, t.max_members,
       COUNT(tm.user_id)             AS active_members,
       round(AVG(ps.skill_level), 1) AS avg_level,
       pp.first_name || ' ' || pp.last_name AS captain
FROM teams t
JOIN team_members tm         ON tm.team_id = t.team_id AND tm.status = 'active'
LEFT JOIN player_sports ps   ON ps.user_id = tm.user_id AND ps.sport_id = t.sport_id
LEFT JOIN player_profiles pp ON pp.user_id = t.captain_id
WHERE t.sport_id = %(sport_id)s
  AND (%(city)s::varchar     IS NULL OR t.city     = %(city)s::varchar)
  AND (%(district)s::varchar IS NULL OR t.district = %(district)s::varchar)
GROUP BY t.team_id, pp.first_name, pp.last_name
HAVING (NOT %(recruiting_only)s::boolean
        OR (t.is_recruiting AND COUNT(tm.user_id) < t.max_members))
   AND (%(min_level)s::numeric IS NULL OR AVG(ps.skill_level) >= %(min_level)s::numeric)
   AND (%(max_level)s::numeric IS NULL OR AVG(ps.skill_level) <= %(max_level)s::numeric)
   AND (%(after_members)s::int IS NULL
        OR (-COUNT(tm.user_id), t.name) > (-%(after_members)s::int, %(after_name)s::varchar))
ORDER BY active_members DESC, t.name
LIMIT 21;


-- ---------------------------------------------------------------------
-- @R2  Team page: team details (FR-21, FR-24)
-- ---------------------------------------------------------------------
SELECT t.team_id, t.name, s.name AS sport, t.city, t.district, t.description,
       t.is_recruiting, t.max_members, t.created_at, t.captain_id,
       pp.first_name || ' ' || pp.last_name AS captain
FROM teams t
JOIN sports s                ON s.sport_id = t.sport_id
LEFT JOIN player_profiles pp ON pp.user_id = t.captain_id
WHERE t.team_id = %(team_id)s;


-- ---------------------------------------------------------------------
-- @R3  Team page: active members with skill level and position (FR-21)
-- ---------------------------------------------------------------------
SELECT tm.user_id, pp.first_name || ' ' || pp.last_name AS player,
       ps.skill_level, pos.name AS preferred_position, tm.joined_at,
       (tm.user_id = t.captain_id) AS is_captain
FROM team_members tm
JOIN teams t                 ON t.team_id = tm.team_id
LEFT JOIN player_profiles pp ON pp.user_id = tm.user_id
LEFT JOIN player_sports ps   ON ps.user_id = tm.user_id AND ps.sport_id = t.sport_id
LEFT JOIN positions pos      ON pos.position_id = ps.preferred_position_id
WHERE tm.team_id = %(team_id)s
  AND tm.status = 'active'
ORDER BY is_captain DESC, tm.joined_at;


-- ---------------------------------------------------------------------
-- @R3b  Team page: former members (left or removed), latest first (FR-24)
--      The profile of a deleted account is gone, so player can be NULL.
-- ---------------------------------------------------------------------
SELECT pp.first_name || ' ' || pp.last_name AS player,
       ps.skill_level, pos.name AS preferred_position, tm.joined_at, tm.ended_at
FROM team_members tm
JOIN teams t                 ON t.team_id = tm.team_id
LEFT JOIN player_profiles pp ON pp.user_id = tm.user_id
LEFT JOIN player_sports ps   ON ps.user_id = tm.user_id AND ps.sport_id = t.sport_id
LEFT JOIN positions pos      ON pos.position_id = ps.preferred_position_id
WHERE tm.team_id = %(team_id)s
  AND tm.status IN ('left', 'removed')
ORDER BY tm.ended_at DESC, tm.user_id;


-- ---------------------------------------------------------------------
-- @R4  Pending join requests of a team, visible to its captain only (FR-23)
--     Requests older than 14 days have expired (BR-22, see U8).
-- ---------------------------------------------------------------------
SELECT tm.user_id, pp.first_name || ' ' || pp.last_name AS player,
       ps.skill_level, tm.requested_at
FROM team_members tm
JOIN teams t                 ON t.team_id = tm.team_id
LEFT JOIN player_profiles pp ON pp.user_id = tm.user_id
LEFT JOIN player_sports ps   ON ps.user_id = tm.user_id AND ps.sport_id = t.sport_id
WHERE tm.team_id = %(team_id)s
  AND t.captain_id = %(me)s
  AND tm.status = 'pending'
  AND tm.requested_at > now() - INTERVAL '14 days'
ORDER BY tm.requested_at;


-- ---------------------------------------------------------------------
-- @R5  My teams and requests, with history (FR-24)
-- ---------------------------------------------------------------------
SELECT t.team_id, t.name, s.name AS sport, tm.status,
       tm.requested_at, tm.joined_at, tm.ended_at,
       (t.captain_id = tm.user_id) AS is_captain
FROM team_members tm
JOIN teams t  ON t.team_id = tm.team_id
JOIN sports s ON s.sport_id = t.sport_id
WHERE tm.user_id = %(me)s
ORDER BY (tm.status = 'active') DESC, tm.requested_at DESC;


-- ---------------------------------------------------------------------
-- @U1  Edit team settings, captain only (FR-21)
--     max_members cannot go below the current number of active members (BR-14).
-- ---------------------------------------------------------------------
UPDATE teams t
SET    name          = %(name)s,
       city          = %(city)s,
       district      = %(district)s,
       description   = %(description)s,
       is_recruiting = %(is_recruiting)s,
       max_members   = %(max_members)s
WHERE  t.team_id    = %(team_id)s
  AND  t.captain_id = %(me)s
  AND  %(max_members)s >= (SELECT COUNT(*) FROM team_members
                           WHERE team_id = t.team_id AND status = 'active')
RETURNING t.team_id;


-- ---------------------------------------------------------------------
-- @U2  Request to join a team (FR-22)  -- creates or reuses the row (BR-23)
--     Only recruiting teams with a free place, of a sport the player plays. A player who left,
--     was rejected or whose request expired can ask again; an active,
--     pending or removed player cannot (the WHERE of DO UPDATE fails).
-- ---------------------------------------------------------------------
INSERT INTO team_members (team_id, user_id, status, requested_at)
SELECT t.team_id, %(me)s, 'pending', now()
FROM teams t
WHERE t.team_id = %(team_id)s
  AND t.is_recruiting
  AND (SELECT COUNT(*) FROM team_members a
       WHERE a.team_id = t.team_id AND a.status = 'active') < t.max_members
  AND EXISTS (SELECT 1 FROM player_sports ps
              WHERE ps.user_id = %(me)s AND ps.sport_id = t.sport_id)
ON CONFLICT (team_id, user_id) DO UPDATE
SET    status = 'pending', requested_at = now(), joined_at = NULL, ended_at = NULL
WHERE  team_members.status IN ('left', 'rejected', 'expired')
RETURNING team_id, user_id, status;


-- ---------------------------------------------------------------------
-- @U3a  Approve a request, captain only (FR-23)  -- ONE TRANSACTION
--     The team row is locked first, so two approvals cannot both take
--     the last free place (BR-14: active members <= max_members).
-- ---------------------------------------------------------------------
-- BEGIN;
SELECT team_id, max_members
FROM teams
WHERE team_id = %(team_id)s AND captain_id = %(me)s
FOR UPDATE;

-- @U3b  approve step 2: activate the request if there is still room and
--     it is not older than 14 days (BR-22)
UPDATE team_members tm
SET    status = 'active', joined_at = now()
WHERE  tm.team_id = %(team_id)s
  AND  tm.user_id = %(user_id)s
  AND  tm.status  = 'pending'
  AND  tm.requested_at > now() - INTERVAL '14 days'
  AND  EXISTS (SELECT 1 FROM teams t
               WHERE t.team_id = tm.team_id AND t.captain_id = %(me)s)
  AND  (SELECT COUNT(*) FROM team_members a
        WHERE a.team_id = tm.team_id AND a.status = 'active')
     < (SELECT max_members FROM teams WHERE team_id = tm.team_id)
RETURNING tm.user_id, tm.status, tm.joined_at;
-- COMMIT;


-- ---------------------------------------------------------------------
-- @U4  Reject a request, captain only (FR-23)
-- ---------------------------------------------------------------------
UPDATE team_members tm
SET    status = 'rejected', ended_at = now()
WHERE  tm.team_id = %(team_id)s
  AND  tm.user_id = %(user_id)s
  AND  tm.status  = 'pending'
  AND  EXISTS (SELECT 1 FROM teams t
               WHERE t.team_id = tm.team_id AND t.captain_id = %(me)s)
RETURNING tm.user_id, tm.status;


-- ---------------------------------------------------------------------
-- @U5  Remove a member, captain only (FR-23). A removed player cannot
--     request again (U2). The captain cannot remove himself: the trigger
--     tm_protect_captain rejects it (BR-13).
-- ---------------------------------------------------------------------
UPDATE team_members tm
SET    status = 'removed', ended_at = now()
WHERE  tm.team_id = %(team_id)s
  AND  tm.user_id = %(user_id)s
  AND  tm.status  = 'active'
  AND  EXISTS (SELECT 1 FROM teams t
               WHERE t.team_id = tm.team_id AND t.captain_id = %(me)s)
RETURNING tm.user_id, tm.status;


-- ---------------------------------------------------------------------
-- @U6  Leave a team (FR-23). For the captain the trigger
--     tm_protect_captain raises an error: transfer captaincy first (BR-13).
-- ---------------------------------------------------------------------
UPDATE team_members
SET    status = 'left', ended_at = now()
WHERE  team_id = %(team_id)s
  AND  user_id = %(me)s
  AND  status  = 'active'
RETURNING user_id, status;


-- ---------------------------------------------------------------------
-- @U7  Transfer captaincy to another active member (FR-21, BR-13)
--     The same statement posts a system message in the team room (FR-26).
-- ---------------------------------------------------------------------
WITH moved AS (
    UPDATE teams t
    SET    captain_id = %(new_captain)s
    WHERE  t.team_id    = %(team_id)s
      AND  t.captain_id = %(me)s
      AND  %(new_captain)s::bigint <> %(me)s::bigint
      AND  EXISTS (SELECT 1 FROM team_members tm
                   WHERE tm.team_id = t.team_id
                     AND tm.user_id = %(new_captain)s
                     AND tm.status  = 'active')
    RETURNING t.team_id, t.captain_id
), note AS (
    INSERT INTO messages (team_id, kind, body)
    SELECT mv.team_id, 'system',
           'Takım kaptanlığı ' || pp.first_name || ' ' || pp.last_name || ' adlı oyuncuya devredildi.'
    FROM   moved mv
    JOIN   player_profiles pp ON pp.user_id = mv.captain_id
)
SELECT team_id, captain_id FROM moved;


-- ---------------------------------------------------------------------
-- @U8  Expire join requests older than 14 days (FR-30, BR-22)
--     Idempotent maintenance statement: 'flask --app app teams
--     expire-requests' (scheduler) or the admin button on /teams.
-- ---------------------------------------------------------------------
UPDATE team_members
SET    status = 'expired', ended_at = now()
WHERE  status = 'pending'
  AND  requested_at <= now() - INTERVAL '14 days'
RETURNING team_id, user_id;


-- ---------------------------------------------------------------------
-- @U9a  Leave every team when an account is deleted (FR-30, FR-04, BR-22)
--     -- FOUR STATEMENTS, ONE TRANSACTION, before the account is anonymized
--     (app/teams.py: leave_all_teams). Step 1: every team the user captains
--     goes to its longest-serving other active member, with a system
--     message in the team room (FR-26).
-- ---------------------------------------------------------------------
WITH moved AS (
    UPDATE teams t
    SET    captain_id = (SELECT tm.user_id FROM team_members tm
                         WHERE tm.team_id = t.team_id AND tm.status = 'active'
                           AND tm.user_id <> t.captain_id
                         ORDER BY tm.joined_at, tm.user_id
                         LIMIT 1)
    WHERE  t.captain_id = %(me)s
      AND  EXISTS (SELECT 1 FROM team_members tm
                   WHERE tm.team_id = t.team_id AND tm.status = 'active'
                     AND tm.user_id <> t.captain_id)
    RETURNING t.team_id, t.captain_id
), note AS (
    INSERT INTO messages (team_id, kind, body)
    SELECT mv.team_id, 'system',
           'Kaptan hesabını sildi, takım kaptanlığı ' || pp.first_name || ' ' || pp.last_name || ' adlı oyuncuya geçti.'
    FROM   moved mv
    JOIN   player_profiles pp ON pp.user_id = mv.captain_id
)
SELECT team_id, captain_id FROM moved;

-- @U9b  step 2: a team with no other active member is deleted
DELETE FROM teams
WHERE  captain_id = %(me)s
RETURNING team_id, name;

-- @U9c  step 3: active memberships become history
UPDATE team_members
SET    status = 'left', ended_at = now()
WHERE  user_id = %(me)s
  AND  status  = 'active'
RETURNING team_id;

-- @U9d  step 4: open requests are cancelled (same rule as D1)
DELETE FROM team_members
WHERE  user_id = %(me)s
  AND  status  = 'pending'
RETURNING team_id;


-- ---------------------------------------------------------------------
-- @D1  Cancel my own pending request (FR-22)
--     A pending request has no history yet, so the row is deleted.
-- ---------------------------------------------------------------------
DELETE FROM team_members
WHERE  team_id = %(team_id)s
  AND  user_id = %(me)s
  AND  status  = 'pending'
RETURNING team_id, user_id;


-- ---------------------------------------------------------------------
-- @D2  Delete a team: its captain, or an admin for any team (FR-21)
--     ON DELETE CASCADE removes its memberships and team-room messages.
-- ---------------------------------------------------------------------
DELETE FROM teams
WHERE  team_id = %(team_id)s
  AND  (captain_id = %(me)s
        OR EXISTS (SELECT 1 FROM users a
                   WHERE a.user_id = %(me)s AND a.role = 'admin' AND a.status = 'active'))
RETURNING team_id, name;
