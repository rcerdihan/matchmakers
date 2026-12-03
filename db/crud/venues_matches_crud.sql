-- =====================================================================
--  Raw SQL CRUD - Venues, courts & matches (Ramazan Keskin)
--  Tables: venues, courts (FR-10), matches (FR-11)
--
--  Every statement uses named placeholders (%(name)s) exactly as psycopg
--  binds them from Flask (NFR-03): user input is never concatenated.
--  The current user (%(user_id)s) is part of the WHERE clause that checks
--  the rules (NFR-02). A write that returns no row means "a rule failed";
--  the route then shows a message.
--  Time values from forms are local times (Europe/Istanbul): each pooled
--  connection sets that session time zone, so ::timestamptz reads them
--  correctly and the database stores UTC (BR-16).
--
--  Flask: app/venues.py loads each statement by its -- @TAG (app/sql.py).
--  Demo:  python db/crud/venues_matches_crud_demo.py   (runs everything
--         as mm_app inside one transaction and rolls back at the end)
-- =====================================================================


-- =====================================================================
--  A. venues and courts - browse (FR-10)
-- =====================================================================

-- @R-V-1  READ: browse venues with optional filters (FR-10): city,
--         district, sport, indoor/outdoor, verification status and a name
--         search. Merged and deactivated venues are hidden. Shows the
--         sports of the venue, its active courts and upcoming matches.
SELECT v.venue_id, v.name, v.city, v.district, v.status,
       string_agg(DISTINCT s.name, ', ' ORDER BY s.name) AS sports,
       COUNT(DISTINCT c.court_id)                        AS courts,
       bool_or(c.is_indoor)                              AS has_indoor,
       (SELECT COUNT(*)
          FROM matches m
          JOIN courts mc ON mc.court_id = m.court_id
         WHERE mc.venue_id = v.venue_id
           AND m.status = 'scheduled'
           AND m.starts_at > now())                      AS upcoming_matches
FROM venues v
JOIN courts c ON c.venue_id = v.venue_id AND c.is_active
JOIN sports s ON s.sport_id = c.sport_id
WHERE v.is_active
  AND v.merged_into IS NULL
  AND (%(city)s::varchar     IS NULL OR v.city = %(city)s::varchar)
  AND (%(district)s::varchar IS NULL OR v.district = %(district)s::varchar)
  AND (%(status)s::varchar   IS NULL OR v.status = %(status)s::varchar)
  AND (%(q)s::varchar        IS NULL OR strpos(lower(v.name), lower(%(q)s::varchar)) > 0)
  AND (%(sport_id)s::smallint IS NULL OR EXISTS (
         SELECT 1 FROM courts x
          WHERE x.venue_id = v.venue_id AND x.is_active AND x.sport_id = %(sport_id)s::smallint))
  AND (%(indoor)s::boolean    IS NULL OR EXISTS (
         SELECT 1 FROM courts x
          WHERE x.venue_id = v.venue_id AND x.is_active AND x.is_indoor = %(indoor)s::boolean))
GROUP BY v.venue_id
ORDER BY v.district, v.name
LIMIT 50;

-- @R-V-2  READ: venue page - one venue with its creator and, for a merged
--         duplicate, the venue it was merged into (BR-27).
SELECT v.venue_id, v.name, v.city, v.district, v.address, v.latitude, v.longitude,
       v.osm_id, v.status, v.is_active, v.created_at, v.created_by,
       pp.first_name || ' ' || pp.last_name AS created_by_name,
       v.merged_into, k.name AS merged_into_name
FROM venues v
LEFT JOIN player_profiles pp ON pp.user_id = v.created_by
LEFT JOIN venues k           ON k.venue_id = v.merged_into
WHERE v.venue_id = %(venue_id)s;

-- @R-C-1  READ: courts of a venue with sport, indoor flag, the derived
--         reference hourly price (BR-19, refreshed by the maintenance job)
--         and the number of upcoming matches on each court.
SELECT c.court_id, c.name, s.sport_id, s.name AS sport, c.is_indoor, c.is_active,
       c.reference_price_per_hour,
       (SELECT COUNT(*) FROM matches m
         WHERE m.court_id = c.court_id
           AND m.status = 'scheduled'
           AND m.starts_at > now()) AS upcoming_matches
FROM courts c
JOIN sports s ON s.sport_id = c.sport_id
WHERE c.venue_id = %(venue_id)s
ORDER BY c.is_active DESC, s.name, c.name;

-- =====================================================================
--  B. matches - create (FR-11; BR-08, BR-11, BR-18, BR-19, BR-21)
-- =====================================================================

-- @C-M-1  CREATE: a player creates a match and becomes its first confirmed
--         participant, in ONE statement (FR-11, BR-21). Returns 0 rows when
--         a rule fails:
--         - the court and its venue are active
--         - the player plays the court's sport and the optional skill range
--           includes their own level (FR-11)
--         - the match starts in the future
--         - the organizer is not confirmed in another overlapping match (BR-11)
--         The DBMS rejects the rest with an error:
--         - matches_court_no_overlap: the court is booked at that time (BR-18);
--           two simultaneous requests for the same slot -> exactly one wins
--         - matches_time_chk (30 min - 6 h), matches_capacity_chk (2-30),
--           matches_skill_chk, matches_cost_chk (0 - 50,000 TL)
--         fee_per_player is not a parameter: the database derives it from
--         court_cost and capacity (generated column, BR-19). The organizer's
--         participation row satisfies the deferred FK (match_id, organizer_id)
--         and the trigger sets confirmed_count to 1.
WITH new_match AS (
    INSERT INTO matches (organizer_id, court_id, title, description, starts_at, ends_at,
                         capacity, min_skill, max_skill, court_cost)
    SELECT %(user_id)s, c.court_id, %(title)s, %(description)s,
           %(starts_at)s::timestamptz,
           %(starts_at)s::timestamptz + make_interval(mins => %(duration_min)s::int),
           %(capacity)s, %(min_skill)s, %(max_skill)s, %(court_cost)s
    FROM courts c
    JOIN venues v         ON v.venue_id = c.venue_id
    JOIN player_sports ps ON ps.user_id = %(user_id)s AND ps.sport_id = c.sport_id
    WHERE c.court_id = %(court_id)s
      AND c.is_active
      AND v.is_active
      AND %(starts_at)s::timestamptz > now()
      AND (%(min_skill)s::smallint IS NULL
           OR ps.skill_level BETWEEN %(min_skill)s::smallint AND %(max_skill)s::smallint)
      AND NOT EXISTS (
            SELECT 1
              FROM match_participants o
              JOIN matches om ON om.match_id = o.match_id
             WHERE o.user_id = %(user_id)s
               AND o.status  = 'confirmed'
               AND om.status = 'scheduled'
               AND tstzrange(om.starts_at, om.ends_at, '[)')
                && tstzrange(%(starts_at)s::timestamptz,
                             %(starts_at)s::timestamptz + make_interval(mins => %(duration_min)s::int), '[)'))
    RETURNING match_id, organizer_id, court_id, title, starts_at, ends_at,
              capacity, court_cost, fee_per_player, status
), organizer AS (
    INSERT INTO match_participants (match_id, user_id, status)
    SELECT match_id, organizer_id, 'confirmed' FROM new_match
    RETURNING match_id
)
SELECT n.*
FROM new_match n
JOIN organizer o ON o.match_id = n.match_id;
