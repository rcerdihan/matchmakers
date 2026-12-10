-- =====================================================================
--  sports / positions / messages CRUD walkthrough with seed data
--  (Eren Yahya Yöndeş)
--  The statements are those of db/crud/catalog_messaging.sql with the
--  parameters filled in through psql variables (:name). Everything runs
--  in ONE transaction that is rolled back at the end, so the database is
--  left unchanged. The expected rejections (unique, check and foreign key
--  violations) run inside DO blocks that check the constraint name.
--
--  Run as the application role, to show it has enough privileges:
--    docker compose exec -T db psql -U mm_app -d matchmakers -f /db/crud/catalog_messaging_demo.sql
--  (uses psql's \gset, so run it with psql, not DBeaver)
-- =====================================================================

\set ON_ERROR_STOP on
\pset footer off
BEGIN;

-- ---------------------------------------------------------------------
-- People and rooms from the seed data
--   admin_id     admin@matchmakers.test
--   demo_id      demo@matchmakers.test (Deniz Yılmaz), a player
--   match_id     an upcoming match the demo player has joined; organizer_id is its organizer
--   outsider_id  an active player who is not in that match
--   team_id      a team the demo player is an active member of
-- ---------------------------------------------------------------------
SELECT user_id AS admin_id FROM users WHERE email = 'admin@matchmakers.test' \gset
SELECT user_id AS demo_id  FROM users WHERE email = 'demo@matchmakers.test'  \gset

SELECT m.match_id, m.organizer_id
FROM matches m
JOIN match_participants mp ON mp.match_id = m.match_id
WHERE mp.user_id = :demo_id AND mp.status = 'confirmed'
  AND m.organizer_id <> :demo_id AND m.status = 'scheduled'
ORDER BY m.starts_at
LIMIT 1 \gset

SELECT u.user_id AS outsider_id
FROM users u
WHERE u.status = 'active' AND u.role = 'player' AND u.user_id <> :demo_id
  AND NOT EXISTS (SELECT 1 FROM match_participants mp
                  WHERE mp.match_id = :match_id AND mp.user_id = u.user_id)
ORDER BY u.user_id
LIMIT 1 \gset

SELECT team_id FROM team_members
WHERE user_id = :demo_id AND status = 'active'
ORDER BY team_id LIMIT 1 \gset

\echo 'admin_id=' :admin_id ' demo_id=' :demo_id ' match_id=' :match_id ' organizer_id=' :organizer_id ' outsider_id=' :outsider_id ' team_id=' :team_id


-- =====================================================================
--  A. sports
-- =====================================================================

\echo '\n== R-SP-1  active sports with position and player counts'
SELECT s.sport_id, s.name, s.default_team_size, s.is_active,
       (SELECT COUNT(*) FROM positions p     WHERE p.sport_id = s.sport_id)  AS positions,
       (SELECT COUNT(*) FROM player_sports ps WHERE ps.sport_id = s.sport_id) AS players
FROM sports s
WHERE s.is_active OR FALSE
ORDER BY s.name;

\echo '\n== C-SP-1  a player tries to add a sport -> 0 rows (admins only)'
INSERT INTO sports (name, default_team_size)
SELECT trim('Padel'), 2
WHERE EXISTS (SELECT 1 FROM users a
              WHERE a.user_id = :demo_id AND a.role = 'admin' AND a.status = 'active')
RETURNING sport_id, name, default_team_size, is_active;

\echo '\n== C-SP-1  the admin adds Padel (2 per side)'
INSERT INTO sports (name, default_team_size)
SELECT trim('  Padel '), 2
WHERE EXISTS (SELECT 1 FROM users a
              WHERE a.user_id = :admin_id AND a.role = 'admin' AND a.status = 'active')
RETURNING sport_id, name, default_team_size, is_active;

SELECT sport_id AS new_sport_id FROM sports WHERE name = 'Padel' \gset

\echo '\n== constraint checks: duplicate name in another case, team size 12'
DO $$
DECLARE c text;
BEGIN
    INSERT INTO sports (name, default_team_size) VALUES ('PADEL', 2);
    RAISE EXCEPTION 'expected sports_name_uq to reject the duplicate';
EXCEPTION WHEN unique_violation THEN
    GET STACKED DIAGNOSTICS c = CONSTRAINT_NAME;
    IF c <> 'sports_name_uq' THEN RAISE; END IF;
    RAISE NOTICE 'rejected as expected by %', c;
END $$;

DO $$
DECLARE c text;
BEGIN
    INSERT INTO sports (name, default_team_size) VALUES ('Rugby', 12);
    RAISE EXCEPTION 'expected sports_team_size_chk to reject team size 12';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS c = CONSTRAINT_NAME;
    IF c <> 'sports_team_size_chk' THEN RAISE; END IF;
    RAISE NOTICE 'rejected as expected by %', c;
END $$;

\echo '\n== U-SP-1  the admin renames it and retires it (is_active = FALSE)'
UPDATE sports s
SET    name              = trim('Padel Tennis'),
       default_team_size = 2,
       is_active         = FALSE
WHERE  s.sport_id = :new_sport_id
  AND  EXISTS (SELECT 1 FROM users a
               WHERE a.user_id = :admin_id AND a.role = 'admin' AND a.status = 'active')
RETURNING s.sport_id, s.name, s.default_team_size, s.is_active;

\echo '\n== R-SP-1  admin view including retired sports'
SELECT s.sport_id, s.name, s.default_team_size, s.is_active,
       (SELECT COUNT(*) FROM positions p     WHERE p.sport_id = s.sport_id)  AS positions,
       (SELECT COUNT(*) FROM player_sports ps WHERE ps.sport_id = s.sport_id) AS players
FROM sports s
WHERE s.is_active OR TRUE
ORDER BY s.name;


-- =====================================================================
--  B. positions
-- =====================================================================

\echo '\n== R-PO-1  football positions and how many active players prefer each'
SELECT p.position_id, p.code, p.name,
       COUNT(u.user_id) AS players_preferring
FROM positions p
LEFT JOIN player_sports ps ON ps.preferred_position_id = p.position_id
LEFT JOIN users u          ON u.user_id = ps.user_id AND u.status = 'active'
WHERE p.sport_id = (SELECT sport_id FROM sports WHERE name = 'Football')
GROUP BY p.position_id
ORDER BY p.position_id;

\echo '\n== C-PO-1  the admin adds two positions to the new sport (code is upper-cased)'
INSERT INTO positions (sport_id, code, name)
SELECT s.sport_id, upper(trim('dr')), trim('Drive')
FROM sports s
WHERE s.sport_id = :new_sport_id
  AND EXISTS (SELECT 1 FROM users a
              WHERE a.user_id = :admin_id AND a.role = 'admin' AND a.status = 'active')
RETURNING position_id, sport_id, code, name;

INSERT INTO positions (sport_id, code, name)
SELECT s.sport_id, upper(trim('rv')), trim('Reves')
FROM sports s
WHERE s.sport_id = :new_sport_id
  AND EXISTS (SELECT 1 FROM users a
              WHERE a.user_id = :admin_id AND a.role = 'admin' AND a.status = 'active')
RETURNING position_id, sport_id, code, name;

SELECT position_id AS drive_id FROM positions WHERE sport_id = :new_sport_id AND code = 'DR' \gset
SELECT position_id AS reves_id FROM positions WHERE sport_id = :new_sport_id AND code = 'RV' \gset

\echo '\n== constraint check: the same code twice in one sport'
DO $$
DECLARE c text;
BEGIN
    INSERT INTO positions (sport_id, code, name)
    SELECT sport_id, 'DR', 'Drive 2' FROM sports WHERE name = 'Padel Tennis';
    RAISE EXCEPTION 'expected positions_code_uq to reject the duplicate code';
EXCEPTION WHEN unique_violation THEN
    GET STACKED DIAGNOSTICS c = CONSTRAINT_NAME;
    IF c <> 'positions_code_uq' THEN RAISE; END IF;
    RAISE NOTICE 'rejected as expected by %', c;
END $$;

\echo '\n== U-PO-1  the admin renames Reves'
UPDATE positions p
SET    code = upper(trim('rev')),
       name = trim('Revés (left side)')
WHERE  p.position_id = :reves_id
  AND  EXISTS (SELECT 1 FROM users a
               WHERE a.user_id = :admin_id AND a.role = 'admin' AND a.status = 'active')
RETURNING p.position_id, p.sport_id, p.code, p.name;

\echo '\n== R-PO-1  positions of the new sport'
SELECT p.position_id, p.code, p.name,
       COUNT(u.user_id) AS players_preferring
FROM positions p
LEFT JOIN player_sports ps ON ps.preferred_position_id = p.position_id
LEFT JOIN users u          ON u.user_id = ps.user_id AND u.status = 'active'
WHERE p.sport_id = :new_sport_id
GROUP BY p.position_id
ORDER BY p.position_id;

\echo '\n== D-PO-1  the admin deletes Drive'
DELETE FROM positions p
WHERE  p.position_id = :drive_id
  AND  EXISTS (SELECT 1 FROM users a
               WHERE a.user_id = :admin_id AND a.role = 'admin' AND a.status = 'active')
RETURNING p.position_id, p.sport_id, p.code, p.name;

\echo '\n== D-SP-1  the admin deletes the unused sport; its last position goes with it (CASCADE)'
DELETE FROM sports s
WHERE  s.sport_id = :new_sport_id
  AND  EXISTS (SELECT 1 FROM users a
               WHERE a.user_id = :admin_id AND a.role = 'admin' AND a.status = 'active')
RETURNING s.sport_id, s.name;

SELECT COUNT(*) AS positions_left_for_deleted_sport FROM positions WHERE sport_id = :new_sport_id;

\echo '\n== constraint check: Football is used by courts, teams and players -> RESTRICT'
DO $$
DECLARE c text;
BEGIN
    DELETE FROM sports WHERE name = 'Football';
    RAISE EXCEPTION 'expected a foreign key to protect Football';
EXCEPTION WHEN foreign_key_violation THEN
    GET STACKED DIAGNOSTICS c = CONSTRAINT_NAME;
    RAISE NOTICE 'rejected as expected by %', c;
END $$;


-- =====================================================================
--  C. messages
-- =====================================================================

\echo '\n== C-MS-1  the demo player posts in the match room'
INSERT INTO messages (match_id, team_id, sender_id, body)
SELECT :match_id::bigint, NULL::bigint, u.user_id, trim('  Ben geliyorum, top bende.  ')
FROM users u
WHERE u.user_id = :demo_id
  AND u.status  = 'active'
  AND (EXISTS (SELECT 1 FROM match_participants mp
               WHERE mp.match_id = :match_id::bigint
                 AND mp.user_id  = u.user_id AND mp.status = 'confirmed')
    OR EXISTS (SELECT 1 FROM team_members tm
               WHERE tm.team_id = NULL::bigint
                 AND tm.user_id = u.user_id AND tm.status = 'active'))
RETURNING message_id, match_id, team_id, sender_id, created_at;

\echo '\n== C-MS-1  an outsider tries to post in the same room -> 0 rows (BR-24)'
INSERT INTO messages (match_id, team_id, sender_id, body)
SELECT :match_id::bigint, NULL::bigint, u.user_id, trim('Ben de gelebilir miyim?')
FROM users u
WHERE u.user_id = :outsider_id
  AND u.status  = 'active'
  AND (EXISTS (SELECT 1 FROM match_participants mp
               WHERE mp.match_id = :match_id::bigint
                 AND mp.user_id  = u.user_id AND mp.status = 'confirmed')
    OR EXISTS (SELECT 1 FROM team_members tm
               WHERE tm.team_id = NULL::bigint
                 AND tm.user_id = u.user_id AND tm.status = 'active'))
RETURNING message_id, match_id, team_id, sender_id, created_at;

\echo '\n== C-MS-1  the demo player (captain) posts in the team room'
INSERT INTO messages (match_id, team_id, sender_id, body)
SELECT NULL::bigint, :team_id::bigint, u.user_id, trim('Perşembe antrenmanı 20:00''de.')
FROM users u
WHERE u.user_id = :demo_id
  AND u.status  = 'active'
  AND (EXISTS (SELECT 1 FROM match_participants mp
               WHERE mp.match_id = NULL::bigint
                 AND mp.user_id  = u.user_id AND mp.status = 'confirmed')
    OR EXISTS (SELECT 1 FROM team_members tm
               WHERE tm.team_id = :team_id::bigint
                 AND tm.user_id = u.user_id AND tm.status = 'active'))
RETURNING message_id, match_id, team_id, sender_id, created_at;

SELECT message_id AS room_msg_id FROM messages
WHERE sender_id = :demo_id AND body = 'Ben geliyorum, top bende.' \gset
SELECT message_id AS team_msg_id FROM messages
WHERE sender_id = :demo_id AND body = 'Perşembe antrenmanı 20:00''de.' \gset

\echo '\n== constraint checks: a message in two rooms at once, an empty message'
DO $$
DECLARE c text;
BEGIN
    INSERT INTO messages (match_id, team_id, sender_id, body)
    SELECT (SELECT match_id FROM matches ORDER BY match_id LIMIT 1),
           (SELECT team_id  FROM teams   ORDER BY team_id  LIMIT 1),
           (SELECT user_id  FROM users WHERE email = 'demo@matchmakers.test'), 'x';
    RAISE EXCEPTION 'expected msg_room_chk to reject a message in two rooms';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS c = CONSTRAINT_NAME;
    IF c <> 'msg_room_chk' THEN RAISE; END IF;
    RAISE NOTICE 'rejected as expected by %', c;
END $$;

DO $$
DECLARE c text;
BEGIN
    INSERT INTO messages (team_id, sender_id, body)
    SELECT (SELECT team_id FROM teams ORDER BY team_id LIMIT 1),
           (SELECT user_id FROM users WHERE email = 'demo@matchmakers.test'), trim('   ');
    RAISE EXCEPTION 'expected msg_body_chk to reject an empty message';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS c = CONSTRAINT_NAME;
    IF c <> 'msg_body_chk' THEN RAISE; END IF;
    RAISE NOTICE 'rejected as expected by %', c;
END $$;

\echo '\n== C-MS-2  the demo player asks the organizer privately'
INSERT INTO messages (match_id, team_id, sender_id, recipient_id, body)
SELECT :match_id::bigint, NULL::bigint, :demo_id, :organizer_id, trim('Kaleci eksik mi, eldiven getireyim mi?')
FROM (SELECT m.organizer_id AS owner_id FROM matches m WHERE m.match_id = :match_id::bigint
      UNION ALL
      SELECT t.captain_id FROM teams t WHERE t.team_id = NULL::bigint) room
WHERE room.owner_id IN (:demo_id, :organizer_id)
  AND EXISTS (SELECT 1 FROM users s WHERE s.user_id = :demo_id      AND s.status = 'active')
  AND EXISTS (SELECT 1 FROM users r WHERE r.user_id = :organizer_id AND r.status = 'active')
RETURNING message_id, match_id, team_id, sender_id, recipient_id, created_at;

\echo '\n== C-MS-2  the organizer replies'
INSERT INTO messages (match_id, team_id, sender_id, recipient_id, body)
SELECT :match_id::bigint, NULL::bigint, :organizer_id, :demo_id, trim('Evet, getirirsen iyi olur.')
FROM (SELECT m.organizer_id AS owner_id FROM matches m WHERE m.match_id = :match_id::bigint
      UNION ALL
      SELECT t.captain_id FROM teams t WHERE t.team_id = NULL::bigint) room
WHERE room.owner_id IN (:organizer_id, :demo_id)
  AND EXISTS (SELECT 1 FROM users s WHERE s.user_id = :organizer_id AND s.status = 'active')
  AND EXISTS (SELECT 1 FROM users r WHERE r.user_id = :demo_id      AND r.status = 'active')
RETURNING message_id, match_id, team_id, sender_id, recipient_id, created_at;

\echo '\n== C-MS-2  an outsider writes to the demo player (not the organizer) -> 0 rows (BR-24)'
INSERT INTO messages (match_id, team_id, sender_id, recipient_id, body)
SELECT :match_id::bigint, NULL::bigint, :outsider_id, :demo_id, trim('Merhaba!')
FROM (SELECT m.organizer_id AS owner_id FROM matches m WHERE m.match_id = :match_id::bigint
      UNION ALL
      SELECT t.captain_id FROM teams t WHERE t.team_id = NULL::bigint) room
WHERE room.owner_id IN (:outsider_id, :demo_id)
  AND EXISTS (SELECT 1 FROM users s WHERE s.user_id = :outsider_id AND s.status = 'active')
  AND EXISTS (SELECT 1 FROM users r WHERE r.user_id = :demo_id     AND r.status = 'active')
RETURNING message_id, match_id, team_id, sender_id, recipient_id, created_at;

\echo '\n== R-MS-1  match room as seen by the demo player (LIMIT 5 here, 50 in the app)'
SELECT msg.message_id, msg.kind, msg.created_at, msg.sender_id,
       CASE WHEN msg.kind = 'system' THEN 'MatchMakers'
            ELSE COALESCE(pp.first_name || ' ' || pp.last_name, 'Deleted user')
       END AS sender,
       msg.recipient_id,
       CASE WHEN msg.deleted_at IS NOT NULL THEN '(message deleted)'
            ELSE msg.body
       END AS body
FROM messages msg
LEFT JOIN player_profiles pp ON pp.user_id = msg.sender_id
WHERE (msg.match_id = :match_id::bigint OR msg.team_id = NULL::bigint)
  AND NOT msg.is_hidden
  AND (msg.recipient_id IS NULL OR :demo_id IN (msg.sender_id, msg.recipient_id))
  AND (EXISTS (SELECT 1 FROM match_participants mp
               WHERE mp.match_id = :match_id::bigint
                 AND mp.user_id  = :demo_id AND mp.status = 'confirmed')
    OR EXISTS (SELECT 1 FROM team_members tm
               WHERE tm.team_id = NULL::bigint
                 AND tm.user_id = :demo_id AND tm.status = 'active')
    OR EXISTS (SELECT 1 FROM users a
               WHERE a.user_id = :demo_id AND a.role = 'admin' AND a.status = 'active'))
ORDER BY msg.created_at DESC, msg.message_id DESC
LIMIT 5;

\echo '\n== R-MS-1  the outsider cannot read the room -> 0 rows'
SELECT msg.message_id, msg.body
FROM messages msg
WHERE (msg.match_id = :match_id::bigint OR msg.team_id = NULL::bigint)
  AND NOT msg.is_hidden
  AND (msg.recipient_id IS NULL OR :outsider_id IN (msg.sender_id, msg.recipient_id))
  AND (EXISTS (SELECT 1 FROM match_participants mp
               WHERE mp.match_id = :match_id::bigint
                 AND mp.user_id  = :outsider_id AND mp.status = 'confirmed')
    OR EXISTS (SELECT 1 FROM team_members tm
               WHERE tm.team_id = NULL::bigint
                 AND tm.user_id = :outsider_id AND tm.status = 'active')
    OR EXISTS (SELECT 1 FROM users a
               WHERE a.user_id = :outsider_id AND a.role = 'admin' AND a.status = 'active'))
LIMIT 5;

\echo '\n== R-MS-2  private messages of the demo player (LIMIT 5 here)'
SELECT msg.message_id, msg.created_at, msg.match_id, msg.team_id,
       COALESCE(m.title, t.name) AS about,
       (msg.sender_id = :demo_id) AS sent_by_me,
       COALESCE(op.first_name || ' ' || op.last_name, 'Deleted user') AS other_person,
       CASE WHEN msg.deleted_at IS NOT NULL THEN '(message deleted)'
            ELSE msg.body
       END AS body
FROM messages msg
LEFT JOIN matches m          ON m.match_id = msg.match_id
LEFT JOIN teams t            ON t.team_id  = msg.team_id
LEFT JOIN player_profiles op ON op.user_id = CASE WHEN msg.sender_id = :demo_id
                                                  THEN msg.recipient_id
                                                  ELSE msg.sender_id END
WHERE msg.recipient_id IS NOT NULL
  AND :demo_id IN (msg.sender_id, msg.recipient_id)
  AND NOT msg.is_hidden
ORDER BY msg.created_at DESC, msg.message_id DESC
LIMIT 5;

\echo '\n== U-MS-1  a player tries to hide a message -> 0 rows (admins only)'
UPDATE messages msg
SET    is_hidden = TRUE
WHERE  msg.message_id = :room_msg_id
  AND  EXISTS (SELECT 1 FROM users a
               WHERE a.user_id = :outsider_id AND a.role = 'admin' AND a.status = 'active')
RETURNING msg.message_id, msg.is_hidden;

\echo '\n== U-MS-1  the admin hides the match-room message'
UPDATE messages msg
SET    is_hidden = TRUE
WHERE  msg.message_id = :room_msg_id
  AND  EXISTS (SELECT 1 FROM users a
               WHERE a.user_id = :admin_id AND a.role = 'admin' AND a.status = 'active')
RETURNING msg.message_id, msg.is_hidden;

\echo '\n== D-MS-1  the outsider tries to delete the demo player''s message -> 0 rows'
UPDATE messages
SET    deleted_at = now()
WHERE  message_id = :team_msg_id
  AND  sender_id  = :outsider_id
  AND  deleted_at IS NULL
RETURNING message_id, deleted_at;

\echo '\n== D-MS-1  the demo player deletes their own team-room message (soft delete)'
UPDATE messages
SET    deleted_at = now()
WHERE  message_id = :team_msg_id
  AND  sender_id  = :demo_id
  AND  deleted_at IS NULL
RETURNING message_id, deleted_at;

\echo '\n== R-MS-1  team room now shows the placeholder (LIMIT 3)'
SELECT msg.message_id, msg.kind,
       CASE WHEN msg.kind = 'system' THEN 'MatchMakers'
            ELSE COALESCE(pp.first_name || ' ' || pp.last_name, 'Deleted user')
       END AS sender,
       CASE WHEN msg.deleted_at IS NOT NULL THEN '(message deleted)'
            ELSE msg.body
       END AS body
FROM messages msg
LEFT JOIN player_profiles pp ON pp.user_id = msg.sender_id
WHERE (msg.match_id = NULL::bigint OR msg.team_id = :team_id::bigint)
  AND NOT msg.is_hidden
  AND (msg.recipient_id IS NULL OR :demo_id IN (msg.sender_id, msg.recipient_id))
ORDER BY msg.created_at DESC, msg.message_id DESC
LIMIT 3;

\echo '\n== D-MS-2  the admin removes the hidden message completely'
DELETE FROM messages msg
WHERE  msg.message_id = :room_msg_id
  AND  EXISTS (SELECT 1 FROM users a
               WHERE a.user_id = :admin_id AND a.role = 'admin' AND a.status = 'active')
RETURNING msg.message_id;

ROLLBACK;
\echo '\nROLLBACK: the database is unchanged.'
