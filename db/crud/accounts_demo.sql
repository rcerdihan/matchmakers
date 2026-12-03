-- Accounts CRUD demonstration (Ferhat Altın)
-- Run after loading the seed data:
-- docker compose exec -T db psql -U mm_app -d matchmakers -f /db/crud/accounts_demo.sql
-- ROLLBACK discards row changes. PostgreSQL identity sequences can advance.

BEGIN;

-- R1: View the existing seeded demo player's profile.
SELECT p.user_id, p.first_name, p.last_name, p.city, p.district, p.bio
FROM player_profiles p
JOIN users u USING (user_id)
WHERE p.user_id = (SELECT user_id FROM users WHERE email = 'demo@matchmakers.test') AND u.status = 'active';

-- C1: Register a temporary player using the seeded demo password hash.
WITH new_user AS (
    INSERT INTO users (email, password_hash)
    VALUES (lower(trim('accounts-crud-demo@example.invalid')), (SELECT password_hash FROM users WHERE email = 'demo@matchmakers.test'))
    RETURNING user_id
)
INSERT INTO player_profiles (user_id, first_name, last_name, birth_date, city)
SELECT user_id, 'Deniz', 'Demo', DATE '2000-01-01', 'İstanbul'
FROM new_user
RETURNING user_id;

-- Attempt the same registration again. The exception block rolls back
-- the failed statement and checks that the expected unique index rejected it.
DO $$
DECLARE
    violation_name text;
BEGIN
    WITH new_user AS (
        INSERT INTO users (email, password_hash)
        VALUES (lower(trim('ACCOUNTS-CRUD-DEMO@example.invalid')), (SELECT password_hash FROM users WHERE email = 'demo@matchmakers.test'))
        RETURNING user_id
    )
    INSERT INTO player_profiles (user_id, first_name, last_name, birth_date, city)
    SELECT user_id, 'Deniz', 'Demo', DATE '2000-01-01', 'İstanbul'
    FROM new_user;
    RAISE EXCEPTION 'Expected duplicate email to be rejected';
EXCEPTION WHEN unique_violation THEN
    GET STACKED DIAGNOSTICS violation_name = CONSTRAINT_NAME;
    IF violation_name <> 'users_email_uq' THEN
        RAISE;
    END IF;
    RAISE NOTICE 'Expected duplicate email rejected by %', violation_name;
END;
$$;

-- U1: Edit the new profile.
UPDATE player_profiles p
SET first_name = 'Deniz', last_name = 'Demo',
    city = 'İstanbul', district = 'Kadıköy', bio = 'Available for weekend matches.',
    updated_at = now()
FROM users u
WHERE p.user_id = (SELECT user_id FROM users WHERE email = 'accounts-crud-demo@example.invalid') AND u.user_id = p.user_id
  AND u.status = 'active'
RETURNING p.user_id, p.city, p.district, p.bio;

-- C2: Insert a reset token with a demo digest.
INSERT INTO password_reset_tokens (user_id, token_hash)
SELECT user_id, repeat('a', 64)
FROM users
WHERE user_id = (SELECT user_id FROM users WHERE email = 'accounts-crud-demo@example.invalid') AND status = 'active'
FOR UPDATE
RETURNING token_id, user_id, expires_at;

-- D1: Keep the account ID, remove the profile and reset token.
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
    WHERE user_id = (SELECT user_id FROM users WHERE email = 'accounts-crud-demo@example.invalid') AND status <> 'deleted'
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

ROLLBACK;
