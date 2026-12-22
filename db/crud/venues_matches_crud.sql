-- =====================================================================
--  Raw SQL CRUD - Venues, courts & matches (Ramazan Keskin)
--  Tables: venues, courts (FR-10, FR-31), matches (FR-11, FR-13, FR-14, FR-29)
--
--  Every statement uses named placeholders (%(name)s) exactly as psycopg
--  binds them from Flask (NFR-03): user input is never concatenated.
--  The current user (%(user_id)s) is part of every WHERE clause that checks
--  ownership or the admin role (NFR-02), so changing an id in a URL cannot
--  touch somebody else's match. A write that returns no row means "not
--  allowed or a rule failed"; the route then shows a message.
--  Time values from forms are local times (Europe/Istanbul): each pooled
--  connection sets that session time zone, so ::timestamptz reads them
--  correctly and the database stores UTC (BR-16).
--
--  Flask: app/venues.py loads each statement by its -- @TAG (app/sql.py).
--  Demo:  python db/crud/venues_matches_crud_demo.py   (runs everything
--         as mm_app inside one transaction and rolls back at the end)
-- =====================================================================


-- =====================================================================
--  A. venues and courts - browse, add, verify (FR-10, FR-31; BR-07, BR-27)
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
  AND (%(q)s::varchar        IS NULL OR strpos(name_key(v.name), name_key(%(q)s::varchar)) > 0)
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

-- @R-V-3  READ: similar venues in the same city and district, shown before
--         a player adds a new one, to avoid duplicates (FR-31). A venue is
--         similar if one name contains the other, compared by name_key()
--         (case-insensitive, I / ı / i treated alike).
SELECT v.venue_id, v.name, v.address, v.status
FROM venues v
WHERE v.is_active
  AND v.merged_into IS NULL
  AND v.city = %(city)s
  AND v.district = %(district)s
  AND (strpos(name_key(v.name), name_key(%(name)s::varchar)) > 0
       OR strpos(name_key(%(name)s::varchar), name_key(v.name)) > 0)
ORDER BY v.name
LIMIT 10;

-- @C-V-1  CREATE: a player adds a missing venue together with its first
--         court, in ONE statement (FR-31; a venue never exists without a
--         court). It starts 'unverified' (BR-27) and can be used at once.
--         Refused (0 rows) when the player already added 5 venues in the
--         last 24 hours or has no player profile.
--         An admin creates venues too (FR-10): without the daily limit, and
--         the venue is 'verified' at once (an admin is the one who verifies).
--         venues_name_uq rejects the same name in the same city/district
--         (BR-07); venues_coords_chk rejects only one of lat/lon.
WITH me AS (
    SELECT (u.role = 'admin' AND u.status = 'active') AS is_admin
    FROM users u
    WHERE u.user_id = %(user_id)s
), allowed AS (
    SELECT m.is_admin
    FROM me m
    WHERE m.is_admin
       OR (EXISTS (SELECT 1 FROM player_profiles WHERE user_id = %(user_id)s)
           AND (SELECT COUNT(*) FROM venues
                 WHERE created_by = %(user_id)s
                   AND created_at > now() - INTERVAL '24 hours') < 5)
), new_venue AS (
    INSERT INTO venues (name, city, district, address, latitude, longitude, status, created_by)
    SELECT %(name)s, %(city)s, %(district)s, %(address)s, %(latitude)s, %(longitude)s,
           CASE WHEN a.is_admin THEN 'verified' ELSE 'unverified' END, %(user_id)s
    FROM allowed a
    RETURNING venue_id, name, city, district, status, created_at
), new_court AS (
    INSERT INTO courts (venue_id, sport_id, name, is_indoor, created_by)
    SELECT venue_id, %(sport_id)s, %(court_name)s, %(is_indoor)s, %(user_id)s
    FROM new_venue
    RETURNING court_id, venue_id, sport_id, name, is_indoor
)
SELECT v.venue_id, v.name, v.city, v.district, v.status, v.created_at,
       c.court_id, c.name AS court_name, c.sport_id, c.is_indoor
FROM new_venue v
JOIN new_court c ON c.venue_id = v.venue_id;

-- @C-C-1  CREATE: a player adds a missing court to an existing, active
--         venue (FR-31). courts_name_uq rejects a second court with the
--         same name in the venue (BR-07).
INSERT INTO courts (venue_id, sport_id, name, is_indoor, created_by)
SELECT v.venue_id, s.sport_id, %(court_name)s, %(is_indoor)s, %(user_id)s
FROM venues v
JOIN sports s ON s.sport_id = %(sport_id)s AND s.is_active
WHERE v.venue_id = %(venue_id)s
  AND v.is_active
  AND v.merged_into IS NULL
RETURNING court_id, venue_id, sport_id, name, is_indoor, created_at;

-- @U-V-1  UPDATE (admin): verify a player-added venue (BR-27).
--         0 rows -> not an admin, or the venue is already verified / merged.
UPDATE venues v
   SET status = 'verified'
 WHERE v.venue_id = %(venue_id)s
   AND v.status = 'unverified'
   AND v.merged_into IS NULL
   AND EXISTS (SELECT 1 FROM users a
                WHERE a.user_id = %(user_id)s AND a.role = 'admin' AND a.status = 'active')
RETURNING v.venue_id, v.name, v.status;

-- @U-C-1  UPDATE (admin): deactivate or reactivate a court (FR-10). A court
--         with matches is never deleted, only deactivated; a deactivated
--         court cannot get new matches (C-M-1). The application role can
--         update only name, venue, indoor and active flag of a court
--         (column privileges, NFR-03): its sport and reference price are fixed.
UPDATE courts c
   SET is_active = %(is_active)s
 WHERE c.court_id = %(court_id)s
   AND EXISTS (SELECT 1 FROM users a
                WHERE a.user_id = %(user_id)s AND a.role = 'admin' AND a.status = 'active')
RETURNING c.court_id, c.name, c.is_active;

-- @D-C-1  DELETE (admin): delete a court that never hosted a match (FR-10).
--         A used court returns 0 rows here; even without that check,
--         matches.court_id ON DELETE RESTRICT would reject the delete.
DELETE FROM courts c
 WHERE c.court_id = %(court_id)s
   AND NOT EXISTS (SELECT 1 FROM matches m WHERE m.court_id = c.court_id)
   AND EXISTS (SELECT 1 FROM users a
                WHERE a.user_id = %(user_id)s AND a.role = 'admin' AND a.status = 'active')
RETURNING c.court_id, c.venue_id, c.name;

-- @R-V-4  READ (admin): venue review list (BR-27). 'unverified' = player-
--         added venues waiting for a check, 'inactive' = deactivated or
--         merged venues (hidden from R-V-1), 'all' = every venue. For each
--         venue: creator, courts, matches ever played and the number of
--         possible duplicates (another active venue in the same district
--         whose name contains this one or the other way round).
SELECT v.venue_id, v.name, v.city, v.district, v.status, v.is_active, v.created_at,
       v.merged_into, k.name AS merged_into_name,
       pp.first_name || ' ' || pp.last_name AS created_by_name,
       (SELECT COUNT(*) FROM courts c WHERE c.venue_id = v.venue_id) AS courts,
       (SELECT COUNT(*) FROM matches m JOIN courts c ON c.court_id = m.court_id
         WHERE c.venue_id = v.venue_id)                            AS matches,
       (SELECT COUNT(*) FROM venues d
         WHERE d.venue_id <> v.venue_id AND d.is_active AND d.merged_into IS NULL
           AND d.city = v.city AND d.district = v.district
           AND (strpos(name_key(d.name), name_key(v.name)) > 0
                OR strpos(name_key(v.name), name_key(d.name)) > 0))     AS possible_duplicates
FROM venues v
LEFT JOIN player_profiles pp ON pp.user_id = v.created_by
LEFT JOIN venues k           ON k.venue_id = v.merged_into
WHERE CASE %(show)s::varchar
        WHEN 'unverified' THEN v.status = 'unverified' AND v.is_active
        WHEN 'inactive'   THEN NOT v.is_active
        ELSE TRUE
      END
  AND (%(q)s::varchar IS NULL OR strpos(name_key(v.name), name_key(%(q)s::varchar)) > 0)
ORDER BY v.created_at DESC, v.venue_id DESC
LIMIT 100;

-- @U-V-2  UPDATE (admin): correct a venue's name, district, address and
--         coordinates (BR-27). venues_name_uq rejects a name that already
--         exists in the district; venues_coords_chk rejects only one of
--         lat/lon. A merged venue is frozen.
UPDATE venues v
   SET name = %(name)s, district = %(district)s, address = %(address)s,
       latitude = %(latitude)s, longitude = %(longitude)s
 WHERE v.venue_id = %(venue_id)s
   AND v.merged_into IS NULL
   AND EXISTS (SELECT 1 FROM users a
                WHERE a.user_id = %(user_id)s AND a.role = 'admin' AND a.status = 'active')
RETURNING v.venue_id, v.name, v.district;

-- @U-V-3  UPDATE (admin): deactivate or reactivate a venue (FR-10). An
--         inactive venue is hidden from R-V-1 and its courts get no new
--         matches (C-M-1 checks v.is_active); past matches stay intact.
--         A merged venue cannot be reactivated (venues_merge_off_chk).
UPDATE venues v
   SET is_active = %(is_active)s
 WHERE v.venue_id = %(venue_id)s
   AND v.merged_into IS NULL
   AND EXISTS (SELECT 1 FROM users a
                WHERE a.user_id = %(user_id)s AND a.role = 'admin' AND a.status = 'active')
RETURNING v.venue_id, v.name, v.is_active;

-- @U-V-4  UPDATE (admin): merge a duplicate venue into the venue that is
--         kept (BR-27), in ONE statement: the duplicate's courts (and with
--         them their matches) move to the kept venue, then the duplicate
--         points to it and becomes inactive. Both venues must be active,
--         unmerged and in the same city. If a moved court has the same
--         name as a court of the kept venue, courts_name_uq rejects the
--         statement and nothing changes (rename the court first).
WITH pair AS (
    SELECT d.venue_id AS dup_id, t.venue_id AS keep_id
    FROM venues d
    JOIN venues t ON t.venue_id = %(target_id)s
    WHERE d.venue_id = %(venue_id)s
      AND d.venue_id <> t.venue_id
      AND d.is_active AND d.merged_into IS NULL
      AND t.is_active AND t.merged_into IS NULL
      AND d.city = t.city
      AND EXISTS (SELECT 1 FROM users a
                   WHERE a.user_id = %(user_id)s AND a.role = 'admin' AND a.status = 'active')
), moved AS (
    UPDATE courts c
       SET venue_id = pair.keep_id
      FROM pair
     WHERE c.venue_id = pair.dup_id
    RETURNING c.court_id
), merged AS (
    UPDATE venues v
       SET merged_into = pair.keep_id, is_active = FALSE
      FROM pair
     WHERE v.venue_id = pair.dup_id
    RETURNING v.venue_id, v.name, v.merged_into
)
SELECT merged.venue_id, merged.name, merged.merged_into,
       (SELECT COUNT(*) FROM moved) AS moved_courts
FROM merged;


-- =====================================================================
--  B. matches - create, read, edit, cancel, result, transfer, delete
--     (FR-11, FR-13, FR-14, FR-29; BR-08, BR-11, BR-17 - BR-21)
-- =====================================================================

-- @C-M-1  CREATE: a player creates a match and becomes its first confirmed
--         participant, in ONE statement (FR-11, BR-21). Returns 0 rows when
--         a rule fails:
--         - the court, its venue and its sport are active
--         - the player plays the court's sport and the optional skill range
--           includes their own level (FR-11)
--         - the match starts in the future
--         - the organizer is not confirmed in another overlapping match (BR-11)
--         The DBMS rejects the rest with an error:
--         - matches_court_no_overlap: the court is booked at that time (BR-18);
--           two simultaneous requests for the same slot -> exactly one wins.
--           The court row is locked first (slot), so simultaneous requests
--           for one court wait in line instead of deadlocking on the
--           exclusion constraint: every loser gets "already booked" (NFR-06).
--         - matches_time_chk (30 min - 6 h), matches_capacity_chk (2-30),
--           matches_skill_chk, matches_cost_chk (0 - 50,000 TL)
--         fee_per_player is not a parameter: the database derives it from
--         court_cost and capacity (generated column, BR-19). The organizer's
--         participation row satisfies the deferred FK (match_id, organizer_id)
--         and the trigger sets confirmed_count to 1.
WITH slot AS (
    SELECT court_id FROM courts WHERE court_id = %(court_id)s FOR NO KEY UPDATE
), new_match AS (
    INSERT INTO matches (organizer_id, court_id, title, description, starts_at, ends_at,
                         capacity, min_skill, max_skill, court_cost)
    SELECT %(user_id)s, c.court_id, %(title)s, %(description)s,
           %(starts_at)s::timestamptz,
           %(starts_at)s::timestamptz + make_interval(mins => %(duration_min)s::int),
           %(capacity)s, %(min_skill)s, %(max_skill)s, %(court_cost)s
    FROM slot
    JOIN courts c ON c.court_id = slot.court_id
    JOIN sports s         ON s.sport_id = c.sport_id AND s.is_active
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

-- @R-M-1  READ: the matches I organize (FR-13, FR-14): upcoming ones first,
--         then the past ones. "editable" = nobody else has joined, so court,
--         time, capacity and cost may still change (BR-17); "result_open" =
--         inside the 72-hour result window (BR-20).
SELECT m.match_id, m.title, m.status, m.starts_at, m.ends_at,
       s.name AS sport, v.name AS venue, c.name AS court,
       m.capacity, m.confirmed_count, m.court_cost, m.fee_per_player,
       m.min_skill, m.max_skill, m.score_a, m.score_b, m.result_recorded_at,
       NOT EXISTS (SELECT 1 FROM match_participants o
                    WHERE o.match_id = m.match_id
                      AND o.user_id <> m.organizer_id
                      AND o.status = 'confirmed')                         AS editable,
       (m.status IN ('scheduled', 'completed')
        AND now() BETWEEN m.ends_at AND m.ends_at + INTERVAL '72 hours')  AS result_open
FROM matches m
JOIN courts c ON c.court_id = m.court_id
JOIN venues v ON v.venue_id = c.venue_id
JOIN sports s ON s.sport_id = c.sport_id
WHERE m.organizer_id = %(user_id)s
ORDER BY (m.starts_at > now()) DESC,
         CASE WHEN m.starts_at > now() THEN m.starts_at END ASC,
         m.starts_at DESC
LIMIT 40;

-- @R-M-2  READ: one of my matches for the edit form, with its sport and
--         venue (courts of the same venue and sport may replace the court).
SELECT m.match_id, m.title, m.description, m.status, m.court_id, m.starts_at,
       (EXTRACT(EPOCH FROM m.ends_at - m.starts_at) / 60)::int AS duration_min,
       m.capacity, m.confirmed_count, m.min_skill, m.max_skill, m.court_cost,
       m.fee_per_player, c.sport_id, c.venue_id, s.name AS sport, v.name AS venue,
       NOT EXISTS (SELECT 1 FROM match_participants o
                    WHERE o.match_id = m.match_id
                      AND o.user_id <> m.organizer_id
                      AND o.status = 'confirmed') AS editable
FROM matches m
JOIN courts c ON c.court_id = m.court_id
JOIN venues v ON v.venue_id = c.venue_id
JOIN sports s ON s.sport_id = c.sport_id
WHERE m.match_id = %(match_id)s
  AND m.organizer_id = %(user_id)s;

-- @U-M-1  UPDATE: the organizer edits an upcoming match (FR-13, BR-17).
--         While nobody else has joined, everything may change: court (same
--         sport, active), time, capacity, court cost and skill range; the
--         fee is recomputed by the generated column (BR-19).
--         Once another player has joined, court, time, capacity and cost
--         must stay as they are, and the skill range may only be widened.
--         The new range must include the organizer's level (FR-11) and a new
--         time must not clash with the organizer's other matches (BR-11).
--         0 rows -> not the organizer, not upcoming, or a BR-17 rule failed.
--         The DBMS still rejects a booked slot (matches_court_no_overlap),
--         a capacity below the occupied spots (matches_count_chk) and the
--         other CHECKs of C-M-1.
UPDATE matches m
   SET title       = %(title)s,
       description = %(description)s,
       court_id    = %(court_id)s,
       starts_at   = %(starts_at)s::timestamptz,
       ends_at     = %(starts_at)s::timestamptz + make_interval(mins => %(duration_min)s::int),
       capacity    = %(capacity)s,
       court_cost  = %(court_cost)s,
       min_skill   = %(min_skill)s,
       max_skill   = %(max_skill)s
  FROM courts oc, courts nc, player_sports ps
 WHERE m.match_id     = %(match_id)s
   AND m.organizer_id = %(user_id)s
   AND m.status       = 'scheduled'
   AND m.starts_at    > now()
   AND %(starts_at)s::timestamptz > now()
   AND oc.court_id = m.court_id
   AND nc.court_id = %(court_id)s
   AND nc.sport_id = oc.sport_id
   AND (nc.court_id = oc.court_id OR nc.is_active)
   AND ps.user_id  = m.organizer_id
   AND ps.sport_id = oc.sport_id
   AND (%(min_skill)s::smallint IS NULL
        OR ps.skill_level BETWEEN %(min_skill)s::smallint AND %(max_skill)s::smallint)
   AND (
        -- nobody else has joined: every field may change (FR-13)
        NOT EXISTS (SELECT 1 FROM match_participants o
                     WHERE o.match_id = m.match_id
                       AND o.user_id <> m.organizer_id
                       AND o.status = 'confirmed')
        OR (-- somebody joined: frozen fields unchanged, range only widened (BR-17)
                %(court_id)s::int = m.court_id
            AND %(starts_at)s::timestamptz = m.starts_at
            AND %(starts_at)s::timestamptz + make_interval(mins => %(duration_min)s::int) = m.ends_at
            AND %(capacity)s::smallint = m.capacity
            AND %(court_cost)s::numeric = m.court_cost
            AND (%(min_skill)s::smallint IS NULL
                 OR (m.min_skill IS NOT NULL
                     AND %(min_skill)s::smallint <= m.min_skill
                     AND %(max_skill)s::smallint >= m.max_skill))))
   AND NOT EXISTS (
         SELECT 1
           FROM match_participants o
           JOIN matches om ON om.match_id = o.match_id
          WHERE o.user_id = m.organizer_id
            AND o.status  = 'confirmed'
            AND om.status = 'scheduled'
            AND om.match_id <> m.match_id
            AND tstzrange(om.starts_at, om.ends_at, '[)')
             && tstzrange(%(starts_at)s::timestamptz,
                          %(starts_at)s::timestamptz + make_interval(mins => %(duration_min)s::int), '[)'))
RETURNING m.match_id, m.title, m.court_id, m.starts_at, m.ends_at, m.capacity,
          m.court_cost, m.fee_per_player, m.min_skill, m.max_skill;

-- @U-M-2  UPDATE: the organizer - or an admin (M4) - cancels an upcoming
--         match (FR-13) and a system message is posted in the match room
--         (FR-26), in ONE statement. Cancelling frees the court slot: the
--         exclusion constraint ignores cancelled matches (BR-18).
WITH cancelled AS (
    UPDATE matches m
       SET status = 'cancelled'
     WHERE m.match_id = %(match_id)s
       AND (m.organizer_id = %(user_id)s
            OR EXISTS (SELECT 1 FROM users a
                        WHERE a.user_id = %(user_id)s AND a.role = 'admin' AND a.status = 'active'))
       AND m.status    = 'scheduled'
       AND m.starts_at > now()
    RETURNING m.match_id, m.title, m.status, m.organizer_id
), note AS (
    INSERT INTO messages (match_id, kind, body)
    SELECT match_id, 'system',
           CASE WHEN organizer_id = %(user_id)s THEN 'Bu maç organizatör tarafından iptal edildi.'
                ELSE 'Bu maç yönetici tarafından iptal edildi.' END
    FROM cancelled
    RETURNING message_id
)
SELECT c.match_id, c.title, c.status, (SELECT COUNT(*) FROM note) AS system_messages
FROM cancelled c;

-- @U-M-3  UPDATE: the organizer records or corrects the final score, only
--         inside the 72-hour window after the end (FR-14, BR-20). An admin
--         (M4) may record or correct it at any time after the end, also for
--         an 'unreported' match; a system message in the match room then
--         records that an admin set the result (traceable, and check_seed
--         accepts it). The match becomes 'completed'; matches_result_chk and
--         matches_recorded_chk keep score, status and result time consistent.
WITH saved AS (
    UPDATE matches m
       SET score_a            = %(score_a)s,
           score_b            = %(score_b)s,
           status             = 'completed',
           result_recorded_at = now()
     WHERE m.match_id = %(match_id)s
       AND %(score_a)s::smallint >= 0 AND %(score_b)s::smallint >= 0
       AND m.ends_at <= now()
       AND (   (m.organizer_id = %(user_id)s
                AND m.status IN ('scheduled', 'completed')
                AND now() <= m.ends_at + INTERVAL '72 hours')
            OR (m.status IN ('scheduled', 'completed', 'unreported')
                AND EXISTS (SELECT 1 FROM users a
                             WHERE a.user_id = %(user_id)s AND a.role = 'admin' AND a.status = 'active')))
    RETURNING m.match_id, m.status, m.score_a, m.score_b, m.result_recorded_at, m.organizer_id
), note AS (
    INSERT INTO messages (match_id, kind, body)
    SELECT match_id, 'system', 'Sonuç yönetici tarafından kaydedildi: ' || score_a || ' - ' || score_b || '.'
    FROM saved
    WHERE organizer_id IS DISTINCT FROM %(user_id)s
    RETURNING message_id
)
SELECT s.match_id, s.status, s.score_a, s.score_b, s.result_recorded_at,
       (SELECT COUNT(*) FROM note) AS system_messages
FROM saved s;

-- @U-M-4  UPDATE: the organizer transfers the organizer role of an upcoming
--         match to another confirmed participant (FR-29), with a system
--         message in the match room. The deferred composite FK
--         (match_id, organizer_id) -> match_participants guarantees that the
--         new organizer is a participant (BR-21).
WITH moved AS (
    UPDATE matches m
       SET organizer_id = %(new_organizer_id)s
     WHERE m.match_id     = %(match_id)s
       AND m.organizer_id = %(user_id)s
       AND m.status       = 'scheduled'
       AND m.starts_at    > now()
       AND %(new_organizer_id)s::bigint <> %(user_id)s::bigint
       AND EXISTS (SELECT 1 FROM match_participants p
                    WHERE p.match_id = m.match_id
                      AND p.user_id  = %(new_organizer_id)s
                      AND p.status   = 'confirmed')
    RETURNING m.match_id, m.organizer_id
), note AS (
    INSERT INTO messages (match_id, kind, body)
    SELECT mv.match_id, 'system',
           'Organizatörlük ' || pp.first_name || ' ' || pp.last_name || ' adlı oyuncuya devredildi.'
    FROM moved mv
    JOIN player_profiles pp ON pp.user_id = mv.organizer_id
    RETURNING message_id
)
SELECT mv.match_id, mv.organizer_id, (SELECT COUNT(*) FROM note) AS system_messages
FROM moved mv;

-- @D-M-1  DELETE: the organizer deletes a scheduled or cancelled match while
--         nobody else has joined; an admin (M4) may delete any scheduled or
--         cancelled match, e.g. a spam match (FR-13). A match that has started
--         or was played is never deleted: it stays as history. Participation rows and room messages go with the match
--         (ON DELETE CASCADE).
DELETE FROM matches m
 WHERE m.match_id = %(match_id)s
   AND (m.status = 'cancelled' OR (m.status = 'scheduled' AND m.starts_at > now()))
   AND (   (m.organizer_id = %(user_id)s
            AND NOT EXISTS (SELECT 1 FROM match_participants o
                             WHERE o.match_id = m.match_id
                               AND o.user_id <> m.organizer_id
                               AND o.status = 'confirmed'))
        OR EXISTS (SELECT 1 FROM users a
                    WHERE a.user_id = %(user_id)s AND a.role = 'admin' AND a.status = 'active'))
RETURNING m.match_id, m.title;


-- @U-M-5  UPDATE: before an account is deleted (FR-04), every upcoming match
--         the user organizes passes to its earliest-joined other confirmed
--         participant (ties: lowest user id), who is told by a system
--         message; a match without another participant is cancelled
--         (FR-29, BR-21). Run in the same transaction as the account
--         deletion, before it. Returns one row per affected match.
WITH mine AS (
    SELECT m.match_id,
           (SELECT o.user_id FROM match_participants o
             WHERE o.match_id = m.match_id AND o.status = 'confirmed'
               AND o.user_id <> m.organizer_id
             ORDER BY o.joined_at, o.user_id
             LIMIT 1) AS heir
    FROM matches m
    WHERE m.organizer_id = %(user_id)s
      AND m.status = 'scheduled'
      AND m.starts_at > now()
    FOR UPDATE OF m
), handed AS (
    UPDATE matches m
       SET organizer_id = x.heir
      FROM mine x
     WHERE m.match_id = x.match_id AND x.heir IS NOT NULL
    RETURNING m.match_id, m.organizer_id
), cancelled AS (
    UPDATE matches m
       SET status = 'cancelled'
      FROM mine x
     WHERE m.match_id = x.match_id AND x.heir IS NULL
    RETURNING m.match_id
), notes AS (
    INSERT INTO messages (match_id, kind, body)
    SELECT match_id, 'system', 'Organizatör hesabını sildi; organizatörlük en erken katılan oyuncuya geçti.' FROM handed
    UNION ALL
    SELECT match_id, 'system', 'Organizatör hesabını sildiği için maç iptal edildi.' FROM cancelled
    RETURNING message_id
)
SELECT match_id, 'handed over' AS outcome, organizer_id AS new_organizer FROM handed
UNION ALL
SELECT match_id, 'cancelled', NULL FROM cancelled;

-- @R-M-3  READ (admin): match management list (FR-13, FR-14). 'upcoming' =
--         scheduled matches that have not started, 'past' = matches that
--         ended in the last 30 days (results can be corrected), 'cancelled'.
--         Optional search by match id, title or venue name.
SELECT m.match_id, m.title, m.status, m.starts_at, m.ends_at, m.capacity, m.confirmed_count,
       m.score_a, m.score_b, s.name AS sport, v.venue_id, v.name AS venue, v.district, c.name AS court,
       pp.first_name || ' ' || pp.last_name AS organizer
FROM matches m
JOIN courts c ON c.court_id = m.court_id
JOIN venues v ON v.venue_id = c.venue_id
JOIN sports s ON s.sport_id = c.sport_id
LEFT JOIN player_profiles pp ON pp.user_id = m.organizer_id
WHERE CASE %(show)s::varchar
        WHEN 'past'      THEN m.ends_at <= now() AND m.ends_at > now() - INTERVAL '30 days'
                              AND m.status <> 'cancelled'
        WHEN 'cancelled' THEN m.status = 'cancelled'
        ELSE m.status = 'scheduled' AND m.starts_at > now()
      END
  AND (%(q)s::varchar IS NULL
       OR m.match_id::text = %(q)s::varchar
       OR strpos(name_key(m.title), name_key(%(q)s::varchar)) > 0
       OR strpos(name_key(v.name), name_key(%(q)s::varchar)) > 0)
ORDER BY CASE WHEN %(show)s::varchar = 'upcoming' THEN m.starts_at END ASC,
         m.starts_at DESC, m.match_id
LIMIT 50;

-- @D-V-1  DELETE (admin): delete a venue that never hosted a match (FR-10).
--         Its courts go with it (ON DELETE CASCADE). A venue whose courts
--         have matches, or that another venue was merged into, stays: it is
--         deactivated instead (U-V-3).
DELETE FROM venues v
 WHERE v.venue_id = %(venue_id)s
   AND NOT EXISTS (SELECT 1 FROM matches m JOIN courts c ON c.court_id = m.court_id
                    WHERE c.venue_id = v.venue_id)
   AND NOT EXISTS (SELECT 1 FROM venues d WHERE d.merged_into = v.venue_id)
   AND EXISTS (SELECT 1 FROM users a
                WHERE a.user_id = %(user_id)s AND a.role = 'admin' AND a.status = 'active')
RETURNING v.venue_id, v.name;


-- =====================================================================
--  C. maintenance job (NFR-12, BR-19, BR-20)
-- =====================================================================

-- @J-M-1  JOB: the maintenance job (NFR-12), in ONE statement and
--         idempotent - running it twice changes nothing the second time:
--         (1) a scheduled match whose result window (72 hours after the end,
--             BR-20) has closed without a result becomes 'unreported';
--         (2) a team join request pending for 14 days expires (BR-22); its
--             end date is the day it expired;
--         (3) password reset tokens that have expired are deleted (BR-26);
--         (4) refresh_reference_prices() recomputes every court's reference
--             hourly price (median of the last 180 days, BR-19).
--         Returns how many rows each part changed. Run by
--         'flask --app app venues maintenance' (scheduler) or by an admin on
--         /venues/prices; the page checks the admin role.
WITH marked AS (
    UPDATE matches m
       SET status = 'unreported'
     WHERE m.status = 'scheduled'
       AND m.ends_at < now() - INTERVAL '72 hours'
    RETURNING m.match_id
), expired AS (
    UPDATE team_members tm
       SET status = 'expired', ended_at = tm.requested_at + INTERVAL '14 days'
     WHERE tm.status = 'pending'
       AND tm.requested_at < now() - INTERVAL '14 days'
    RETURNING tm.team_id
), tokens AS (
    DELETE FROM password_reset_tokens t
     WHERE t.expires_at < now()
    RETURNING t.token_hash
)
SELECT (SELECT COUNT(*) FROM marked)  AS matches_marked_unreported,
       (SELECT COUNT(*) FROM expired) AS requests_expired,
       (SELECT COUNT(*) FROM tokens)  AS tokens_deleted,
       refresh_reference_prices()     AS court_prices_updated;
