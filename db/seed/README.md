# Seed data (data population)

Realistic sample data for all 13 tables, as planned in Milestone 2, Section 7.

| File | What it does |
|---|---|
| `generate_seed.py` | Generates `seed.sql` (one transaction, `COPY` blocks in foreign-key order). Python standard library only, Python 3.9+, deterministic (`--seed 302`). |
| `seed_text.py` | Name lists, İstanbul districts, sports and positions, and the Turkish text templates (titles, bios, messages). |
| `fetch_osm.py` | Downloads İstanbul pitches and sports centres from OpenStreetMap (Overpass API), cleans them and writes `data/istanbul_venues.json`. |
| `data/istanbul_venues.json` | **Committed** cleaned OpenStreetMap venue list (downloaded 22.12.2026): 271 venues, 697 courts. The generator loads it automatically. |
| `check_seed.sql` | Checks the rules the schema cannot declare (overlapping matches, skill ranges, team limits, room membership …). Every row must say `ok`. |
| `seed.sql` | Generated output, **not committed** (≈14 MB). Regenerate it with one command. |

## Build the database with seed data

```bash
docker compose up -d
python db/seed/generate_seed.py
docker compose exec -T db psql -U mm_owner -d matchmakers -v ON_ERROR_STOP=1 -v with_seed=1 -f /db/rebuild.sql
docker compose exec -T db psql -U mm_owner -d matchmakers -f /db/seed/check_seed.sql
```

On Windows use `py` instead of `python` if `python` is not on the PATH. Loading takes about 10 seconds.

Past and upcoming matches are placed relative to the time the generator runs, so generate right before loading (it takes 2–3 seconds). For an exactly reproducible file, pass a fixed time: `--now 2026-12-03T08:00:00+00:00`.

**Demo accounts** (all generated accounts share the same password, `MatchMakers2026!`):

| E-mail | Role |
|---|---|
| `admin@matchmakers.test` (also `admin2@`, `admin3@`) | Admin, no player profile |
| `demo@matchmakers.test` | Player in Kadıköy (football level 4, basketball), captain of a team, long match history |

The password hash has the format of Werkzeug's `generate_password_hash` (scrypt), so `check_password_hash` accepts it.

## Real venue data from OpenStreetMap

Venues and courts come from OpenStreetMap (© OpenStreetMap contributors, ODbL 1.0,
https://www.openstreetmap.org/copyright). The cleaned list is committed, so everybody builds the
same database without the network. To refresh it:

```bash
python db/seed/fetch_osm.py                      # needs internet, 1–3 minutes; keeps the raw download in data/osm_raw.json (not committed)
python db/seed/fetch_osm.py --raw db/seed/data/osm_raw.json   # re-clean the saved download offline
git add db/seed/data/istanbul_venues.json
```

Download of 22.12.2026: 210 named sports centres and 4,008 pitches. Cleaning (rules at the top of
`fetch_osm.py`) drops 44 centres that are not ball-sport facilities (swimming pools, gyms, pilates,
go-kart …), attaches pitches within 250 m to a centre, merges nearby pitches of one facility
("Şampiyon Halısaha", "(2)", "(3)"), skips unnamed school and park pitches and gives indoor halls
basketball, volleyball and futsal courts: **271 venues, 697 courts** (football 320, tennis 170,
basketball 146, volleyball 40, futsal 21). Without the file the generator falls back to a generated
list of about 430 İstanbul venues.

## What is generated (defaults)

| Table | Rows | Notes |
|---|---|---|
| users | 2,000 | 3 admins; about 2 % suspended and 2 % deleted (anonymized: `deleted-<id>@deleted.invalid`, no profile, no activity after deletion) |
| player_profiles | ≈1,960 | names from Turkish name lists, 95 % İstanbul (districts weighted by population), 5 % Ankara / İzmir / Bursa / Kocaeli; all 18+ at registration |
| password_reset_tokens | 200 | used, expired and a few still valid; SHA-256 hashes of random tokens |
| sports / positions | 5 / 18 | Football (7 per side), Futsal (5), Basketball (5), Volleyball (6), Tennis (1, no positions) |
| player_sports | ≈3,200 | 1–3 sports per player, levels around 3, preferred position of the same sport |
| venues / courts | 304 / 727 | 271 OpenStreetMap venues (verified) + 30 player-added (FR-31, some unverified, some outside İstanbul) + 3 duplicates merged by an admin |
| matches | 10,000 | last 12 months + already created matches of the next 4 weeks; evening and weekend peaks; ≈8 % cancelled, ≈5 % unreported; court cost from sport, indoor/outdoor, district and a yearly price increase |
| match_participants | ≈105,000 | organizer row first; players fit the skill range and are never in two overlapping matches; ≈5 % bring +1 guests; left / removed rows; sides and attendance for completed matches |
| teams / team_members | 300 / ≈3,500 | members play the team's sport; active ≤ max_members; pending, rejected, left, removed and expired rows with consistent dates; some captaincy transfers |
| messages | ≈30,000 | match and team rooms (only members post), private inquiries and replies, system messages for cancellations and organizer / captain changes; a few deleted or hidden |

Teammates often play together, so "frequent teammates" (Q-01) and "team activity" (Q-11) return meaningful results; each player has their own attendance reliability for the leaderboard (Q-09).

Use `--scale 0.1` for a small dataset (tests), or the per-table options (`--matches`, `--users`, …); see `python db/seed/generate_seed.py --help`.
