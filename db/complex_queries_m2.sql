-- =====================================================================
--  Planned complex queries (Milestone 2, Section 9)
--  Placeholders use psycopg named-parameter syntax: %(name)s
--  Optional filters are passed as NULL.
--  Every user value is a bound parameter, never concatenated   -- NFR-03
--  Each query is one statement (joins/aggregates, no N+1)      -- NFR-05
--  Tags: Q-xx = query id in the proposal, FR/NFR/BR = proposal items.
-- =====================================================================

-- @Q-01 Frequent teammates (FR-03) - Ferhat Altin
--      tables: match_participants (self-join), matches, player_profiles
SELECT mp2.user_id,
       pp.first_name || ' ' || pp.last_name                   AS teammate,
       COUNT(*)                                               AS matches_together,
       COUNT(*) FILTER (WHERE mp2.team_side = mp1.team_side)  AS same_side
FROM match_participants mp1
JOIN match_participants mp2 ON mp2.match_id = mp1.match_id
                           AND mp2.user_id <> mp1.user_id
                           AND mp2.status = 'confirmed'
JOIN matches m          ON m.match_id = mp1.match_id AND m.status = 'completed'
JOIN player_profiles pp ON pp.user_id = mp2.user_id          -- deleted accounts have no profile
WHERE mp1.user_id = %(user_id)s
  AND mp1.status = 'confirmed'
GROUP BY mp2.user_id, pp.first_name, pp.last_name
ORDER BY matches_together DESC, same_side DESC, mp2.user_id
LIMIT 5;

-- @Q-02 Weekly activity report (FR-05, NFR-12) - Ferhat Altin
--      tables: users, matches, match_participants, messages
WITH weeks AS (
    SELECT generate_series(date_trunc('week', now()) - INTERVAL '11 weeks',
                           date_trunc('week', now()), INTERVAL '1 week') AS week
),
reg AS (SELECT date_trunc('week', created_at) AS week, COUNT(*) AS new_players
          FROM users WHERE role = 'player' GROUP BY 1),
act AS (SELECT date_trunc('week', m.starts_at) AS week, COUNT(DISTINCT mp.user_id) AS active_players
          FROM match_participants mp JOIN matches m ON m.match_id = mp.match_id
         WHERE mp.status = 'confirmed' AND m.status = 'completed' GROUP BY 1),
cre AS (SELECT date_trunc('week', created_at) AS week, COUNT(*) AS matches_created
          FROM matches GROUP BY 1),
fin AS (SELECT date_trunc('week', starts_at) AS week,
               COUNT(*) FILTER (WHERE status = 'completed') AS completed,
               COUNT(*) FILTER (WHERE status = 'unreported'
                                   OR (status = 'scheduled' AND ends_at < now() - INTERVAL '72 hours')) AS unreported   -- NFR-12 (late job safe)
          FROM matches GROUP BY 1),
msg AS (SELECT date_trunc('week', created_at) AS week, COUNT(*) AS messages_sent
          FROM messages WHERE kind = 'user' GROUP BY 1)
SELECT w.week::date                        AS week_starting,
       COALESCE(reg.new_players, 0)        AS new_players,
       COALESCE(act.active_players, 0)     AS active_players,
       COALESCE(cre.matches_created, 0)    AS matches_created,
       COALESCE(fin.completed, 0)          AS completed,
       COALESCE(fin.unreported, 0)         AS unreported,
       COALESCE(msg.messages_sent, 0)      AS messages_sent
FROM weeks w
LEFT JOIN reg USING (week)
LEFT JOIN act USING (week)
LEFT JOIN cre USING (week)
LEFT JOIN fin USING (week)
LEFT JOIN msg USING (week)
ORDER BY w.week DESC;

-- @Q-03 Available players for a time slot (FR-08) - Eren Yahya Yondes
--      tables: player_sports, player_profiles, users, positions, match_participants, matches
SELECT ps.user_id, pp.first_name, pp.last_name, pp.district,
       ps.skill_level, pos.name AS preferred_position, ps.looking_for_team
FROM player_sports ps
JOIN player_profiles pp ON pp.user_id = ps.user_id
JOIN users u            ON u.user_id = ps.user_id AND u.status = 'active'
LEFT JOIN positions pos ON pos.position_id = ps.preferred_position_id
WHERE ps.sport_id = %(sport_id)s
  AND ps.skill_level BETWEEN %(min_level)s AND %(max_level)s
  AND (%(position_id)s::int IS NULL OR ps.preferred_position_id = %(position_id)s::int)
  AND pp.city = %(city)s
  AND (%(district)s::varchar IS NULL OR pp.district = %(district)s::varchar)
  AND (%(looking)s::boolean IS NULL OR ps.looking_for_team = %(looking)s::boolean)
  AND NOT EXISTS (                         -- not booked into an overlapping match, BR-11, Q-03
        SELECT 1
        FROM match_participants mp
        JOIN matches m ON m.match_id = mp.match_id
        WHERE mp.user_id = ps.user_id
          AND mp.status = 'confirmed'
          AND m.status <> 'cancelled'
          AND m.starts_at < %(slot_end)s
          AND m.ends_at   > %(slot_start)s)
ORDER BY ps.skill_level DESC, pp.last_name
LIMIT 50;

-- @Q-04 Position supply vs. demand (FR-09) - Eren Yahya Yondes
--      tables: positions, sports, player_sports, users, matches, courts, match_participants
WITH pos AS (
    SELECT p.position_id, p.sport_id, p.name, s.default_team_size,
           (SELECT COUNT(*) FROM positions p2 WHERE p2.sport_id = p.sport_id) AS n_positions
    FROM positions p JOIN sports s ON s.sport_id = p.sport_id
    WHERE s.is_active
),
supply AS (
    SELECT ps.preferred_position_id AS position_id, COUNT(*) AS players
    FROM player_sports ps JOIN users u ON u.user_id = ps.user_id AND u.status = 'active'
    WHERE ps.preferred_position_id IS NOT NULL
    GROUP BY ps.preferred_position_id
),
upcoming AS (
    SELECT m.match_id, c.sport_id, m.capacity - m.confirmed_count AS free_spots
    FROM matches m JOIN courts c ON c.court_id = m.court_id
    WHERE m.status = 'scheduled' AND m.starts_at > now() AND m.confirmed_count < m.capacity
),
taken AS (
    SELECT match_id, position_id, COUNT(*) AS n
    FROM match_participants
    WHERE status = 'confirmed' AND position_id IS NOT NULL
    GROUP BY match_id, position_id
),
demand AS (   -- each side needs ceil(team size / #positions) players per position, FR-06 default_team_size
    SELECT pos.position_id,
           SUM(LEAST(u.free_spots,
                     GREATEST(0, 2 * ceil(pos.default_team_size::numeric / pos.n_positions)
                                 - COALESCE(t.n, 0)))) AS open_spots
    FROM upcoming u
    JOIN pos ON pos.sport_id = u.sport_id
    LEFT JOIN taken t ON t.match_id = u.match_id AND t.position_id = pos.position_id
    GROUP BY pos.position_id
)
SELECT s.name AS sport, pos.name AS position,
       COALESCE(sup.players, 0)  AS supply,
       COALESCE(d.open_spots, 0) AS demand,
       round(COALESCE(sup.players, 0) / NULLIF(d.open_spots, 0), 2) AS players_per_open_spot
FROM pos
JOIN sports s        ON s.sport_id = pos.sport_id
LEFT JOIN supply sup ON sup.position_id = pos.position_id
LEFT JOIN demand d   ON d.position_id = pos.position_id
ORDER BY s.name, demand DESC, pos.name;

-- @Q-05 Open match finder (FR-12, NFR-04) - Ramazan Keskin
--      tables: matches, courts, venues, sports, match_participants
--      (index matches_upcoming_idx on (starts_at, match_id) WHERE scheduled)
--      Upcoming scheduled matches of one sport in a city, with optional
--      district, venue, date range, skill level, fee and free-spot filters.
--      Keyset pagination (NFR-04): the next page starts after the
--      (starts_at, match_id) of the last row shown, so the database never
--      skips rows with OFFSET. M4: casts on the keyset parameters, active
--      courts / venues only, and an i_am_in flag for the current user.
SELECT m.match_id, m.title, s.name AS sport, v.venue_id, v.name AS venue, c.name AS court,
       v.district, c.is_indoor, m.starts_at, m.ends_at, m.fee_per_player, m.capacity,
       m.capacity - m.confirmed_count AS free_spots, m.min_skill, m.max_skill,
       EXISTS (SELECT 1 FROM match_participants me
                WHERE me.match_id = m.match_id AND me.user_id = %(user_id)s
                  AND me.status = 'confirmed') AS i_am_in
FROM matches m
JOIN courts c ON c.court_id = m.court_id AND c.is_active
JOIN venues v ON v.venue_id = c.venue_id AND v.is_active
JOIN sports s ON s.sport_id = c.sport_id
WHERE m.status = 'scheduled'
  AND m.starts_at > now()
  AND c.sport_id = %(sport_id)s
  AND v.city = %(city)s
  AND (%(district)s::varchar IS NULL OR v.district = %(district)s::varchar)
  AND (%(venue_id)s::int IS NULL OR v.venue_id = %(venue_id)s::int)
  AND m.starts_at >= %(date_from)s::timestamptz AND m.starts_at < %(date_to)s::timestamptz
  AND (%(level)s::int IS NULL OR m.min_skill IS NULL
       OR %(level)s::int BETWEEN m.min_skill AND m.max_skill)
  AND (%(max_fee)s::numeric IS NULL OR m.fee_per_player <= %(max_fee)s::numeric)
  AND (NOT %(free_only)s::boolean OR m.confirmed_count < m.capacity)
  AND (m.starts_at, m.match_id) > (%(after_starts_at)s::timestamptz, %(after_match_id)s::bigint)   -- keyset pagination, NFR-04
ORDER BY m.starts_at, m.match_id
LIMIT 20;

-- @Q-06 Venue popularity ranking (FR-10) - Ramazan Keskin
--      tables: venues, courts, matches
SELECT v.venue_id, v.name, v.district, v.status,
       COUNT(m.match_id)                                         AS completed_last_90d,
       round(100 * AVG(m.confirmed_count::numeric / m.capacity), 1) AS avg_fill_pct
FROM venues v
JOIN courts c       ON c.venue_id = v.venue_id
LEFT JOIN matches m ON m.court_id = c.court_id
                   AND m.status = 'completed'
                   AND m.starts_at >= now() - INTERVAL '90 days'
WHERE v.is_active
  AND v.city = %(city)s
  AND (%(district)s::varchar IS NULL OR v.district = %(district)s::varchar)
  AND (%(sport_id)s::int IS NULL OR c.sport_id = %(sport_id)s::int)
  AND (%(indoor)s::boolean IS NULL OR c.is_indoor = %(indoor)s::boolean)
  AND (%(venue_status)s::varchar IS NULL OR v.status = %(venue_status)s::varchar)
GROUP BY v.venue_id, v.name, v.district, v.status
ORDER BY completed_last_90d DESC, avg_fill_pct DESC NULLS LAST, v.name;

-- @Q-07 Court reference price (FR-10, BR-19, NFR-12) - Ramazan Keskin
--      tables: courts, venues, sports, matches
--      Median hourly price of each court from its non-cancelled matches of the
--      last 180 days (percentile_cont over court_cost / hours), with the lowest
--      and highest hourly price, next to the price stored by the maintenance job
--      (refresh_reference_prices() runs the same aggregation). M4: added the
--      sport, district, min / max and stored-price columns and the optional
--      district / sport / indoor filters for the /venues/prices page.
SELECT c.court_id, v.venue_id, v.name AS venue, v.district, c.name AS court,
       s.name AS sport, c.is_indoor,
       COUNT(m.match_id) AS matches_last_180d,
       round(percentile_cont(0.5) WITHIN GROUP (
                 ORDER BY m.court_cost / (EXTRACT(EPOCH FROM (m.ends_at - m.starts_at)) / 3600)
             )::numeric, 2) AS median_hourly_price,
       round(MIN(m.court_cost / (EXTRACT(EPOCH FROM (m.ends_at - m.starts_at)) / 3600)), 2) AS min_hourly_price,
       round(MAX(m.court_cost / (EXTRACT(EPOCH FROM (m.ends_at - m.starts_at)) / 3600)), 2) AS max_hourly_price,
       c.reference_price_per_hour AS stored_reference_price
FROM courts c
JOIN venues v  ON v.venue_id = c.venue_id
JOIN sports s  ON s.sport_id = c.sport_id
JOIN matches m ON m.court_id = c.court_id
              AND m.status <> 'cancelled'
              AND m.starts_at >= now() - INTERVAL '180 days'
              AND m.starts_at <  now()
WHERE v.city = %(city)s
  AND (%(district)s::varchar  IS NULL OR v.district = %(district)s::varchar)
  AND (%(sport_id)s::smallint IS NULL OR c.sport_id = %(sport_id)s::smallint)
  AND (%(indoor)s::boolean    IS NULL OR c.is_indoor = %(indoor)s::boolean)
GROUP BY c.court_id, v.venue_id, s.name
ORDER BY median_hourly_price DESC, c.court_id;

-- @Q-08 Player statistics per sport (FR-19) - Yusuf Cavus
--      tables: view v_player_stats (match_participants, matches, courts), sports
SELECT s.name AS sport, st.matches_played, st.wins, st.draws, st.losses, st.win_rate_pct,
       st.attendance_rate_pct, st.matches_organized, st.reporting_rate_pct, st.last_played_at
FROM v_player_stats st
JOIN sports s ON s.sport_id = st.sport_id
WHERE st.user_id = %(user_id)s
ORDER BY s.name;

-- @Q-09 Reliability leaderboard (FR-19) - Yusuf Cavus
--      tables: match_participants, matches, courts, player_profiles
SELECT RANK() OVER (ORDER BY 1.0 * COUNT(*) FILTER (WHERE mp.attended) / COUNT(*) DESC) AS rank,
       pp.first_name || ' ' || pp.last_name                                   AS player,
       COUNT(*)                                                               AS counted_matches,
       round(100.0 * COUNT(*) FILTER (WHERE mp.attended) / COUNT(*), 1)      AS attendance_rate_pct
FROM match_participants mp
JOIN matches m          ON m.match_id = mp.match_id AND m.status = 'completed'
JOIN courts c           ON c.court_id = m.court_id
JOIN player_profiles pp ON pp.user_id = mp.user_id
WHERE c.sport_id = %(sport_id)s
  AND mp.status = 'confirmed'
  AND mp.attended IS NOT NULL
GROUP BY mp.user_id, pp.first_name, pp.last_name
HAVING COUNT(*) >= 10
ORDER BY rank, counted_matches DESC
LIMIT 20;

-- @Q-10 Recruiting teams for me (FR-22) - Regaip Cuma Erdihan
--      tables: teams, team_members, player_sports
WITH me AS (
    SELECT skill_level, preferred_position_id
    FROM player_sports
    WHERE user_id = %(user_id)s AND sport_id = %(sport_id)s
),
team_stats AS (
    SELECT t.team_id, COUNT(*) AS active_members, AVG(ps.skill_level) AS avg_level
    FROM teams t
    JOIN team_members tm      ON tm.team_id = t.team_id AND tm.status = 'active'
    LEFT JOIN player_sports ps ON ps.user_id = tm.user_id AND ps.sport_id = t.sport_id
    WHERE t.sport_id = %(sport_id)s AND t.is_recruiting
    GROUP BY t.team_id
)
SELECT t.team_id, t.name, t.district, ts.active_members, t.max_members,
       round(ts.avg_level, 2)                    AS avg_level,
       round(abs(ts.avg_level - me.skill_level), 2) AS level_gap,
       (me.preferred_position_id IS NOT NULL
        AND NOT EXISTS (SELECT 1
                        FROM team_members tm2
                        JOIN player_sports ps2 ON ps2.user_id = tm2.user_id
                                              AND ps2.sport_id = t.sport_id
                        WHERE tm2.team_id = t.team_id
                          AND tm2.status = 'active'
                          AND ps2.preferred_position_id = me.preferred_position_id)) AS needs_my_position
FROM teams t
JOIN team_stats ts ON ts.team_id = t.team_id
CROSS JOIN me
WHERE ts.active_members < t.max_members
  AND (%(city)s::varchar IS NULL OR t.city = %(city)s::varchar)
  AND NOT EXISTS (SELECT 1 FROM team_members x          -- already in, requested, or removed
                  WHERE x.team_id = t.team_id AND x.user_id = %(user_id)s
                    AND x.status IN ('active', 'pending', 'removed'))
ORDER BY level_gap NULLS LAST, needs_my_position DESC, t.name
LIMIT 20;

-- @Q-11 Team activity: completed matches with >= 3 active members (FR-24) - Regaip Cuma Erdihan
--      tables: teams, team_members, match_participants, matches, courts, venues, player_profiles
SELECT m.match_id, m.title, m.starts_at, v.name AS venue,
       COUNT(*)                                              AS members_played,
       string_agg(pp.first_name, ', ' ORDER BY pp.first_name) AS members
FROM teams t
JOIN team_members tm       ON tm.team_id = t.team_id AND tm.status = 'active'
JOIN match_participants mp ON mp.user_id = tm.user_id AND mp.status = 'confirmed'
JOIN matches m             ON m.match_id = mp.match_id AND m.status = 'completed'
JOIN courts c              ON c.court_id = m.court_id AND c.sport_id = t.sport_id
JOIN venues v              ON v.venue_id = c.venue_id
LEFT JOIN player_profiles pp ON pp.user_id = tm.user_id
WHERE t.team_id = %(team_id)s
GROUP BY m.match_id, m.title, m.starts_at, v.name
HAVING COUNT(*) >= 3
ORDER BY m.starts_at DESC
LIMIT 10;
