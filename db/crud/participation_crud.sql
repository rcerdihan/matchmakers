-- =====================================================================
--  Raw SQL CRUD - Participation & skills (Yusuf Cavus)
--  Tables: player_sports (FR-15), match_participants (FR-16 – FR-18, FR-28)
--
--  Every statement uses named placeholders (%(name)s) exactly as psycopg
--  binds them from Flask (NFR-03): user input is never concatenated.
--  Ownership is enforced inside the SQL (WHERE user_id = %(user_id)s),
--  so changing an id in a URL cannot touch another player's rows (NFR-02).
--
--  Demo: runs every statement through psycopg as mm_app, then rolls back:
--    python db/crud/participation_crud_demo.py
-- =====================================================================


-- =====================================================================
--  A. player_sports - full CRUD (FR-15)
-- =====================================================================

-- @C-PS-1  CREATE: a player adds a sport with level, optional preferred
--          position and "looking for a team" flag.
--          PK (user_id, sport_id) rejects a second entry for the same sport;
--          ps_skill_chk rejects levels outside 1-5 and the composite FK
--          (sport_id, preferred_position_id) rejects a position of another
--          sport (BR-06).
INSERT INTO player_sports (user_id, sport_id, skill_level, preferred_position_id, looking_for_team)
VALUES (%(user_id)s, %(sport_id)s, %(skill_level)s, %(position_id)s, %(looking_for_team)s)
RETURNING user_id, sport_id, skill_level, preferred_position_id, looking_for_team, created_at;

-- @R-PS-1  READ: "my sports" list with sport and position names.
SELECT s.sport_id, s.name AS sport, ps.skill_level,
       p.name AS preferred_position, ps.looking_for_team, ps.created_at
FROM player_sports ps
JOIN sports s         ON s.sport_id = ps.sport_id
LEFT JOIN positions p ON p.position_id = ps.preferred_position_id
WHERE ps.user_id = %(user_id)s
ORDER BY s.name;

-- @U-PS-1  UPDATE: the player edits level, preferred position and flag of
--          one of their own sports. 0 rows -> the sport is not in the profile.
UPDATE player_sports
   SET skill_level           = %(skill_level)s,
       preferred_position_id = %(position_id)s,
       looking_for_team      = %(looking_for_team)s
 WHERE user_id  = %(user_id)s
   AND sport_id = %(sport_id)s
RETURNING user_id, sport_id, skill_level, preferred_position_id, looking_for_team;

-- @D-PS-1  DELETE: the player removes a sport from their profile.
--          Refused while the player still has an upcoming confirmed
--          participation in that sport (otherwise BR-11 would be broken
--          for a match they are already booked into).
DELETE FROM player_sports ps
 WHERE ps.user_id  = %(user_id)s
   AND ps.sport_id = %(sport_id)s
   AND NOT EXISTS (
         SELECT 1
           FROM match_participants mp
           JOIN matches m ON m.match_id = mp.match_id
           JOIN courts  c ON c.court_id = m.court_id
          WHERE mp.user_id  = ps.user_id
            AND mp.status   = 'confirmed'
            AND c.sport_id  = ps.sport_id
            AND m.status    = 'scheduled'
            AND m.starts_at > now())
RETURNING user_id, sport_id;


-- =====================================================================
--  B. match_participants - join / read / guests / leave
--     (FR-16, FR-28, FR-17; BR-09, BR-10, BR-11, BR-25; NFR-06, NFR-07)
--
--  Join and guest changes run in ONE transaction with a fixed lock order:
--  first the match row (SELECT ... FOR UPDATE), so concurrent requests for
--  the last spot are serialized; the trigger mp_confirmed_count then keeps
--  matches.confirmed_count = sum(1 + guest_count) and its CHECK
--  (confirmed_count <= capacity) rejects any overflow.
-- =====================================================================

-- @C-MP-1a  JOIN step 1: lock the match row and read what the checks need.
SELECT m.match_id, m.status, m.starts_at, m.ends_at, m.capacity, m.confirmed_count,
       m.min_skill, m.max_skill, c.sport_id
  FROM matches m
  JOIN courts c ON c.court_id = m.court_id
 WHERE m.match_id = %(match_id)s
   FOR UPDATE OF m;

-- @C-MP-1b  JOIN step 2: one statement that inserts the participation only
--           if every rule of FR-16 / BR-11 holds; it returns 0 rows when a
--           rule fails (the application then reports which one).
--           - match is scheduled and in the future
--           - enough free spots for the player + guests (BR-10, FR-28)
--           - the player has the match's sport and fits the skill range
--             (guests use the host's level, FR-28)
--           - no overlapping confirmed match of the same player (BR-11)
--           - a chosen position belongs to the match's sport (BR-12)
--           - a player who brings guests confirms that they are responsible
--             for guests under 18 (BR-25, FR-28): guests_ok must be true
--           Re-joining after "left" reactivates the same row; a
--           "removed" player cannot come back (BR-09).
INSERT INTO match_participants AS mp (match_id, user_id, status, guest_count, guest_note, position_id)
SELECT m.match_id, %(user_id)s, 'confirmed', %(guest_count)s, %(guest_note)s, %(position_id)s
  FROM matches m
  JOIN courts c         ON c.court_id = m.court_id
  JOIN player_sports ps ON ps.user_id = %(user_id)s AND ps.sport_id = c.sport_id
 WHERE m.match_id = %(match_id)s
   AND m.status   = 'scheduled'
   AND m.starts_at > now()
   AND m.capacity - m.confirmed_count >= 1 + %(guest_count)s
   AND (%(guest_count)s = 0 OR %(guests_ok)s)
   AND (m.min_skill IS NULL OR ps.skill_level BETWEEN m.min_skill AND m.max_skill)
   AND (%(position_id)s::int IS NULL OR EXISTS (
          SELECT 1 FROM positions p
           WHERE p.position_id = %(position_id)s AND p.sport_id = c.sport_id))
   AND NOT EXISTS (
          SELECT 1
            FROM match_participants o
            JOIN matches om ON om.match_id = o.match_id
           WHERE o.user_id  = %(user_id)s
             AND o.status   = 'confirmed'
             AND om.status  = 'scheduled'
             AND om.match_id <> m.match_id
             AND tstzrange(om.starts_at, om.ends_at, '[)') && tstzrange(m.starts_at, m.ends_at, '[)'))
ON CONFLICT (match_id, user_id) DO UPDATE
   SET status      = 'confirmed',
       guest_count = EXCLUDED.guest_count,
       guest_note  = EXCLUDED.guest_note,
       position_id = EXCLUDED.position_id,
       team_side   = NULL,
       attended    = NULL,
       joined_at   = now()
 WHERE mp.status = 'left'
RETURNING mp.match_id, mp.user_id, mp.status, mp.guest_count, mp.joined_at;

-- @R-MP-1  READ: participants of a match page (FR-12, FR-16), with their
--          level in the match's sport, position, guests and side.
SELECT mp.user_id,
       pp.first_name || ' ' || pp.last_name AS player,
       ps.skill_level,
       p.name AS position,
       mp.guest_count, mp.guest_note, mp.team_side,
       (mp.user_id = m.organizer_id) AS is_organizer,
       mp.joined_at
  FROM match_participants mp
  JOIN matches m               ON m.match_id = mp.match_id
  JOIN courts c                ON c.court_id = m.court_id
  LEFT JOIN player_profiles pp ON pp.user_id = mp.user_id
  LEFT JOIN player_sports ps   ON ps.user_id = mp.user_id AND ps.sport_id = c.sport_id
  LEFT JOIN positions p        ON p.position_id = mp.position_id
 WHERE mp.match_id = %(match_id)s
   AND mp.status   = 'confirmed'
 ORDER BY is_organizer DESC, mp.joined_at;

-- @R-MP-2  READ: "my matches" - upcoming and past matches of a player (FR-19).
SELECT m.match_id, m.title, s.name AS sport, v.name AS venue, v.district,
       m.starts_at, m.status AS match_status, mp.status AS my_status,
       mp.guest_count, mp.team_side, mp.attended, m.score_a, m.score_b,
       (m.starts_at > now()) AS is_upcoming
  FROM match_participants mp
  JOIN matches m ON m.match_id = mp.match_id
  JOIN courts  c ON c.court_id = m.court_id
  JOIN venues  v ON v.venue_id = c.venue_id
  JOIN sports  s ON s.sport_id = c.sport_id
 WHERE mp.user_id = %(user_id)s
 ORDER BY m.starts_at DESC
 LIMIT 50;

-- @U-MP-1  UPDATE: change +1 guests later, before the match starts (FR-28).
--          Run after @C-MP-1a (match row locked). The free-spot check uses
--          the difference to the current guest count; the trigger updates
--          confirmed_count and its CHECK is the final guard (BR-10).
--          Keeping or adding guests needs the responsibility confirmation
--          for guests under 18 again (guests_ok, BR-25).
UPDATE match_participants mp
   SET guest_count = %(guest_count)s,
       guest_note  = CASE WHEN %(guest_count)s = 0 THEN NULL ELSE %(guest_note)s END
  FROM matches m
 WHERE mp.match_id = m.match_id
   AND mp.match_id = %(match_id)s
   AND mp.user_id  = %(user_id)s
   AND mp.status   = 'confirmed'
   AND m.status    = 'scheduled'
   AND m.starts_at > now()
   AND m.capacity - m.confirmed_count >= %(guest_count)s - mp.guest_count
   AND (%(guest_count)s = 0 OR %(guests_ok)s)
RETURNING mp.match_id, mp.user_id, mp.guest_count, mp.guest_note;

-- @U-MP-2  UPDATE (soft delete): leave a match before it starts (FR-17).
--          The row is kept with status 'left' (BR-09); guests leave with the
--          host (guest_count -> 0) and the trigger frees all their spots.
--          The organizer cannot leave their own match (BR-21).
UPDATE match_participants mp
   SET status      = 'left',
       guest_count = 0,
       guest_note  = NULL,
       team_side   = NULL
  FROM matches m
 WHERE mp.match_id = m.match_id
   AND mp.match_id = %(match_id)s
   AND mp.user_id  = %(user_id)s
   AND mp.status   = 'confirmed'
   AND m.status    = 'scheduled'
   AND m.starts_at > now()
   AND m.organizer_id <> mp.user_id
RETURNING mp.match_id, mp.user_id, mp.status;

-- Note: participation rows are never hard-deleted by players; they are
-- removed only together with their match (ON DELETE CASCADE, BR-15).


-- =====================================================================
--  C. match_participants - organizer actions (FR-18; BR-09, BR-12, BR-21)
--     Every statement joins matches with organizer_id = %(user_id)s, so
--     only the organizer of the match can run it: for anybody else it
--     reads or changes 0 rows (NFR-02).
-- =====================================================================

-- @R-MP-3  READ: line-up page of the organizer. All confirmed players with
--          their level in the match's sport, guests, side and attendance,
--          plus a suggested side. Guests play on their host's side with the
--          host's level (FR-28), so a player and the guests are dealt as one
--          group: groups with guests first, then by level, each to the side
--          with the lower sum of levels that still has room (a side takes
--          half of the people). The recursive CTE deals one group per step
--          and carries the people and level sums of both sides.
--          suggested_people / suggested_total are those sums per side.
WITH RECURSIVE r AS (
    SELECT mp.user_id,
           pp.first_name || ' ' || pp.last_name AS player,
           COALESCE(ps.skill_level, 3)::int AS level,
           mp.guest_count, mp.guest_note, mp.team_side, mp.attended,
           (mp.user_id = m.organizer_id) AS is_organizer,
           1 + mp.guest_count AS people,
           (SUM(1 + mp.guest_count) OVER () + 1) / 2 AS half,
           ROW_NUMBER() OVER (ORDER BY mp.guest_count DESC, COALESCE(ps.skill_level, 3) DESC,
                                       mp.joined_at, mp.user_id) AS pick
      FROM match_participants mp
      JOIN matches m               ON m.match_id = mp.match_id
      JOIN courts c                ON c.court_id = m.court_id
      LEFT JOIN player_profiles pp ON pp.user_id = mp.user_id
      LEFT JOIN player_sports ps   ON ps.user_id = mp.user_id AND ps.sport_id = c.sport_id
     WHERE mp.match_id    = %(match_id)s
       AND m.organizer_id = %(user_id)s
       AND mp.status      = 'confirmed'
), deal (pick, side, people_a, level_a, people_b, level_b) AS (
    SELECT 0::bigint, NULL::text, 0, 0, 0, 0
    UNION ALL
    SELECT r.pick, n.side,
           d.people_a + CASE n.side WHEN 'A' THEN r.people ELSE 0 END,
           d.level_a  + CASE n.side WHEN 'A' THEN r.people * r.level ELSE 0 END,
           d.people_b + CASE n.side WHEN 'B' THEN r.people ELSE 0 END,
           d.level_b  + CASE n.side WHEN 'B' THEN r.people * r.level ELSE 0 END
      FROM deal d
      JOIN r ON r.pick = d.pick + 1
     CROSS JOIN LATERAL (SELECT CASE WHEN (d.people_a + r.people > r.half, d.level_a, d.people_a)
                                       <= (d.people_b + r.people > r.half, d.level_b, d.people_b)
                                     THEN 'A' ELSE 'B' END AS side) n
)
SELECT r.*, d.side AS suggested_side,
       SUM(r.people)           OVER (PARTITION BY d.side) AS suggested_people,
       SUM(r.people * r.level) OVER (PARTITION BY d.side) AS suggested_total
  FROM r
  JOIN deal d ON d.pick = r.pick
 ORDER BY r.level DESC, r.pick;

-- @U-MP-3  UPDATE: apply the suggested sides of @R-MP-3 to all confirmed
--          players in one statement (FR-18), dealt in the same way. Only
--          while the match is scheduled; mp_side_chk allows only 'A' and 'B'.
WITH RECURSIVE r AS (
    SELECT p.user_id, COALESCE(ps.skill_level, 3)::int AS level, 1 + p.guest_count AS people,
           (SUM(1 + p.guest_count) OVER () + 1) / 2 AS half,
           ROW_NUMBER() OVER (ORDER BY p.guest_count DESC, COALESCE(ps.skill_level, 3) DESC,
                                       p.joined_at, p.user_id) AS pick
      FROM match_participants p
      JOIN matches m             ON m.match_id = p.match_id
      JOIN courts c              ON c.court_id = m.court_id
      LEFT JOIN player_sports ps ON ps.user_id = p.user_id AND ps.sport_id = c.sport_id
     WHERE p.match_id     = %(match_id)s
       AND p.status       = 'confirmed'
       AND m.organizer_id = %(user_id)s
       AND m.status       = 'scheduled'
), deal (pick, user_id, side, people_a, level_a, people_b, level_b) AS (
    SELECT 0::bigint, NULL::bigint, NULL::text, 0, 0, 0, 0
    UNION ALL
    SELECT r.pick, r.user_id, n.side,
           d.people_a + CASE n.side WHEN 'A' THEN r.people ELSE 0 END,
           d.level_a  + CASE n.side WHEN 'A' THEN r.people * r.level ELSE 0 END,
           d.people_b + CASE n.side WHEN 'B' THEN r.people ELSE 0 END,
           d.level_b  + CASE n.side WHEN 'B' THEN r.people * r.level ELSE 0 END
      FROM deal d
      JOIN r ON r.pick = d.pick + 1
     CROSS JOIN LATERAL (SELECT CASE WHEN (d.people_a + r.people > r.half, d.level_a, d.people_a)
                                       <= (d.people_b + r.people > r.half, d.level_b, d.people_b)
                                     THEN 'A' ELSE 'B' END AS side) n
)
UPDATE match_participants mp
   SET team_side = d.side
  FROM deal d
 WHERE mp.match_id = %(match_id)s
   AND mp.user_id  = d.user_id
RETURNING mp.user_id, mp.team_side;

-- @U-MP-4  UPDATE: the organizer moves one player to side A or B, or
--          clears the side (NULL), while the match is scheduled (FR-18).
UPDATE match_participants mp
   SET team_side = %(team_side)s
  FROM matches m
 WHERE mp.match_id     = m.match_id
   AND mp.match_id     = %(match_id)s
   AND mp.user_id      = %(player_id)s
   AND mp.status       = 'confirmed'
   AND m.organizer_id  = %(user_id)s
   AND m.status        = 'scheduled'
RETURNING mp.user_id, mp.team_side;

-- @U-MP-5  UPDATE (soft delete): the organizer removes a player before the
--          match starts (FR-18). The row is kept as 'removed' (BR-09), so
--          the join statement C-MP-1b never lets the player back; guests leave with
--          the player and the trigger frees all their spots (BR-10).
--          Run after @C-MP-1a (match row locked). The organizer cannot
--          remove themself (BR-21).
UPDATE match_participants mp
   SET status      = 'removed',
       guest_count = 0,
       guest_note  = NULL,
       team_side   = NULL
  FROM matches m
 WHERE mp.match_id     = m.match_id
   AND mp.match_id     = %(match_id)s
   AND mp.user_id      = %(player_id)s
   AND mp.status       = 'confirmed'
   AND m.organizer_id  = %(user_id)s
   AND mp.user_id     <> m.organizer_id
   AND m.status        = 'scheduled'
   AND m.starts_at     > now()
RETURNING mp.match_id, mp.user_id, mp.status;

-- @U-MP-6  UPDATE: the organizer records attendance after the start, within
--          the 72-hour result window (FR-18, BR-20). One statement for the
--          whole form: players in %(present)s get TRUE, the other confirmed
--          players FALSE (no-show). mp_attended_chk allows attendance only
--          on confirmed rows (BR-12); Q-09 ranks players by it.
UPDATE match_participants mp
   SET attended = (mp.user_id = ANY (%(present)s::bigint[]))
  FROM matches m
 WHERE mp.match_id     = m.match_id
   AND mp.match_id     = %(match_id)s
   AND mp.status       = 'confirmed'
   AND m.organizer_id  = %(user_id)s
   AND m.status       IN ('scheduled', 'completed')
   AND now() BETWEEN m.starts_at AND m.ends_at + INTERVAL '72 hours'
RETURNING mp.user_id, mp.attended;
