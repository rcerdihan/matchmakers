-- Accounts and profiles CRUD (Ferhat Altın)
-- Execute each tagged statement separately with psycopg bound parameters.
-- Supply a scrypt password hash and a SHA-256 reset token digest.
-- Validate registration input and authorize the account ID before execution.
-- Runnable psql walkthrough: db/crud/accounts_demo.sql

-- @C1 Register a user and their profile atomically (FR-01)
WITH new_user AS (
    INSERT INTO users (email, password_hash)
    VALUES (lower(trim(%(email)s)), %(password_hash)s)
    RETURNING user_id
)
INSERT INTO player_profiles (user_id, first_name, last_name, birth_date, city)
SELECT user_id, %(first_name)s, %(last_name)s, %(birth_date)s, %(city)s
FROM new_user
RETURNING user_id;

-- @R1 View an active player's profile (FR-03)
SELECT p.user_id, p.first_name, p.last_name, p.city, p.district, p.bio
FROM player_profiles p
JOIN users u USING (user_id)
WHERE p.user_id = %(user_id)s AND u.status = 'active';

-- @U1 Edit an active player's profile (FR-03)
UPDATE player_profiles p
SET first_name = %(first_name)s, last_name = %(last_name)s,
    city = %(city)s, district = %(district)s, bio = %(bio)s,
    updated_at = now()
FROM users u
WHERE p.user_id = %(user_id)s AND u.user_id = p.user_id
  AND u.status = 'active'
RETURNING p.user_id, p.city, p.district, p.bio;

-- @C2 Create a password reset token for an active account (FR-25)
INSERT INTO password_reset_tokens (user_id, token_hash)
SELECT user_id, %(token_hash)s
FROM users
WHERE user_id = %(user_id)s AND status = 'active'
FOR UPDATE
RETURNING token_id, user_id, expires_at;

-- @D1 Anonymize the account and remove profile and reset tokens (FR-04)
-- Preserve the user ID for existing match history.
WITH anonymized AS (
    UPDATE users
    SET email = 'deleted-' || user_id || '@deleted.invalid',
        password_hash = '!deleted',
        status = 'deleted',
        failed_login_count = 0,
        locked_until = NULL,
        last_login_at = NULL,
        session_version = session_version + 1
    WHERE user_id = %(user_id)s AND status <> 'deleted'
    RETURNING user_id, status
), removed_profile AS (
    DELETE FROM player_profiles p USING anonymized a
    WHERE p.user_id = a.user_id
    RETURNING p.user_id
), removed_tokens AS (
    DELETE FROM password_reset_tokens t USING anonymized a
    WHERE t.user_id = a.user_id
    RETURNING t.token_id
)
SELECT a.user_id, a.status,
       (SELECT count(*) FROM removed_profile) AS profiles_removed,
       (SELECT count(*) FROM removed_tokens) AS tokens_removed
FROM anonymized a;

-- @R2 Lock the account while evaluating a login attempt (FR-02)
SELECT user_id, password_hash, role, status, session_version,
       COALESCE(locked_until > now(), false) AS locked
FROM users
WHERE lower(email) = %(email)s
FOR UPDATE;

-- @U2 Record a failed login; lock on the fifth attempt (NFR-11)
UPDATE users
SET failed_login_count = CASE WHEN locked_until <= now() THEN 1
                              ELSE failed_login_count + 1 END,
    locked_until = CASE WHEN locked_until <= now() THEN NULL
                        WHEN failed_login_count + 1 >= 5 THEN now() + INTERVAL '15 minutes'
                        ELSE NULL END
WHERE user_id = %(user_id)s;

-- @U3 Record successful login and clear the failure counter (FR-02)
UPDATE users
SET failed_login_count = 0, locked_until = NULL, last_login_at = now()
WHERE user_id = %(user_id)s;

-- @U4 Leave all future matches, after organizer handover/cancellation (FR-04)
UPDATE match_participants mp
SET status = 'left', guest_count = 0, guest_note = NULL,
    team_side = NULL, attended = NULL
FROM matches m
WHERE m.match_id = mp.match_id AND mp.user_id = %(user_id)s
  AND m.starts_at > now() AND m.status IN ('scheduled', 'cancelled')
  AND mp.status = 'confirmed'
RETURNING mp.match_id;

-- @R3 List/search accounts (FR-05)
SELECT u.user_id, u.email, u.role, u.status, u.created_at, u.last_login_at,
       pp.first_name, pp.last_name
FROM users u LEFT JOIN player_profiles pp USING (user_id)
WHERE (%(q)s = '' OR strpos(lower(u.email), lower(%(q)s)) > 0
       OR strpos(name_key(COALESCE(pp.first_name || ' ' || pp.last_name, '')), name_key(%(q)s)) > 0
       OR u.user_id::text = %(q)s)
  AND (%(after)s::bigint IS NULL OR u.user_id > %(after)s::bigint)
ORDER BY u.user_id
LIMIT 51;

-- @U5 Manage an account (FR-05). Never reactivate deleted accounts or modify self.
UPDATE users u
SET role = COALESCE(%(role)s, u.role), status = COALESCE(%(status)s, u.status),
    session_version = session_version + 1
WHERE u.user_id = %(target)s AND u.status <> 'deleted'
  AND u.user_id <> %(admin)s
  AND EXISTS (SELECT 1 FROM users a WHERE a.user_id = %(admin)s
              AND a.role = 'admin' AND a.status = 'active')
RETURNING u.user_id;

-- @R4 Sports and skill levels on a public profile (FR-03)
SELECT s.name AS sport, ps.skill_level, p.name AS position, ps.looking_for_team
FROM player_sports ps JOIN sports s USING (sport_id)
LEFT JOIN positions p ON p.position_id = ps.preferred_position_id
WHERE ps.user_id = %(user_id)s
ORDER BY s.name;

-- @R5 Lock active account for password changes/deletion (FR-03, FR-04, FR-25)
SELECT user_id, password_hash, session_version
FROM users
WHERE user_id = %(user_id)s AND status = 'active'
FOR UPDATE;

-- @U6 Set a new password and invalidate old sessions (FR-03, FR-25)
UPDATE users
SET password_hash = %(password_hash)s, failed_login_count = 0,
    locked_until = NULL, session_version = session_version + 1
WHERE user_id = %(user_id)s AND status = 'active'
RETURNING session_version;

-- @R6 Find an active account for reset without exposing its existence (FR-25)
SELECT user_id, email FROM users
WHERE lower(email) = %(email)s AND status = 'active';

-- @R7 Find a live reset token (FR-25)
SELECT t.user_id
FROM password_reset_tokens t JOIN users u USING (user_id)
WHERE t.token_hash = %(token_hash)s AND t.expires_at > now()
  AND t.used_at IS NULL AND u.status = 'active';

-- @U7 Consume token atomically after locking its account (FR-25)
UPDATE password_reset_tokens
SET used_at = now()
WHERE token_hash = %(token_hash)s AND user_id = %(user_id)s
  AND expires_at > now() AND used_at IS NULL
RETURNING token_id;

-- @U8 Invalidate all outstanding tokens, after a password change (FR-25)
UPDATE password_reset_tokens
SET used_at = now()
WHERE user_id = %(user_id)s AND used_at IS NULL
RETURNING token_id;
