-- =====================================================================
--  MatchMakers - Amateur Sports Matchmaking Platform
--  Milestone 2 schema (13 tables)            Target DBMS: PostgreSQL 16
--  Raw SQL only (Flask + psycopg, no ORM).
--
--  Traceability tags (end-of-line comments) refer to the revised
--  Milestone 1 proposal (23.10.2026):
--    FR-xx  functional requirement     NFR-xx  non-functional requirement
--    BR-xx  business rule (6.3)        Q-xx    complex query (complex_queries_m2.sql)
--  A tag means "this line implements or is used by that item".
--  File-wide: all time columns are TIMESTAMPTZ, stored in UTC and shown in
--  Europe/Istanbul (BR-16, NFR-09); this file is the first step of the
--  one-command database rebuild (NFR-08).
-- =====================================================================

BEGIN;

-- btree_gist: lets the court double-booking EXCLUDE constraint (BR-18)
-- combine "=" on court_id with "&&" on a time range in one GiST index.
CREATE EXTENSION IF NOT EXISTS btree_gist;

-- name_key(): case-insensitive comparison key for names (BR-07, M4 fix),
-- used by venues_name_uq and courts_name_uq; any unique name index can use it.
-- The database collation is en_US.utf8, so plain lower() turns the capital
-- I into i, while Turkish writes it as the dotless ı: 'AVCILAR' and
-- 'Avcılar' were two different names, and so was 'Avcilar' typed without a
-- Turkish keyboard. name_key() first maps İ, I and ı to i, then lowercases;
-- the three spellings get the same key. IMMUTABLE, so it can be indexed.
CREATE FUNCTION name_key(text) RETURNS text
    LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
    RETURN lower(translate($1, 'İIı', 'iii'));

-- ---------------------------------------------------------------------
-- 1. users  (Ferhat Altin) - login accounts. Never hard-deleted while
--    history exists: account deletion anonymizes the row (FR-04, BR-15).
-- ---------------------------------------------------------------------
CREATE TABLE users (
    user_id             BIGINT       GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email               VARCHAR(254) NOT NULL,                                              -- FR-01, FR-02
    password_hash       VARCHAR(255) NOT NULL,                                              -- FR-03, FR-25, NFR-01
    role                VARCHAR(10)  NOT NULL DEFAULT 'player',                             -- FR-05, NFR-02
    status              VARCHAR(10)  NOT NULL DEFAULT 'active',                             -- FR-02, FR-04, FR-05
    failed_login_count  SMALLINT     NOT NULL DEFAULT 0,                                    -- FR-02, NFR-11
    locked_until        TIMESTAMPTZ,                                                        -- NFR-11
    session_version     INTEGER      NOT NULL DEFAULT 1,                                    -- FR-25, NFR-01
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT now(),                                -- BR-16, Q-02
    last_login_at       TIMESTAMPTZ,                                                        -- FR-02
    CONSTRAINT users_email_chk   CHECK (email LIKE '_%@_%'),                                -- FR-01, NFR-06
    CONSTRAINT users_role_chk    CHECK (role   IN ('player', 'admin')),                 -- BR-02, FR-05
    CONSTRAINT users_status_chk  CHECK (status IN ('active', 'suspended', 'deleted')),  -- BR-02, FR-04
    CONSTRAINT users_failed_chk  CHECK (failed_login_count >= 0),                       -- BR-02, NFR-11
    CONSTRAINT users_session_chk CHECK (session_version >= 1)                           -- FR-25
);
CREATE UNIQUE INDEX users_email_uq ON users (lower(email));                            -- BR-01, FR-01, FR-02

-- ---------------------------------------------------------------------
-- 2. player_profiles  (Ferhat Altin) - weak entity of users, 1:1.
--    PK = FK; deleted on account deletion (KVKK), users row stays.
-- ---------------------------------------------------------------------
CREATE TABLE player_profiles (
    user_id     BIGINT       PRIMARY KEY REFERENCES users (user_id) ON DELETE CASCADE,  -- BR-03, FR-01, FR-04, NFR-01
    first_name  VARCHAR(50)  NOT NULL,
    last_name   VARCHAR(50)  NOT NULL,
    birth_date  DATE         NOT NULL,                                                      -- FR-01
    city        VARCHAR(50)  NOT NULL,                                                      -- FR-03, FR-08, Q-03
    district    VARCHAR(50),
    bio         VARCHAR(500),                                                               -- FR-03
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
    -- plausibility only; the 18+ rule (BR-04) is checked in the registration transaction
    CONSTRAINT profiles_birth_chk CHECK (birth_date >= DATE '1900-01-01')                   -- BR-04
);
CREATE INDEX profiles_location_idx ON player_profiles (city, district);                     -- FR-08, Q-03

-- ---------------------------------------------------------------------
-- 3. password_reset_tokens  (Ferhat Altin) - FR-25, BR-26
-- ---------------------------------------------------------------------
CREATE TABLE password_reset_tokens (
    token_id    BIGINT       GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     BIGINT       NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,         -- FR-25
    token_hash  CHAR(64)     NOT NULL,                     -- SHA-256 hex digest, never the token  [BR-26, NFR-01]
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ  NOT NULL DEFAULT now() + INTERVAL '30 minutes',                -- BR-26, NFR-12
    used_at     TIMESTAMPTZ,                                                                -- FR-25
    CONSTRAINT prt_hash_uq    UNIQUE (token_hash),                                          -- BR-26
    CONSTRAINT prt_hash_chk   CHECK (token_hash ~ '^[0-9a-f]{64}$'),                        -- BR-26
    CONSTRAINT prt_expiry_chk CHECK (expires_at > created_at                                -- BR-26
                                     AND expires_at <= created_at + INTERVAL '30 minutes'),
    CONSTRAINT prt_used_chk   CHECK (used_at IS NULL OR used_at >= created_at)
);
CREATE INDEX prt_user_idx ON password_reset_tokens (user_id);                               -- FR-25

-- ---------------------------------------------------------------------
-- 4. sports  (Eren Yahya Yondes) - catalog, FR-06
-- ---------------------------------------------------------------------
CREATE TABLE sports (
    sport_id           SMALLINT     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name               VARCHAR(40)  NOT NULL,                                               -- FR-06
    default_team_size  SMALLINT     NOT NULL,              -- players per side  [FR-06, FR-09, FR-11, FR-18, Q-04]
    is_active          BOOLEAN      NOT NULL DEFAULT TRUE,                                  -- FR-06
    CONSTRAINT sports_team_size_chk CHECK (default_team_size BETWEEN 1 AND 11)        -- BR-05
);
CREATE UNIQUE INDEX sports_name_uq ON sports (lower(name));                            -- BR-05

-- ---------------------------------------------------------------------
-- 5. positions  (Eren Yahya Yondes) - 1:N with sports, FR-07
-- ---------------------------------------------------------------------
CREATE TABLE positions (
    position_id  INTEGER      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sport_id     SMALLINT     NOT NULL REFERENCES sports (sport_id) ON DELETE CASCADE,      -- FR-07, Q-04
    code         VARCHAR(5)   NOT NULL,
    name         VARCHAR(40)  NOT NULL,
    CONSTRAINT positions_code_uq      UNIQUE (sport_id, code),                         -- BR-05, FR-07
    CONSTRAINT positions_name_uq      UNIQUE (sport_id, name),                         -- BR-05, FR-07
    -- target of the composite FK that forces "preferred position of the same sport" (BR-06)
    CONSTRAINT positions_sport_pos_uq UNIQUE (sport_id, position_id)                        -- BR-06, FR-15
);

-- ---------------------------------------------------------------------
-- 7. venues  (Ramazan Keskin) - imported (OSM) or player-added, FR-10, FR-31
-- ---------------------------------------------------------------------
CREATE TABLE venues (
    venue_id     INTEGER       GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name         VARCHAR(100)  NOT NULL,
    city         VARCHAR(50)   NOT NULL,
    district     VARCHAR(50)   NOT NULL,
    address      VARCHAR(255),
    latitude     NUMERIC(8,6),
    longitude    NUMERIC(9,6),
    osm_id       VARCHAR(24),                              -- 'way/123456789'; NULL if player-added  [FR-31]
    status       VARCHAR(10)   NOT NULL DEFAULT 'unverified',                               -- FR-31
    created_by   BIGINT        REFERENCES users (user_id)   ON DELETE SET NULL,             -- FR-31
    merged_into  INTEGER       REFERENCES venues (venue_id) ON DELETE RESTRICT,             -- FR-31, BR-27
    is_active    BOOLEAN       NOT NULL DEFAULT TRUE,                                       -- FR-10
    created_at   TIMESTAMPTZ   NOT NULL DEFAULT now(),                                      -- FR-31
    CONSTRAINT venues_osm_uq         UNIQUE (osm_id),
    CONSTRAINT venues_osm_chk        CHECK (osm_id ~ '^(node|way|relation)/[0-9]+$'),       -- FR-31
    CONSTRAINT venues_status_chk     CHECK (status IN ('unverified', 'verified')),     -- BR-27, FR-31
    CONSTRAINT venues_lat_chk        CHECK (latitude  BETWEEN -90  AND 90),            -- BR-07
    CONSTRAINT venues_lon_chk        CHECK (longitude BETWEEN -180 AND 180),
    CONSTRAINT venues_coords_chk     CHECK ((latitude IS NULL) = (longitude IS NULL)),
    CONSTRAINT venues_merge_self_chk CHECK (merged_into <> venue_id),                  -- BR-27
    CONSTRAINT venues_merge_off_chk  CHECK (merged_into IS NULL OR NOT is_active)
);
CREATE UNIQUE INDEX venues_name_uq      ON venues (name_key(name), city, district);    -- BR-07, FR-31
CREATE INDEX        venues_location_idx ON venues (city, district);                         -- FR-12, Q-05, Q-06
CREATE INDEX        venues_creator_idx  ON venues (created_by, created_at) WHERE created_by IS NOT NULL; -- FR-31

-- ---------------------------------------------------------------------
-- 8. courts  (Ramazan Keskin) - the booked unit; one sport per court
-- ---------------------------------------------------------------------
CREATE TABLE courts (
    court_id                  INTEGER       GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    venue_id                  INTEGER       NOT NULL REFERENCES venues (venue_id) ON DELETE CASCADE, -- FR-10, BR-15
    sport_id                  SMALLINT      NOT NULL REFERENCES sports (sport_id) ON DELETE RESTRICT, -- FR-10, BR-07
    name                      VARCHAR(60)   NOT NULL,
    is_indoor                 BOOLEAN       NOT NULL DEFAULT FALSE,                         -- FR-10, Q-06
    reference_price_per_hour  NUMERIC(8,2),                -- derived (BR-19); NULL until match data exists  [FR-10, NFR-03, Q-07]
    created_by                BIGINT        REFERENCES users (user_id) ON DELETE SET NULL,
    is_active                 BOOLEAN       NOT NULL DEFAULT TRUE,                          -- FR-10
    created_at                TIMESTAMPTZ   NOT NULL DEFAULT now(),
    CONSTRAINT courts_price_chk CHECK (reference_price_per_hour >= 0)
);
CREATE UNIQUE INDEX courts_name_uq   ON courts (venue_id, name_key(name));             -- BR-07, FR-10
CREATE INDEX        courts_sport_idx ON courts (sport_id, venue_id);                        -- Q-04, Q-05, Q-06

-- ---------------------------------------------------------------------
-- 9. matches  (Ramazan Keskin) - FR-11 .. FR-14, FR-29
--    The sport of a match is the sport of its court (no sport_id column:
--    court_id -> sport_id would be a transitive dependency).
--    confirmed_count : derived, maintained only by the trigger below (BR-10)
--    fee_per_player  : derived, computed by the DBMS (BR-19)
--    organizer FK    : added after match_participants exists (circular FK)
-- ---------------------------------------------------------------------
CREATE TABLE matches (
    match_id            BIGINT        GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    organizer_id        BIGINT        NOT NULL,                                             -- FR-11, FR-29
    court_id            INTEGER       NOT NULL REFERENCES courts (court_id) ON DELETE RESTRICT, -- FR-11, FR-13, BR-15
    title               VARCHAR(100)  NOT NULL,
    description         VARCHAR(1000),
    starts_at           TIMESTAMPTZ   NOT NULL,                                             -- FR-12, Q-05
    ends_at             TIMESTAMPTZ   NOT NULL,
    capacity            SMALLINT      NOT NULL,                                             -- FR-11, BR-17
    confirmed_count     SMALLINT      NOT NULL DEFAULT 0,                                   -- BR-10, NFR-03, NFR-06, FR-16, FR-28
    min_skill           SMALLINT,                                                           -- FR-11, FR-16, Q-05
    max_skill           SMALLINT,
    court_cost          NUMERIC(8,2)  NOT NULL,                                             -- FR-11, BR-17, BR-19
    fee_per_player      NUMERIC(8,2)  GENERATED ALWAYS AS (ceil(court_cost / capacity)) STORED, -- BR-19, FR-11, NFR-03, Q-05
    status              VARCHAR(10)   NOT NULL DEFAULT 'scheduled',                         -- FR-13, FR-14, NFR-12
    score_a             SMALLINT,                                                           -- FR-14, Q-08
    score_b             SMALLINT,
    result_recorded_at  TIMESTAMPTZ,                                                        -- FR-14, BR-20
    created_at          TIMESTAMPTZ   NOT NULL DEFAULT now(),
    CONSTRAINT matches_time_chk     CHECK (ends_at >= starts_at + INTERVAL '30 minutes'
                                           AND ends_at <= starts_at + INTERVAL '6 hours'),     -- BR-08
    CONSTRAINT matches_capacity_chk CHECK (capacity BETWEEN 2 AND 30),                       -- BR-08
    CONSTRAINT matches_count_chk    CHECK (confirmed_count BETWEEN 0 AND capacity),          -- BR-10
    CONSTRAINT matches_skill_chk    CHECK (min_skill BETWEEN 1 AND 5 AND max_skill BETWEEN 1 AND 5
                                           AND min_skill <= max_skill),                      -- BR-08
    CONSTRAINT matches_skill_pair_chk CHECK ((min_skill IS NULL) = (max_skill IS NULL)),
    CONSTRAINT matches_cost_chk     CHECK (court_cost BETWEEN 0 AND 50000),                  -- BR-19
    CONSTRAINT matches_status_chk   CHECK (status IN ('scheduled', 'cancelled', 'completed', 'unreported')), -- FR-13, FR-14, NFR-12
    CONSTRAINT matches_score_chk    CHECK (score_a >= 0 AND score_b >= 0),
    CONSTRAINT matches_result_chk   CHECK ((score_a IS NULL AND score_b IS NULL)            -- FR-14
                                           OR (status = 'completed'
                                               AND score_a IS NOT NULL AND score_b IS NOT NULL)),
    CONSTRAINT matches_recorded_chk CHECK ((status = 'completed') = (result_recorded_at IS NOT NULL)), -- FR-14
    CONSTRAINT matches_recorded_time_chk CHECK (result_recorded_at >= ends_at),              -- BR-20
    -- BR-18: a court cannot host two non-cancelled matches at overlapping times;
    -- '[)' = half-open range, so 18:00-19:00 and 19:00-20:00 do not conflict.
    CONSTRAINT matches_court_no_overlap EXCLUDE USING gist (                                -- BR-18, FR-11, NFR-06
        court_id WITH =,
        tstzrange(starts_at, ends_at, '[)') WITH &&
    ) WHERE (status <> 'cancelled')
);
CREATE INDEX matches_upcoming_idx  ON matches (starts_at, match_id) WHERE status = 'scheduled';  -- FR-12 keyset, Q-05, NFR-04
CREATE INDEX matches_court_idx     ON matches (court_id, starts_at);                        -- FR-10, Q-06, Q-07
CREATE INDEX matches_organizer_idx ON matches (organizer_id, starts_at);                    -- FR-19, Q-08

-- ---------------------------------------------------------------------
-- 10. match_participants  (Yusuf Cavus) - M:N users <-> matches
--     one row per (match, player); leaving keeps the row (BR-09)
-- ---------------------------------------------------------------------
CREATE TABLE match_participants (
    match_id     BIGINT        NOT NULL REFERENCES matches (match_id)      ON DELETE CASCADE, -- FR-16
    user_id      BIGINT        NOT NULL REFERENCES users (user_id)         ON DELETE RESTRICT, -- FR-16, BR-15
    status       VARCHAR(10)   NOT NULL DEFAULT 'confirmed',
    guest_count  SMALLINT      NOT NULL DEFAULT 0,                                          -- FR-28
    guest_note   VARCHAR(200),                                                              -- FR-28
    team_side    CHAR(1),                                                                   -- FR-18, Q-01, Q-08
    position_id  INTEGER       REFERENCES positions (position_id) ON DELETE SET NULL,       -- FR-16, Q-04
    attended     BOOLEAN,                                                                   -- FR-14, FR-18, Q-09
    joined_at    TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at   TIMESTAMPTZ   NOT NULL DEFAULT now(),
    PRIMARY KEY (match_id, user_id),                                                     -- BR-09
    CONSTRAINT mp_status_chk      CHECK (status IN ('confirmed', 'left', 'removed')),    -- BR-09, FR-17, FR-18
    CONSTRAINT mp_guests_chk      CHECK (guest_count BETWEEN 0 AND 2),                   -- BR-25
    CONSTRAINT mp_guests_conf_chk CHECK (guest_count = 0 OR status = 'confirmed'),       -- BR-25, FR-28
    CONSTRAINT mp_note_chk        CHECK (guest_note IS NULL OR guest_count > 0),
    CONSTRAINT mp_side_chk        CHECK (team_side IN ('A', 'B')),                          -- FR-18
    CONSTRAINT mp_attended_chk    CHECK (attended IS NULL OR status = 'confirmed')       -- BR-12
);
CREATE INDEX mp_user_idx ON match_participants (user_id, status);                           -- FR-19, Q-01, Q-03

-- BR-21: the organizer is one of the match's own participation rows.
-- Deferred to COMMIT so the match and the organizer's row can be inserted
-- in one transaction (whichever comes first).
ALTER TABLE matches ADD CONSTRAINT matches_organizer_fk                                     -- BR-21, FR-11, FR-29, NFR-07
    FOREIGN KEY (match_id, organizer_id) REFERENCES match_participants (match_id, user_id)
    DEFERRABLE INITIALLY DEFERRED;

-- ---------------------------------------------------------------------
-- 11. player_sports  (Yusuf Cavus) - M:N player_profiles <-> sports, FR-15
-- ---------------------------------------------------------------------
CREATE TABLE player_sports (
    user_id                BIGINT       NOT NULL REFERENCES player_profiles (user_id) ON DELETE CASCADE, -- FR-15, BR-03
    sport_id               SMALLINT     NOT NULL REFERENCES sports (sport_id)         ON DELETE RESTRICT,
    skill_level            SMALLINT     NOT NULL,                                           -- FR-08, FR-15, Q-03, Q-10
    preferred_position_id  INTEGER,                                                         -- FR-15, Q-04, Q-10
    looking_for_team       BOOLEAN      NOT NULL DEFAULT FALSE,                             -- FR-08, FR-22
    created_at             TIMESTAMPTZ  NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, sport_id),                                                     -- BR-06
    CONSTRAINT ps_skill_chk CHECK (skill_level BETWEEN 1 AND 5),                         -- BR-06
    -- BR-06: the preferred position belongs to the same sport; deleting the
    -- position clears only the preference (column-list SET NULL, PG 15+)
    CONSTRAINT ps_position_fk FOREIGN KEY (sport_id, preferred_position_id)                 -- BR-06, FR-07
        REFERENCES positions (sport_id, position_id)
        ON DELETE SET NULL (preferred_position_id)
);
CREATE INDEX ps_search_idx ON player_sports (sport_id, skill_level);                        -- FR-08, FR-09, Q-03, Q-04

-- ---------------------------------------------------------------------
-- 12. teams  (Regaip Cuma Erdihan) - captain FK added after team_members
-- ---------------------------------------------------------------------
CREATE TABLE teams (
    team_id        BIGINT        GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name           VARCHAR(60)   NOT NULL,                                                  -- FR-20
    sport_id       SMALLINT      NOT NULL REFERENCES sports (sport_id) ON DELETE RESTRICT,
    captain_id     BIGINT        NOT NULL,                                                  -- FR-20, FR-21
    city           VARCHAR(50)   NOT NULL,
    district       VARCHAR(50),
    description    VARCHAR(500),
    is_recruiting  BOOLEAN       NOT NULL DEFAULT FALSE,                                    -- FR-22, Q-10
    max_members    SMALLINT      NOT NULL DEFAULT 15,                                       -- FR-23
    created_at     TIMESTAMPTZ   NOT NULL DEFAULT now(),
    CONSTRAINT teams_max_members_chk CHECK (max_members BETWEEN 2 AND 40)                -- BR-14
);
CREATE UNIQUE INDEX teams_name_uq     ON teams (sport_id, name_key(name));               -- BR-14, FR-20
CREATE INDEX        teams_search_idx  ON teams (sport_id, city) WHERE is_recruiting;        -- FR-22, Q-10
CREATE INDEX        teams_captain_idx ON teams (captain_id);                                -- FR-21

-- ---------------------------------------------------------------------
-- 13. team_members  (Regaip Cuma Erdihan) - M:N users <-> teams:
--     requests, memberships and their history (BR-23)
-- ---------------------------------------------------------------------
CREATE TABLE team_members (
    team_id       BIGINT       NOT NULL REFERENCES teams (team_id) ON DELETE CASCADE,       -- FR-21
    user_id       BIGINT       NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    status        VARCHAR(10)  NOT NULL DEFAULT 'pending',                                  -- FR-22, FR-23, FR-30
    requested_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),                                      -- FR-30
    joined_at     TIMESTAMPTZ,                                                              -- FR-23
    ended_at      TIMESTAMPTZ,                                                              -- FR-23, FR-30
    PRIMARY KEY (team_id, user_id),
    CONSTRAINT tm_status_chk CHECK (status IN ('pending', 'active', 'rejected', 'left', 'removed', 'expired')), -- FR-22, FR-23, BR-23
    -- which dates must exist in each status
    CONSTRAINT tm_dates_chk CHECK (                                                         -- BR-23
           (status = 'pending'                AND joined_at IS NULL     AND ended_at IS NULL)
        OR (status = 'active'                 AND joined_at IS NOT NULL AND ended_at IS NULL)
        OR (status IN ('rejected', 'expired') AND joined_at IS NULL     AND ended_at IS NOT NULL)
        OR (status IN ('left', 'removed')     AND joined_at IS NOT NULL AND ended_at IS NOT NULL)),
    CONSTRAINT tm_order_chk CHECK (joined_at >= requested_at
                                   AND ended_at >= COALESCE(joined_at, requested_at))
);
CREATE INDEX tm_user_idx ON team_members (user_id, status);                                 -- FR-24, Q-11

-- BR-13: the captain is one of the team's own membership rows (deferred, see matches)
ALTER TABLE teams ADD CONSTRAINT teams_captain_fk                                           -- BR-13, FR-20, FR-21, NFR-07
    FOREIGN KEY (team_id, captain_id) REFERENCES team_members (team_id, user_id)
    DEFERRABLE INITIALLY DEFERRED;

-- ---------------------------------------------------------------------
-- 6. messages  (Eren Yahya Yondes) - match/team rooms, private inquiries,
--    system messages (FR-26, FR-27, BR-24)
-- ---------------------------------------------------------------------
CREATE TABLE messages (
    message_id    BIGINT         GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    match_id      BIGINT         REFERENCES matches (match_id) ON DELETE CASCADE,           -- FR-26
    team_id       BIGINT         REFERENCES teams (team_id)    ON DELETE CASCADE,           -- FR-26
    sender_id     BIGINT         REFERENCES users (user_id)    ON DELETE RESTRICT,          -- FR-26, FR-27
    recipient_id  BIGINT         REFERENCES users (user_id)    ON DELETE RESTRICT,          -- FR-27
    kind          VARCHAR(10)    NOT NULL DEFAULT 'user',                                   -- FR-26
    body          VARCHAR(1000)  NOT NULL,                                                  -- NFR-01
    created_at    TIMESTAMPTZ    NOT NULL DEFAULT now(),
    deleted_at    TIMESTAMPTZ,                                                              -- FR-27
    is_hidden     BOOLEAN        NOT NULL DEFAULT FALSE,                                    -- FR-27
    CONSTRAINT msg_room_chk        CHECK (num_nonnulls(match_id, team_id) = 1),         -- BR-24
    CONSTRAINT msg_kind_chk        CHECK (kind IN ('user', 'system')),
    CONSTRAINT msg_system_chk      CHECK ((kind = 'system') = (sender_id IS NULL)),     -- BR-24, FR-26
    CONSTRAINT msg_system_room_chk CHECK (kind = 'user' OR recipient_id IS NULL),
    CONSTRAINT msg_self_chk        CHECK (recipient_id <> sender_id),                       -- FR-27
    CONSTRAINT msg_body_chk        CHECK (char_length(body) BETWEEN 1 AND 1000),        -- BR-24
    CONSTRAINT msg_deleted_chk     CHECK (deleted_at >= created_at)
);
CREATE INDEX msg_match_room_idx ON messages (match_id, created_at)     WHERE match_id IS NOT NULL; -- FR-26
CREATE INDEX msg_team_room_idx  ON messages (team_id, created_at)      WHERE team_id IS NOT NULL; -- FR-26
CREATE INDEX msg_recipient_idx  ON messages (recipient_id, created_at) WHERE recipient_id IS NOT NULL; -- FR-27
CREATE INDEX msg_sender_idx     ON messages (sender_id, created_at)    WHERE sender_id IS NOT NULL; -- FR-27, Q-02

-- =====================================================================
-- Triggers
-- =====================================================================

-- BR-10: matches.confirmed_count = sum of (1 + guest_count) over the
-- confirmed participation rows, whatever statement changes them.
-- SECURITY DEFINER because the application role has no UPDATE privilege
-- on confirmed_count (NFR-03). The CHECK on matches rejects overflow; the
-- UPDATE row lock serializes concurrent joins for the same match.
CREATE FUNCTION mp_sync_confirmed_count() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    old_spots INTEGER := 0;
    new_spots INTEGER := 0;
    target    BIGINT;
BEGIN
    IF TG_OP = 'INSERT' THEN
        target := NEW.match_id;
        IF NEW.status = 'confirmed' THEN new_spots := 1 + NEW.guest_count; END IF;
    ELSIF TG_OP = 'DELETE' THEN
        target := OLD.match_id;
        IF OLD.status = 'confirmed' THEN old_spots := 1 + OLD.guest_count; END IF;
    ELSE
        IF NEW.match_id <> OLD.match_id THEN
            RAISE EXCEPTION 'match_id of a participation cannot change';
        END IF;
        target := NEW.match_id;
        IF OLD.status = 'confirmed' THEN old_spots := 1 + OLD.guest_count; END IF;
        IF NEW.status = 'confirmed' THEN new_spots := 1 + NEW.guest_count; END IF;
    END IF;

    IF new_spots <> old_spots THEN
        UPDATE matches
           SET confirmed_count = confirmed_count + (new_spots - old_spots)
         WHERE match_id = target;
    END IF;
    RETURN NULL;
END;
$$;

CREATE TRIGGER mp_confirmed_count                                                           -- BR-10, FR-16, FR-17, FR-28, NFR-06
AFTER INSERT OR DELETE OR UPDATE OF status, guest_count, match_id ON match_participants
FOR EACH ROW EXECUTE FUNCTION mp_sync_confirmed_count();

-- BR-13: the captain's membership row cannot leave the 'active' status;
-- captaincy must be transferred first (manually or by FR-30, BR-22).
CREATE FUNCTION tm_protect_captain() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status = 'active' AND NEW.status <> 'active'
       AND EXISTS (SELECT 1 FROM teams t
                    WHERE t.team_id = OLD.team_id AND t.captain_id = OLD.user_id) THEN
        RAISE EXCEPTION 'the captain''s membership must stay active; transfer captaincy first'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER tm_protect_captain                                                           -- BR-13, FR-21, FR-30
BEFORE UPDATE OF status ON team_members
FOR EACH ROW EXECUTE FUNCTION tm_protect_captain();

-- keeps updated_at honest without relying on every UPDATE statement
CREATE FUNCTION touch_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END;
$$;

CREATE TRIGGER profiles_touch BEFORE UPDATE ON player_profiles                              -- FR-03
FOR EACH ROW EXECUTE FUNCTION touch_updated_at();
CREATE TRIGGER mp_touch BEFORE UPDATE ON match_participants                                 -- FR-16
FOR EACH ROW EXECUTE FUNCTION touch_updated_at();

-- BR-19 / NFR-12: court reference price = median hourly cost of the court's
-- non-cancelled matches in the last 180 days. Run by the maintenance job.
CREATE FUNCTION refresh_reference_prices() RETURNS integer                                  -- BR-19, FR-10, NFR-12, Q-07
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
    WITH med AS (
        SELECT c.court_id,
               (SELECT percentile_cont(0.5) WITHIN GROUP (
                        ORDER BY m.court_cost / (EXTRACT(EPOCH FROM (m.ends_at - m.starts_at)) / 3600))
                  FROM matches m
                 WHERE m.court_id = c.court_id
                   AND m.status <> 'cancelled'
                   AND m.starts_at >= now() - INTERVAL '180 days'
                   AND m.starts_at <  now()) AS median_price
          FROM courts c
    ), upd AS (
        UPDATE courts c
           SET reference_price_per_hour = round(med.median_price::numeric, 2)
          FROM med
         WHERE c.court_id = med.court_id
           AND c.reference_price_per_hour IS DISTINCT FROM round(med.median_price::numeric, 2)
        RETURNING 1
    )
    SELECT count(*)::integer FROM upd;
$$;

-- =====================================================================
-- Views (proposal 6.1)
-- =====================================================================

-- upcoming matches with free spots and display names (FR-12)
CREATE VIEW v_open_matches AS                                                               -- FR-12, Q-05
SELECT m.match_id, m.title,
       c.sport_id, s.name AS sport_name,
       v.venue_id, v.name AS venue_name, v.city, v.district,
       c.court_id, c.name AS court_name, c.is_indoor,
       m.starts_at, m.ends_at, m.capacity, m.confirmed_count,
       m.capacity - m.confirmed_count AS free_spots,
       m.min_skill, m.max_skill, m.court_cost, m.fee_per_player, m.organizer_id
FROM matches m
JOIN courts  c ON c.court_id = m.court_id
JOIN venues  v ON v.venue_id = c.venue_id
JOIN sports  s ON s.sport_id = c.sport_id
WHERE m.status = 'scheduled'
  AND m.starts_at > now();

-- per-player, per-sport statistics exactly as defined in FR-19.
-- A scheduled match whose 72-hour window has passed is treated as
-- unreported even if the maintenance job has not run yet (NFR-12).
CREATE VIEW v_player_stats AS                                                               -- FR-19, Q-08, NFR-12
WITH played AS (
    SELECT mp.user_id, c.sport_id,
           COUNT(*) FILTER (WHERE m.status = 'completed') AS matches_played,
           COUNT(*) FILTER (WHERE m.status = 'completed' AND m.score_a IS NOT NULL
                              AND ((mp.team_side = 'A' AND m.score_a > m.score_b)
                                OR (mp.team_side = 'B' AND m.score_b > m.score_a))) AS wins,
           COUNT(*) FILTER (WHERE m.status = 'completed' AND m.score_a IS NOT NULL
                              AND mp.team_side IS NOT NULL AND m.score_a = m.score_b) AS draws,
           COUNT(*) FILTER (WHERE m.status = 'completed' AND m.score_a IS NOT NULL
                              AND ((mp.team_side = 'A' AND m.score_a < m.score_b)
                                OR (mp.team_side = 'B' AND m.score_b < m.score_a))) AS losses,
           COUNT(*) FILTER (WHERE m.status = 'completed' AND mp.attended IS NOT NULL) AS attendance_recorded,
           COUNT(*) FILTER (WHERE m.status = 'completed' AND mp.attended)            AS attended,
           MAX(m.starts_at) FILTER (WHERE m.status = 'completed')                    AS last_played_at
    FROM match_participants mp
    JOIN matches m ON m.match_id = mp.match_id
    JOIN courts  c ON c.court_id = m.court_id
    WHERE mp.status = 'confirmed'
    GROUP BY mp.user_id, c.sport_id
),
organized AS (
    SELECT m.organizer_id AS user_id, c.sport_id,
           COUNT(*) FILTER (WHERE m.status <> 'cancelled') AS matches_organized,
           COUNT(*) FILTER (WHERE m.status IN ('completed', 'unreported')
                              OR (m.status = 'scheduled'
                                  AND m.ends_at < now() - INTERVAL '72 hours')) AS finished,
           COUNT(*) FILTER (WHERE m.status = 'completed') AS reported
    FROM matches m
    JOIN courts c ON c.court_id = m.court_id
    GROUP BY m.organizer_id, c.sport_id
)
SELECT COALESCE(p.user_id,  o.user_id)  AS user_id,
       COALESCE(p.sport_id, o.sport_id) AS sport_id,
       COALESCE(p.matches_played, 0)    AS matches_played,
       COALESCE(p.wins, 0)              AS wins,
       COALESCE(p.draws, 0)             AS draws,
       COALESCE(p.losses, 0)            AS losses,
       round(100.0 * p.wins / NULLIF(p.wins + p.draws + p.losses, 0), 1) AS win_rate_pct,
       round(100.0 * p.attended / NULLIF(p.attendance_recorded, 0), 1)   AS attendance_rate_pct,
       COALESCE(o.matches_organized, 0) AS matches_organized,
       round(100.0 * o.reported / NULLIF(o.finished, 0), 1)              AS reporting_rate_pct,
       p.last_played_at
FROM played p
FULL OUTER JOIN organized o ON o.user_id = p.user_id AND o.sport_id = p.sport_id;

COMMIT;
