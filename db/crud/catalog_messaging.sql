-- =====================================================================
--  Raw SQL CRUD - Sports catalog & messaging  (Eren Yahya Yöndeş)
--  Tables: sports (FR-06), positions (FR-07), messages (FR-26, FR-27)
--  BR-05, BR-06, BR-24 · NFR-02, NFR-03
--
--  Raw SQL with psycopg named parameters %(name)s, in the same block
--  format as the other db/crud files, so app/sql.py can load every
--  statement by its tag. Every user value is a bound parameter (NFR-03).
--  The current user is %(me)s and the permission check is part of the
--  WHERE clause (NFR-02):
--    * sports and positions are managed by admins only (FR-06, FR-07),
--    * room messages are posted by room members only (BR-24),
--    * a private message involves the organizer or captain (BR-24).
--  A write that returns no row means "not allowed or not found".
--
--  Runnable walkthrough with seed data (rolled back at the end):
--    docker compose exec -T db psql -U mm_app -d matchmakers -f /db/crud/catalog_messaging_demo.sql
-- =====================================================================


-- =====================================================================
--  A. sports - catalog (FR-06)
-- =====================================================================

-- @C-SP-1  CREATE: an admin adds a sport with its default team size.
--          sports_name_uq rejects a second sport with the same name in any
--          letter case; sports_team_size_chk allows 1-11 players per side (BR-05).
INSERT INTO sports (name, default_team_size)
SELECT trim(%(name)s), %(default_team_size)s
WHERE EXISTS (SELECT 1 FROM users a
              WHERE a.user_id = %(me)s AND a.role = 'admin' AND a.status = 'active')
RETURNING sport_id, name, default_team_size, is_active;

-- @R-SP-1  READ: sports list with the number of positions and players.
--          Players see active sports only; the admin page passes
--          include_inactive = TRUE to see retired ones too.
SELECT s.sport_id, s.name, s.default_team_size, s.is_active,
       (SELECT COUNT(*) FROM positions p     WHERE p.sport_id = s.sport_id)  AS positions,
       (SELECT COUNT(*) FROM player_sports ps WHERE ps.sport_id = s.sport_id) AS players
FROM sports s
WHERE s.is_active OR %(include_inactive)s::boolean
ORDER BY s.name;

-- @U-SP-1  UPDATE: an admin edits name, team size or the active flag.
--          is_active = FALSE retires a sport that is already used, without
--          breaking courts, teams and player sports that refer to it.
UPDATE sports s
SET    name              = trim(%(name)s),
       default_team_size = %(default_team_size)s,
       is_active         = %(is_active)s
WHERE  s.sport_id = %(sport_id)s
  AND  EXISTS (SELECT 1 FROM users a
               WHERE a.user_id = %(me)s AND a.role = 'admin' AND a.status = 'active')
RETURNING s.sport_id, s.name, s.default_team_size, s.is_active;

-- @D-SP-1  DELETE: an admin deletes a sport that nothing refers to yet.
--          Its positions are deleted with it (ON DELETE CASCADE). A sport
--          used by a court, a team or a player is protected by ON DELETE
--          RESTRICT (foreign key error): retire it with U-SP-1 instead.
DELETE FROM sports s
WHERE  s.sport_id = %(sport_id)s
  AND  EXISTS (SELECT 1 FROM users a
               WHERE a.user_id = %(me)s AND a.role = 'admin' AND a.status = 'active')
RETURNING s.sport_id, s.name;


-- =====================================================================
--  B. positions - positions of a sport (FR-07)
-- =====================================================================

-- @C-PO-1  CREATE: an admin adds a position to a sport.
--          Code and name are unique within the sport
--          (positions_code_uq, positions_name_uq, BR-05).
INSERT INTO positions (sport_id, code, name)
SELECT s.sport_id, upper(trim(%(code)s)), trim(%(name)s)
FROM sports s
WHERE s.sport_id = %(sport_id)s
  AND EXISTS (SELECT 1 FROM users a
              WHERE a.user_id = %(me)s AND a.role = 'admin' AND a.status = 'active')
RETURNING position_id, sport_id, code, name;

-- @R-PO-1  READ: positions of a sport and how many active players prefer each.
SELECT p.position_id, p.code, p.name,
       COUNT(u.user_id) AS players_preferring
FROM positions p
LEFT JOIN player_sports ps ON ps.preferred_position_id = p.position_id
LEFT JOIN users u          ON u.user_id = ps.user_id AND u.status = 'active'
WHERE p.sport_id = %(sport_id)s
GROUP BY p.position_id
ORDER BY p.position_id;

-- @U-PO-1  UPDATE: an admin renames a position (code and name).
--          The sport of a position is not changed here: player preferences
--          point to (sport_id, position_id) and must stay in the same sport (BR-06).
UPDATE positions p
SET    code = upper(trim(%(code)s)),
       name = trim(%(name)s)
WHERE  p.position_id = %(position_id)s
  AND  EXISTS (SELECT 1 FROM users a
               WHERE a.user_id = %(me)s AND a.role = 'admin' AND a.status = 'active')
RETURNING p.position_id, p.sport_id, p.code, p.name;

-- @D-PO-1  DELETE: an admin deletes a position. Player preferences and
--          match positions that used it are cleared, the rows themselves
--          stay (ON DELETE SET NULL in player_sports and match_participants).
DELETE FROM positions p
WHERE  p.position_id = %(position_id)s
  AND  EXISTS (SELECT 1 FROM users a
               WHERE a.user_id = %(me)s AND a.role = 'admin' AND a.status = 'active')
RETURNING p.position_id, p.sport_id, p.code, p.name;


-- @R-DB-1  READ: admin dashboard, players per sport and level (FR-09).
--          Only active accounts and active sports; a sport without players
--          stays in the list (LEFT JOIN). ROLLUP adds the row "all sports"
--          (sport IS NULL), where a player of two sports counts once in
--          "players" but has one level per sport.
SELECT s.name AS sport,
       COUNT(DISTINCT u.user_id)                       AS players,
       COUNT(u.user_id) FILTER (WHERE ps.skill_level = 1) AS level_1,
       COUNT(u.user_id) FILTER (WHERE ps.skill_level = 2) AS level_2,
       COUNT(u.user_id) FILTER (WHERE ps.skill_level = 3) AS level_3,
       COUNT(u.user_id) FILTER (WHERE ps.skill_level = 4) AS level_4,
       COUNT(u.user_id) FILTER (WHERE ps.skill_level = 5) AS level_5
FROM sports s
LEFT JOIN player_sports ps ON ps.sport_id = s.sport_id
LEFT JOIN users u          ON u.user_id = ps.user_id AND u.status = 'active'
WHERE s.is_active
GROUP BY ROLLUP ((s.sport_id, s.name))
ORDER BY GROUPING(s.sport_id), s.sport_id;

-- @R-DB-2  READ: admin dashboard, matches per sport (FR-09): upcoming
--          matches, their average fill rate (taken spots / capacity) and the
--          matches whose result was never reported. The fill rate is NULL
--          for a sport without upcoming matches; ROLLUP adds "all sports".
SELECT s.name AS sport,
       COUNT(*) FILTER (WHERE m.status = 'scheduled' AND m.starts_at > now()) AS upcoming,
       round(100 * AVG(m.confirmed_count::numeric / m.capacity)
                   FILTER (WHERE m.status = 'scheduled' AND m.starts_at > now()), 1) AS avg_fill_pct,
       COUNT(*) FILTER (WHERE m.status = 'unreported') AS unreported
FROM sports s
LEFT JOIN courts c  ON c.sport_id = s.sport_id
LEFT JOIN matches m ON m.court_id = c.court_id
WHERE s.is_active
GROUP BY ROLLUP ((s.sport_id, s.name))
ORDER BY GROUPING(s.sport_id), s.sport_id;


-- =====================================================================
--  C. messages - match and team rooms, private inquiries (FR-26, FR-27)
--     Pass match_id OR team_id (the other one NULL); msg_room_chk
--     rejects a message that belongs to both rooms or to none.
-- =====================================================================

-- @C-MS-1  CREATE: post a message in a match or team room (FR-26).
--          Only a confirmed participant of the match or an active member
--          of the team can post there (BR-24). Empty or longer than 1000
--          characters -> msg_body_chk.
INSERT INTO messages (match_id, team_id, sender_id, body)
SELECT %(match_id)s::bigint, %(team_id)s::bigint, u.user_id, trim(%(body)s)
FROM users u
WHERE u.user_id = %(me)s
  AND u.status  = 'active'
  AND (EXISTS (SELECT 1 FROM match_participants mp
               WHERE mp.match_id = %(match_id)s::bigint
                 AND mp.user_id  = u.user_id AND mp.status = 'confirmed')
    OR EXISTS (SELECT 1 FROM team_members tm
               WHERE tm.team_id = %(team_id)s::bigint
                 AND tm.user_id = u.user_id AND tm.status = 'active'))
RETURNING message_id, match_id, team_id, sender_id, created_at;

-- @C-MS-2  CREATE: send a private message about a match or team (FR-27).
--          One side must be the match organizer or the team captain, so a
--          player asks the organizer and the organizer replies (BR-24).
--          Writing to yourself -> msg_self_chk.
INSERT INTO messages (match_id, team_id, sender_id, recipient_id, body)
SELECT %(match_id)s::bigint, %(team_id)s::bigint, %(me)s, %(recipient_id)s, trim(%(body)s)
FROM (SELECT m.organizer_id AS owner_id FROM matches m WHERE m.match_id = %(match_id)s::bigint
      UNION ALL
      SELECT t.captain_id FROM teams t WHERE t.team_id = %(team_id)s::bigint) room
WHERE room.owner_id IN (%(me)s, %(recipient_id)s)
  AND EXISTS (SELECT 1 FROM users s WHERE s.user_id = %(me)s           AND s.status = 'active')
  AND EXISTS (SELECT 1 FROM users r WHERE r.user_id = %(recipient_id)s AND r.status = 'active')
RETURNING message_id, match_id, team_id, sender_id, recipient_id, created_at;

-- @R-MS-1  READ: the latest 50 messages of a room (FR-26), for its members
--          and for admins. Hidden messages are shown only to admins (marked,
--          so they can be shown again), deleted ones show a placeholder,
--          private messages only to their two people.
SELECT msg.message_id, msg.kind, msg.created_at, msg.sender_id, msg.is_hidden,
       CASE WHEN msg.kind = 'system' THEN 'MatchMakers'
            ELSE COALESCE(pp.first_name || ' ' || pp.last_name, 'Deleted user')
       END AS sender,
       msg.recipient_id,
       CASE WHEN msg.deleted_at IS NOT NULL THEN '(message deleted)'
            ELSE msg.body
       END AS body
FROM messages msg
LEFT JOIN player_profiles pp ON pp.user_id = msg.sender_id
WHERE (msg.match_id = %(match_id)s::bigint OR msg.team_id = %(team_id)s::bigint)
  AND (NOT msg.is_hidden
       OR EXISTS (SELECT 1 FROM users a
                  WHERE a.user_id = %(me)s AND a.role = 'admin' AND a.status = 'active'))
  AND (msg.recipient_id IS NULL OR %(me)s IN (msg.sender_id, msg.recipient_id))
  AND (EXISTS (SELECT 1 FROM match_participants mp
               WHERE mp.match_id = %(match_id)s::bigint
                 AND mp.user_id  = %(me)s AND mp.status = 'confirmed')
    OR EXISTS (SELECT 1 FROM team_members tm
               WHERE tm.team_id = %(team_id)s::bigint
                 AND tm.user_id = %(me)s AND tm.status = 'active')
    OR EXISTS (SELECT 1 FROM users a
               WHERE a.user_id = %(me)s AND a.role = 'admin' AND a.status = 'active'))
ORDER BY msg.created_at DESC, msg.message_id DESC
LIMIT 50;

-- @R-MS-2  READ: my private messages, sent and received (FR-27).
SELECT msg.message_id, msg.created_at, msg.match_id, msg.team_id,
       COALESCE(m.title, t.name) AS about,
       (msg.sender_id = %(me)s) AS sent_by_me,
       CASE WHEN msg.sender_id = %(me)s THEN msg.recipient_id
            ELSE msg.sender_id END AS other_id,
       COALESCE(op.first_name || ' ' || op.last_name, 'Deleted user') AS other_person,
       CASE WHEN msg.deleted_at IS NOT NULL THEN '(message deleted)'
            ELSE msg.body
       END AS body
FROM messages msg
LEFT JOIN matches m          ON m.match_id = msg.match_id
LEFT JOIN teams t            ON t.team_id  = msg.team_id
LEFT JOIN player_profiles op ON op.user_id = CASE WHEN msg.sender_id = %(me)s
                                                  THEN msg.recipient_id
                                                  ELSE msg.sender_id END
WHERE msg.recipient_id IS NOT NULL
  AND %(me)s IN (msg.sender_id, msg.recipient_id)
  AND NOT msg.is_hidden
ORDER BY msg.created_at DESC, msg.message_id DESC
LIMIT 50;

-- @U-MS-1  UPDATE (moderation): an admin hides or shows a message again (FR-27).
UPDATE messages msg
SET    is_hidden = %(is_hidden)s
WHERE  msg.message_id = %(message_id)s
  AND  EXISTS (SELECT 1 FROM users a
               WHERE a.user_id = %(me)s AND a.role = 'admin' AND a.status = 'active')
RETURNING msg.message_id, msg.is_hidden;

-- @D-MS-1  DELETE (soft): the sender deletes their own message (FR-27).
--          The row stays for moderation and room history, readers see
--          "(message deleted)" instead of the text.
UPDATE messages
SET    deleted_at = now()
WHERE  message_id = %(message_id)s
  AND  sender_id  = %(me)s
  AND  deleted_at IS NULL
RETURNING message_id, deleted_at;

-- @D-MS-2  DELETE (hard): an admin removes a message completely (FR-27),
--          for example content that must not be stored at all.
DELETE FROM messages msg
WHERE  msg.message_id = %(message_id)s
  AND  EXISTS (SELECT 1 FROM users a
               WHERE a.user_id = %(me)s AND a.role = 'admin' AND a.status = 'active')
RETURNING msg.message_id;
