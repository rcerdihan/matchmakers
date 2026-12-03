# MatchMakers – Amateur Sports Matchmaking Platform

BBF 302E Database Systems · Term Project · Istanbul Technical University · Fall 2026

MatchMakers is a database-backed web application that helps amateur players find each other and play together. Players create matches on real courts, others join them (optionally bringing guests), teams recruit members, and everyone can talk in match and team rooms. The platform supports **football (incl. small-sided), futsal, basketball, volleyball and tennis**.

---

## Features

| Area | What users can do |
|---|---|
| **Accounts & profiles** | Register and log in, account lock after 5 failed logins (15 min), edit profile, change password, reset a forgotten password, delete the account (data is anonymized so match history stays consistent). Admins manage users. |
| **Sports catalog & discovery** | Admins manage sports (default team size) and their positions. Players search other players by sport, skill level, position, district and availability at a given time. Admin dashboard with position supply vs. demand. |
| **Venues, courts & matches** | Venues imported from OpenStreetMap; players can add missing venues (admins verify / merge). Players create matches on a court: time slot, capacity, skill range and total court cost – the **fee per player is computed by the database**. Search, edit, cancel, record results, transfer the organizer role. |
| **Participation** | Players list their sports and skill levels, join and leave matches, bring up to 2 guests, choose a position. Organizers remove players and get balanced side suggestions. Match history and per-sport statistics (W/D/L, attendance, reliability). |
| **Teams** | Create a team, request to join, approve / reject / remove members, transfer captaincy, team page with recent activity. |
| **Messaging** | A message room for every match and team, private inquiries to organizers or captains, system messages, moderation by admins. |

**Roles:** Guest, Player (as organizer of a match or captain of a team where applicable), Admin.

---

## Technology

| Layer | Choice |
|---|---|
| Database | PostgreSQL 16 (15+ required) |
| Back end | Python, Flask (application factory + blueprints) |
| Database access | psycopg 3 with **raw, parameterized SQL** and `psycopg_pool` – no ORM |
| Front end | Server-rendered Jinja templates |
| Passwords | Salted scrypt hashes (Werkzeug) |
| Environment | Docker Compose |
| Testing | pytest against a disposable PostgreSQL database, GitHub Actions |
| Data | OpenStreetMap (Overpass API) for İstanbul venues and courts; synthetic data (Faker, `tr_TR`) for users, matches, teams and messages |

---

## Database design

13 tables in PostgreSQL. The ER diagrams and the full schema are in [`docs/`](docs/) and [`db/schema_m2.sql`](db/schema_m2.sql).

| Area | Tables |
|---|---|
| Accounts | `users`, `player_profiles`, `password_reset_tokens` |
| Catalog & messaging | `sports`, `positions`, `messages` |
| Venues & matches | `venues`, `courts`, `matches` |
| Participation | `match_participants`, `player_sports` |
| Teams | `teams`, `team_members` |

Important rules are enforced by the database itself, not only by the application:

- A court cannot host two overlapping matches (exclusion constraint with `tstzrange`).
- Occupied spots, including guests, never exceed a match's capacity – even with concurrent joins (trigger + `CHECK`).
- The organizer of a match is always one of its participants, and a team's captain is always one of its members (deferrable composite foreign keys).
- The fee per player is a generated column; derived values cannot be written by the application role.

---


## Getting started

Requirements: Docker Desktop, Python 3.10+.

```bash
git clone https://github.com/rcerdihan/matchmakers.git
cd matchmakers

# 1. database
docker compose up -d                       # starts PostgreSQL 16
python db/seed/generate_seed.py            # writes db/seed/seed.sql (standard library only)
docker compose exec -T db psql -U mm_owner -d matchmakers -v ON_ERROR_STOP=1 -v with_seed=1 -f /db/rebuild.sql

# 2. web application
python -m venv .venv
.venv\Scripts\activate                     # macOS / Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                       # Windows: copy .env.example .env
flask --app app run --debug                # http://localhost:5000
```

`rebuild.sql` drops and recreates the schema; with `-v with_seed=1` it also loads the seed data (2,000 users, 10,000 matches, ≈107,000 participations, ≈30,000 messages). Demo logins: `admin@matchmakers.test` and `demo@matchmakers.test`, password `MatchMakers2026!`. Details: [`db/seed/README.md`](db/seed/README.md).

The web application connects as the least-privilege role `mm_app` (DML only, see [`db/roles_m2.sql`](db/roles_m2.sql)) through a `psycopg_pool` connection pool. Every query is raw SQL with bound parameters. Current pages:

| URL | What it shows | SQL |
|---|---|---|
| `/` | Database connection (user, version, server time in Europe/Istanbul) and row counts of all 13 tables | `UNION ALL` of `COUNT(*)` |
| `/matches` | Open match finder with sport and district filters | `v_open_matches` with optional parameters (FR-12) |

### Project structure

```
app/                Flask application (factory in __init__.py, pool in db.py, routes.py, templates/)
db/schema_m2.sql    13 tables, constraints, triggers, views
db/roles_m2.sql     application role mm_app (NFR-03)
db/rebuild.sql      one-command rebuild of the database (NFR-08)
db/complex_queries_m2.sql   planned complex queries Q-01 – Q-11
db/seed/            seed data generator and checks
docs/               ER diagrams
```

---

## Team

| Member | Area | Tables | Requirements |
|---|---|---|---|
| **Eren Yahya Yöndeş** (team leader) | Sports catalog, discovery & messaging | sports, positions, messages | FR-06–09, FR-26–27, NFR-05, NFR-10 |
| **Ferhat Altın** | Accounts & profiles | users, player_profiles, password_reset_tokens | FR-01–05, FR-25, NFR-01, NFR-02, NFR-11 |
| **Ramazan Keskin** | Venues, courts & matches | venues, courts, matches | FR-10–14, FR-29, FR-31, NFR-03, NFR-04, NFR-12 |
| **Yusuf Çavuş** | Participation & skills | match_participants, player_sports | FR-15–19, FR-28, NFR-06, NFR-07 |
| **Regaip Cuma Erdihan** | Teams | teams, team_members | FR-20–24, FR-30, NFR-08, NFR-09 |

Each member commits their own work from their own GitHub account.

## Milestones

| Milestone | Content | Due | Status |
|---|---|---|---|
| M1 | Project proposal and requirements | 16.10.2026 | Done |
| M2 | ER diagram and data model design | 22.11.2026 | Done |
| M3 | Database implementation, data population, Flask setup, routes | 11.12.2026 | In progress |
| M4 | CRUD UI, complex queries, normalization, demo & presentation | 22.12.2026 | Planned |

## Milestone 3 work plan

Status after the mandatory TA meeting week (30.11 – 04.12.2026).

### Done

| Item | Owner |
|---|---|
| Schema of all 13 tables with keys, constraints, triggers and views (`db/schema_m2.sql`), application role (`db/roles_m2.sql`) | Team (uploaded by Eren Yahya Yöndeş) |
| Complex queries Q-01 – Q-11 written against the schema (`db/complex_queries_m2.sql`) | Each member, two queries per area |
| Docker setup, one-command rebuild (`db/rebuild.sql`), ER diagrams in `docs/` | Regaip Cuma Erdihan |
| Seed data generator, OSM import script and seed checks (`db/seed/`) | Ramazan Keskin |
| Flask application skeleton with connection pool and first raw SQL pages | Regaip Cuma Erdihan |

### Remaining

| # | Task | Owner | Target date |
|---|---|---|---|
| 1 | Raw SQL CRUD for `users`, `player_profiles`, `password_reset_tokens` (`db/crud/`) | Ferhat Altın | 05.12 |
| 2 | Raw SQL CRUD for `sports`, `positions`, `messages` | Eren Yahya Yöndeş | 05.12 |
| 3 | Raw SQL CRUD for `venues`, `courts`, `matches` | Ramazan Keskin | 05.12 |
| 4 | Raw SQL CRUD for `match_participants`, `player_sports` | Yusuf Çavuş | 05.12 |
| 5 | Raw SQL CRUD for `teams`, `team_members` | Regaip Cuma Erdihan | 05.12 |
| 6 | Register, login / logout, session handling (FR-01, FR-02); needed by every other page | Ferhat Altın | 07.12 |
| 7 | Flask routes and templates for each member's area, using the CRUD statements above | Each member | 10.12 |
| 8 | Run the complex queries from Flask with bound parameters and real seed data | Each member, own queries | 10.12 |
| 9 | Real İstanbul venues from OpenStreetMap (`db/seed/fetch_osm.py`), commit the cleaned JSON | Ramazan Keskin | 08.12 |
| 10 | Maintenance job (unreported matches, expired requests and tokens, reference prices; NFR-12) | Ramazan Keskin, Regaip Cuma Erdihan | 10.12 |
| 11 | Final check: rebuild from scratch, all pages work, README up to date | Team | 11.12 |