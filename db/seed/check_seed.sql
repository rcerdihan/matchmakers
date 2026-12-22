-- =====================================================================
--  Seed data checks. Every row of the first result must show 0 violations.
--  These are the rules that the schema cannot declare and the application
--  checks inside its transactions (BR-xx, FR-xx from the proposal).
--
--    docker compose exec -T db psql -U mm_owner -d matchmakers -f /db/seed/check_seed.sql
-- =====================================================================

WITH checks(rule, violations) AS (
    -- BR-11: nobody is confirmed in two overlapping matches
    SELECT 'BR-11 no overlapping confirmed matches per player', COUNT(*)
    FROM match_participants a
    JOIN matches ma ON ma.match_id = a.match_id
    JOIN match_participants b ON b.user_id = a.user_id AND b.match_id > a.match_id
    JOIN matches mb ON mb.match_id = b.match_id
    WHERE a.status = 'confirmed' AND b.status = 'confirmed'
      AND ma.status <> 'cancelled' AND mb.status <> 'cancelled'
      AND tstzrange(ma.starts_at, ma.ends_at, '[)') && tstzrange(mb.starts_at, mb.ends_at, '[)')

    -- BR-03 / BR-11: confirmed players play the sport and fit the skill range
    UNION ALL
    SELECT 'BR-11 confirmed players play the sport and fit the skill range', COUNT(*)
    FROM match_participants mp
    JOIN matches m  ON m.match_id = mp.match_id
    JOIN courts c   ON c.court_id = m.court_id
    JOIN users u    ON u.user_id = mp.user_id AND u.status <> 'deleted'
    LEFT JOIN player_sports ps ON ps.user_id = mp.user_id AND ps.sport_id = c.sport_id
    WHERE mp.status = 'confirmed'
      AND (ps.user_id IS NULL
           OR (m.min_skill IS NOT NULL AND ps.skill_level NOT BETWEEN m.min_skill AND m.max_skill))

    -- BR-21: the organizer is a confirmed participant
    UNION ALL
    SELECT 'BR-21 organizer is a confirmed participant', COUNT(*)
    FROM matches m
    JOIN match_participants mp ON mp.match_id = m.match_id AND mp.user_id = m.organizer_id
    WHERE mp.status <> 'confirmed'

    -- BR-10: confirmed_count = players + guests of the confirmed rows
    UNION ALL
    SELECT 'BR-10 confirmed_count matches the participation rows', COUNT(*)
    FROM matches m
    WHERE m.confirmed_count <> (SELECT COALESCE(SUM(1 + guest_count), 0)
                                FROM match_participants
                                WHERE match_id = m.match_id AND status = 'confirmed')

    -- joins happen after registration and before the start, by players who existed
    UNION ALL
    SELECT 'FR-16 joined after registration and match creation, before the start', COUNT(*)
    FROM match_participants mp
    JOIN matches m ON m.match_id = mp.match_id
    JOIN users u   ON u.user_id = mp.user_id
    WHERE mp.joined_at < u.created_at OR mp.joined_at < m.created_at OR mp.joined_at > m.starts_at

    -- BR-20 / NFR-12: no open match is past its 72-hour window; results inside the window
    -- (a late result set by an admin, FR-14, is marked by a system message and allowed)
    UNION ALL
    SELECT 'BR-20 results recorded inside the 72-hour window', COUNT(*)
    FROM matches m
    WHERE (m.status = 'scheduled' AND m.ends_at < now() - INTERVAL '72 hours')
       OR (m.status = 'completed' AND m.result_recorded_at > m.ends_at + INTERVAL '72 hours'
           AND NOT EXISTS (SELECT 1 FROM messages g
                            WHERE g.match_id = m.match_id AND g.kind = 'system'
                              AND g.body LIKE 'Sonuç yönetici tarafından kaydedildi%'))
       OR (m.status = 'completed' AND m.ends_at > now())

    -- BR-14: active members <= max_members, members play the team's sport
    UNION ALL
    SELECT 'BR-14 active members <= max_members', COUNT(*)
    FROM teams t
    WHERE (SELECT COUNT(*) FROM team_members tm WHERE tm.team_id = t.team_id AND tm.status = 'active') > t.max_members
    UNION ALL
    SELECT 'BR-14 active members play the team''s sport', COUNT(*)
    FROM team_members tm
    JOIN teams t ON t.team_id = tm.team_id
    JOIN users u ON u.user_id = tm.user_id AND u.status <> 'deleted'
    WHERE tm.status = 'active'
      AND NOT EXISTS (SELECT 1 FROM player_sports ps WHERE ps.user_id = tm.user_id AND ps.sport_id = t.sport_id)

    -- BR-13: the captain's membership is active
    UNION ALL
    SELECT 'BR-13 captain is an active member', COUNT(*)
    FROM teams t
    JOIN team_members tm ON tm.team_id = t.team_id AND tm.user_id = t.captain_id
    WHERE tm.status <> 'active'

    -- BR-22: pending requests are younger than 14 days
    UNION ALL
    SELECT 'BR-22 no pending request older than 14 days', COUNT(*)
    FROM team_members WHERE status = 'pending' AND requested_at < now() - INTERVAL '14 days'

    -- FR-04: deleted accounts are anonymized and inactive
    UNION ALL
    SELECT 'FR-04 deleted accounts: no profile, no upcoming match, no active team', COUNT(*)
    FROM users u
    WHERE u.status = 'deleted'
      AND (EXISTS (SELECT 1 FROM player_profiles p WHERE p.user_id = u.user_id)
        OR EXISTS (SELECT 1 FROM match_participants mp JOIN matches m ON m.match_id = mp.match_id
                   WHERE mp.user_id = u.user_id AND mp.status = 'confirmed' AND m.starts_at > now())
        OR EXISTS (SELECT 1 FROM team_members tm WHERE tm.user_id = u.user_id AND tm.status IN ('active', 'pending'))
        OR EXISTS (SELECT 1 FROM teams t WHERE t.captain_id = u.user_id)
        OR u.email NOT LIKE 'deleted-%@deleted.invalid')

    -- BR-24: room messages come from room members; private messages from outsiders go to the organizer/captain
    UNION ALL
    SELECT 'BR-24 match-room posters are confirmed participants', COUNT(*)
    FROM messages msg
    WHERE msg.match_id IS NOT NULL AND msg.kind = 'user' AND msg.recipient_id IS NULL
      AND NOT EXISTS (SELECT 1 FROM match_participants mp
                      WHERE mp.match_id = msg.match_id AND mp.user_id = msg.sender_id
                        AND mp.status = 'confirmed' AND mp.joined_at <= msg.created_at)
    UNION ALL
    SELECT 'BR-24 team-room posters were members at that time', COUNT(*)
    FROM messages msg
    WHERE msg.team_id IS NOT NULL AND msg.kind = 'user' AND msg.recipient_id IS NULL
      AND NOT EXISTS (SELECT 1 FROM team_members tm
                      WHERE tm.team_id = msg.team_id AND tm.user_id = msg.sender_id
                        AND tm.joined_at <= msg.created_at
                        AND (tm.ended_at IS NULL OR tm.ended_at > msg.created_at))
    UNION ALL
    SELECT 'BR-24 private messages involve the organizer or captain', COUNT(*)
    FROM messages msg
    LEFT JOIN matches m ON m.match_id = msg.match_id
    LEFT JOIN teams t   ON t.team_id = msg.team_id
    WHERE msg.recipient_id IS NOT NULL
      AND NOT (msg.sender_id    IN (m.organizer_id, t.captain_id)
            OR msg.recipient_id IN (m.organizer_id, t.captain_id)
            OR msg.team_id IS NOT NULL)          -- captaincy may have changed since

    -- nothing happens in the future except upcoming matches
    UNION ALL
    SELECT 'no activity timestamps in the future', COUNT(*)
    FROM (SELECT created_at FROM users UNION ALL SELECT created_at FROM matches
          UNION ALL SELECT joined_at FROM match_participants UNION ALL SELECT requested_at FROM team_members
          UNION ALL SELECT created_at FROM messages UNION ALL SELECT created_at FROM venues) x(t)
    WHERE t > now()

    -- FR-31: at most 5 player-added venues per user and day
    UNION ALL
    SELECT 'FR-31 at most 5 player-added venues per user per day', COUNT(*)
    FROM (SELECT v.created_by, v.created_at::date FROM venues v
            JOIN users u ON u.user_id = v.created_by AND u.role = 'player'
          GROUP BY 1, 2 HAVING COUNT(*) > 5) x
)
SELECT rule, violations, CASE WHEN violations = 0 THEN 'ok' ELSE 'FAIL' END AS result
FROM checks;

-- overview
SELECT 'users' AS what, COUNT(*) AS n FROM users
UNION ALL SELECT 'player_profiles', COUNT(*) FROM player_profiles
UNION ALL SELECT 'password_reset_tokens', COUNT(*) FROM password_reset_tokens
UNION ALL SELECT 'sports', COUNT(*) FROM sports
UNION ALL SELECT 'positions', COUNT(*) FROM positions
UNION ALL SELECT 'player_sports', COUNT(*) FROM player_sports
UNION ALL SELECT 'venues', COUNT(*) FROM venues
UNION ALL SELECT 'courts', COUNT(*) FROM courts
UNION ALL SELECT 'matches', COUNT(*) FROM matches
UNION ALL SELECT 'match_participants', COUNT(*) FROM match_participants
UNION ALL SELECT 'teams', COUNT(*) FROM teams
UNION ALL SELECT 'team_members', COUNT(*) FROM team_members
UNION ALL SELECT 'messages', COUNT(*) FROM messages;

SELECT s.name AS sport, m.status, COUNT(*) AS matches,
       round(AVG(m.confirmed_count::numeric / m.capacity) * 100, 1) AS avg_fill_pct,
       round(AVG(m.fee_per_player), 0) AS avg_fee_tl
FROM matches m JOIN courts c ON c.court_id = m.court_id JOIN sports s ON s.sport_id = c.sport_id
GROUP BY s.name, m.status
ORDER BY s.name, m.status;
