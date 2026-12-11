\set ON_ERROR_STOP on
BEGIN;

DO $$
DECLARE
    uid bigint;
    test_email text := 'constraint-' || gen_random_uuid() || '@example.test';
BEGIN
    INSERT INTO users (email, password_hash)
    VALUES (test_email, 'test-only') RETURNING user_id INTO uid;
    INSERT INTO player_profiles (user_id, first_name, last_name, birth_date, city)
    VALUES (uid, 'Test', 'Player', DATE '2000-01-01', 'Istanbul');

    BEGIN
        INSERT INTO users (email, password_hash) VALUES (upper(test_email), 'test-only');
        RAISE EXCEPTION 'Expected case-insensitive duplicate to fail';
    EXCEPTION WHEN unique_violation THEN
        RAISE NOTICE 'PASS [%]: %', SQLSTATE, SQLERRM;
    END;
    BEGIN
        UPDATE users SET status = 'unknown' WHERE user_id = uid;
        RAISE EXCEPTION 'Expected invalid status to fail';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'PASS [%]: %', SQLSTATE, SQLERRM;
    END;
    BEGIN
        INSERT INTO player_profiles (user_id, first_name, last_name, birth_date, city)
        VALUES (uid, 'Test', 'Duplicate', DATE '2000-01-01', 'Istanbul');
        RAISE EXCEPTION 'Expected a duplicate profile to fail';
    EXCEPTION WHEN unique_violation THEN
        RAISE NOTICE 'PASS [%]: %', SQLSTATE, SQLERRM;
    END;
    BEGIN
        UPDATE player_profiles SET birth_date = DATE '1899-12-31' WHERE user_id = uid;
        RAISE EXCEPTION 'Expected invalid birth date to fail';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'PASS [%]: %', SQLSTATE, SQLERRM;
    END;
    BEGIN
        INSERT INTO password_reset_tokens (user_id, token_hash)
        VALUES (-1, repeat('a', 64));
        RAISE EXCEPTION 'Expected an orphan token to fail';
    EXCEPTION WHEN foreign_key_violation THEN
        RAISE NOTICE 'PASS [%]: %', SQLSTATE, SQLERRM;
    END;
    BEGIN
        INSERT INTO password_reset_tokens (user_id, token_hash)
        VALUES (uid, repeat('z', 64));
        RAISE EXCEPTION 'Expected an invalid digest to fail';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'PASS [%]: %', SQLSTATE, SQLERRM;
    END;
    BEGIN
        INSERT INTO password_reset_tokens (user_id, token_hash, expires_at)
        VALUES (uid, repeat('a', 64), now() + interval '31 minutes');
        RAISE EXCEPTION 'Expected invalid expiry to fail';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'PASS [%]: %', SQLSTATE, SQLERRM;
    END;
END $$;

ROLLBACK;
