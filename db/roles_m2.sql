-- NFR-03: least-privilege application role. DML only, no DDL, and no
-- UPDATE on derived columns (confirmed_count, reference_price_per_hour)
-- or on courts.sport_id (a court's sport is fixed once created).
-- fee_per_player is a generated column: nobody can write it.
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mm_app') THEN
    CREATE ROLE mm_app LOGIN PASSWORD 'change-me' NOSUPERUSER NOCREATEDB NOCREATEROLE;  -- NFR-03
  END IF;
END $$;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;                            -- NFR-03 (no DDL)
GRANT USAGE ON SCHEMA public TO mm_app;
GRANT SELECT, INSERT, DELETE ON ALL TABLES IN SCHEMA public TO mm_app; -- NFR-03
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO mm_app;

-- full-row UPDATE where no column is derived
GRANT UPDATE ON users, player_profiles, password_reset_tokens, sports, positions,
                venues, match_participants, player_sports, teams, team_members, messages TO mm_app;
-- column-level UPDATE where the table has derived / fixed columns
GRANT UPDATE (venue_id, name, is_indoor, is_active) ON courts TO mm_app;  -- NFR-03, BR-19, FR-10, FR-31
GRANT UPDATE (organizer_id, court_id, title, description, starts_at, ends_at, capacity,
              min_skill, max_skill, court_cost, status, score_a, score_b, result_recorded_at)
      ON matches TO mm_app;                                            -- NFR-03, BR-10, BR-19

GRANT EXECUTE ON FUNCTION refresh_reference_prices() TO mm_app;        -- NFR-12, Q-07
ALTER ROLE mm_app SET statement_timeout = '5s';                        -- NFR-05
ALTER ROLE mm_app SET idle_in_transaction_session_timeout = '30s';     -- NFR-05
