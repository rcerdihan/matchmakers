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
