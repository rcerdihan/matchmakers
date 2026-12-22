# MatchMakers – Amateur Sports Matchmaking Platform

BBF 302E Database Systems · Term Project · Istanbul Technical University · Fall 2026

MatchMakers is a database-backed web application that helps amateur players find each other and play together. Players create matches on real courts, others join them (optionally bringing guests), teams recruit members, and everyone can talk in match and team rooms. The platform supports **football (incl. small-sided), futsal, basketball, volleyball and tennis**.

---

## Features

| Area | What users can do |
|---|---|
| **Accounts & profiles** | Register and log in, account lock after 5 failed logins (15 min), edit profile, change password, reset a forgotten password, delete the account (data is anonymized so match history stays consistent). Admins manage users. |
| **Sports catalog & discovery** | Admins manage sports (default team size) and their positions. Players search other players by sport, skill level, position, district and availability at a given time. Admin dashboard with position supply vs. demand. |
| **Venues, courts & matches** | İstanbul venues and courts imported from OpenStreetMap (`fetch_osm.py`); players can add missing venues (admins verify / merge). Players create matches on a court: time slot, capacity, skill range and total court cost – the **fee per player is computed by the database**. Search, edit, cancel, record results, transfer the organizer role. |
| **Participation** | Players list their sports and skill levels, join and leave matches, bring up to 2 guests, choose a position. Organizers remove players and get balanced side suggestions. Match history and per-sport statistics (W/D/L, attendance, reliability). |
| **Teams** | Create a team, request to join, approve / reject / remove members, transfer captaincy, team page with recent activity. |
| **Messaging** | A message room for every match and team, private inquiries to organizers or captains, system messages, moderation by admins. |

**Roles:** Guest (browses sports, venues and upcoming matches; player names are hidden), Player (as organizer of a match or captain of a team where applicable), Admin.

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
| Testing | pytest suite against a disposable PostgreSQL database, run by GitHub Actions on every push (NFR-10); runnable SQL walkthroughs and constraint tests in `db/crud/` |
| Data | Synthetic data from `db/seed/generate_seed.py` (standard library only, curated Turkish name lists and text templates) for all 13 tables; OpenStreetMap (Overpass API) import of İstanbul venues prepared in `fetch_osm.py` |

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
docker compose up -d                       # starts PostgreSQL 16 and the maintenance scheduler
python db/seed/generate_seed.py            # writes db/seed/seed.sql (standard library only)
docker compose exec -T db psql -U mm_owner -d matchmakers -v ON_ERROR_STOP=1 -v with_seed=1 -f /db/rebuild.sql

# 2. web application
python -m venv .venv
.venv\Scripts\activate                     # macOS / Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                       # Windows: copy .env.example .env
flask --app app run --debug                # http://localhost:5000
flask --app app venues maintenance         # optional: run the NFR-12 maintenance job now (the scheduler container runs it every 10 minutes)
flask --app app teams expire-requests      # optional: expire join requests older than 14 days (FR-30, run daily)
```

`rebuild.sql` drops and recreates the schema; with `-v with_seed=1` it also loads the seed data (2,000 users, 10,000 matches, ≈103,000 participations, ≈31,000 messages). Demo logins: `admin@matchmakers.test` and `demo@matchmakers.test`, password `MatchMakers2026!`. Details: [`db/seed/README.md`](db/seed/README.md).

`--debug` is for development: it reloads the app after a change and shows the debugger. Start the app without it for a demo, so that an error shows the app's own error page.

### Password reset (FR-25)

The reset link is sent via SMTP; only its SHA-256 digest is stored in PostgreSQL. For a local demonstration, run a disposable SMTP inbox such as Mailpit on port 1025 (its web inbox is port 8025), and keep the default SMTP settings in `.env.example`. Do not use the development inbox for real accounts. For a real mail service, set `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, `SMTP_STARTTLS=1`, `SMTP_USERNAME`, `SMTP_PASSWORD` and the trusted HTTPS `RESET_BASE_URL` in `.env`. Never commit SMTP credentials.

The Flask-Limiter IP limits are 20 login POSTs and five combined forgot/reset POSTs per ten minutes. The default in-memory counter is for a single web process; configure a shared supported storage backend through `RATELIMIT_STORAGE_URI` (and install its required client) if deploying multiple workers.

### Tests

```bash
pip install -r requirements-dev.txt
python -m pytest                           # needs the running database container
```

The tests create a separate database `matchmakers_test`, load the schema and the `mm_app` role into it and drop it at the end; the development data is not touched. They cover guest / player / admin access, CSRF tokens and error pages (`test_access.py`), database constraints (`test_constraints.py`), create, read, update and delete through the pages of every area (`test_crud.py`), messaging, the admin dashboard and the maintenance job (`test_messaging.py`), and simultaneous requests, including 50 joins for one remaining spot (`test_concurrency.py`). GitHub Actions runs them on every push (`.github/workflows/tests.yml`, NFR-10).

Performance (NFR-04): every response carries a `Server-Timing: app;dur=…` header with the server time of the request, and requests slower than 300 ms are logged. With the app running, the load test sends 20 concurrent guests to the match search and match pages and checks that the 95th percentile stays within 300 ms (standard library only):

```bash
python tools/nfr04_load_test.py            # --users 20 --requests 25 --url http://127.0.0.1:5000
```

Maintenance (NFR-12): the `scheduler` service of `docker-compose.yml` runs the maintenance statement J-M-1 every 10 minutes as `mm_app` (`docker compose logs scheduler` shows each run): overdue matches become unreported, team requests older than 14 days expire, expired reset tokens are deleted and court reference prices are refreshed.

### How it works

The web application connects as the least-privilege role `mm_app` (DML only, see [`db/roles_m2.sql`](db/roles_m2.sql)) through a `psycopg_pool` connection pool. Every query is raw SQL with bound parameters. The CRUD statements are not copied into Python: `app/sql.py` loads them from `db/crud/*.sql` by their `-- @TAG`, so the routes run exactly the documented SQL. Guests can open `/matches`, `/matches/find`, match pages, `/venues` and `/sports`; the registration, login and password-reset forms are also public; other pages need a login: register a new player or sign in with a seeded account. The login form, logout action and editable profile use the tagged statements in `db/crud/accounts.sql`. Shared rules of all pages:

- Every `POST` form carries a CSRF token. The `CsrfForms` extension in `app/helpers.py` adds it to each `<form method="post">` when a template is loaded, and the app refuses a `POST` without it (NFR-01).
- Errors open a custom page with a clear message, never a stack trace (NFR-07).
- `run_transaction` in `app/db.py` repeats a transaction after a deadlock or serialization failure, at most 3 times (NFR-07).

Current pages:

| URL | What it shows | SQL |
|---|---|---|
| `/` | Opens `/matches` | - |
| `/register`, `/login`, `/logout` | Register, authenticate and end the session | C1, R2, U2, U3 |
| `/me/profile`, `/players/<id>` | Edit own profile, view a player’s sports, statistics and frequent teammates | R1, U1, R4, Q-01, Q-08 (FR-03) |
| `/me/profile/password`, `/me/profile/delete` | Change password or delete account in a transaction | R5, U6, U8; U-M-5, U4, U9a–U9d, D1 (FR-03, FR-04) |
| `/admin/users` | Search and manage users; weekly activity report | R3, U5, Q-02 (FR-05) |
| `/forgot`, `/reset/<token>` | Request and consume a password-reset link | R6, C2, R7, R5, U7, U6, U8 (FR-25) |
| `/admin/database` | Admins: database connection (user, version, server time in Europe/Istanbul) and row counts of all 13 tables | `UNION ALL` of `COUNT(*)` |
| `/matches` | Open match finder with sport and district filters | `v_open_matches` with optional parameters (FR-12) |
| `/matches/<id>` | Match details, participants; join (with +1 guests), change guests, leave | `participation_crud.sql` R-MP-1, C-MP-1a/1b, U-MP-1, U-MP-2 (FR-16, FR-17, FR-28) |
| `/me/matches` | My upcoming and past matches | R-MP-2 (FR-19) |
| `/me/sports` | My sports: add, edit level / position / looking for a team, remove | C/R/U/D-PS-1 (FR-15) |
| `/me/stats` | My statistics per sport and the reliability leaderboard of a sport | `complex_queries_m2.sql` Q-08 (`v_player_stats`), Q-09 (FR-19) |
| `/matches/<id>/lineup` | Organizer only: balanced A/B sides (suggested by level, or set per player), remove a player before the start, record attendance | R-MP-3, U-MP-3 – U-MP-6 (FR-18) |
| `/teams` | Team search by sport, city, district, average member level and recruiting flag, 20 per page with keyset pagination; admins can expire old join requests | `teams.sql` R1, U8 (FR-22, FR-30) |
| `/teams/for-me` | Recruiting teams for me: closest average level first, marks teams that miss my position | complex query Q-10 (FR-22) |
| `/teams/new` | Create a team (creator becomes captain) | C1 (FR-20) |
| `/teams/<id>` | Team page: active and former members, recent matches together, join request / cancel / leave; for the captain: approve / reject requests, remove members, edit, transfer captaincy, delete; admins can delete any team | R2–R4, U1–U7, D1, D2, complex query Q-11 (FR-21 – FR-24) |
| `/me/teams` | My teams, requests and their history | R5 (FR-24, FR-30) |
| `/venues` | Browse venues by district, sport, indoor/outdoor, status and name | `venues_matches_crud.sql` R-V-1 (FR-10) |
| `/venues/popular` | Venue popularity ranking: completed matches and average fill rate in the last 90 days | complex query Q-06 of `complex_queries_m2.sql` (FR-10) |
| `/matches/find` | Open match finder with all FR-12 filters: sport, district, venue, date range, my level, max fee, free spots; 20 per page with keyset pagination | complex query Q-05 (FR-12, NFR-04) |
| `/venues/prices` | Court reference prices: median, min and max hourly price of each court in the last 180 days next to the stored price; admins can run the maintenance job (overdue matches become unreported, 14-day team requests expire, expired reset tokens are deleted, reference prices are refreshed) | complex query Q-07 (FR-10, BR-19); J-M-1 (NFR-12) |
| `/venues/<id>` | Venue page with its courts and reference prices; add a missing court | R-V-2, R-C-1, C-C-1 (FR-10, FR-31) |
| `/venues/new` | Add a missing venue with its first court; similar venues are shown first. A player's venue is unverified (5 per day); an admin's venue is verified at once | R-V-3, C-V-1 (FR-10, FR-31) |
| `/admin/venues` | Admin only: venue review list (unverified / inactive or merged / all) with possible duplicates; verify, deactivate or reactivate | R-V-4, U-V-1, U-V-3 (BR-27, FR-10) |
| `/admin/venues/<id>/edit` | Admin only: correct a venue, merge a duplicate into the kept venue (its courts move along), manage its courts | R-V-2, U-V-2, U-V-4, R-V-3 (BR-27) |
| `/admin/venues/<id>/delete` | Admin only: delete a venue where no match was ever played (its courts go with it); otherwise it is deactivated | D-V-1 (FR-10) |
| `/admin/courts/<id>/active`, `/admin/courts/<id>/delete` | Admin only: deactivate / reactivate a court, delete a court that never hosted a match | U-C-1, D-C-1 (FR-10) |
| `/admin/matches` | Admin only: upcoming, finished (30 days) and cancelled matches with search; cancel or delete any upcoming match, record or correct a result after the end (also after the 72-hour window; a system message records it) | R-M-3, U-M-2, D-M-1, U-M-3 (FR-13, FR-14) |
| `/matches/new?court_id=` | Create a match on a court; the organizer joins in the same statement, the DB computes the fee | C-M-1 (FR-11) |
| `/me/organized` | Matches I organize: edit, cancel, delete, record the result | R-M-1, U-M-2, D-M-1, U-M-3 (FR-13, FR-14) |
| `/matches/<id>/edit` | Edit a match under the BR-17 rules; hand over the organizer role | R-M-2, U-M-1, U-M-4 (FR-13, FR-29) |
| `/sports` | Sports with players per side, number of positions and players; admins also see inactive sports and add a sport | `catalog_messaging.sql` R-SP-1, C-SP-1 (FR-06) |
| `/sports/<id>` | Positions of a sport and how many players prefer each; for admins: add, rename, delete positions, edit, deactivate or delete the sport | R-PO-1, C/U/D-PO-1, U-SP-1, D-SP-1 (FR-06, FR-07) |
| `/sports/demand` | Admin dashboard: upcoming matches, average fill rate and unreported matches per sport, players per sport and level, position supply vs. demand | R-DB-1, R-DB-2, complex query Q-04 of `complex_queries_m2.sql` (FR-09) |
| `/players` | Player search by sport, level range, position, district, "looking for a team", optionally only players free in a time slot | complex query Q-03 (FR-08) |
| `/matches/<id>/room`, `/teams/<id>/room` | Message room of a match / team: read the latest 50 messages and post (members only); outsiders send a private message to the organizer / captain | R-MS-1, C-MS-1, C-MS-2 (FR-26, FR-27) |
| `/me/messages` | My private messages with reply; delete own messages; admins hide a room message and show it again | R-MS-2, C-MS-2, D-MS-1, U-MS-1 (FR-27) |

### Project structure

```
app/                Flask application: factory (__init__.py), pool and transactions (db.py),
                    SQL loader (sql.py), routes.py, teams.py, participation.py, venues.py,
                    catalog.py, messages.py, templates/ (menu in _menu.html, match tickets in
                    _ticket.html), static/style.css (the design of all pages)
db/crud/            raw SQL CRUD per area, loaded by the routes, with runnable demos
db/schema_m2.sql    13 tables, constraints, triggers, views
db/roles_m2.sql     application role mm_app (NFR-03)
db/rebuild.sql      one-command rebuild of the database (NFR-08)
db/complex_queries_m2.sql   complex queries Q-01 – Q-11
db/seed/            seed data generator and checks
docs/               ER diagrams
tests/              pytest suite (NFR-10), run by .github/workflows/tests.yml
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
| M3 | Database queries and web app development: implemented database, data, Flask connectivity and main routes, documented in a progress report | 11.12.2026 | Done |
| M4 | CRUD UI, complex queries, normalization, demo & presentation | 22.12.2026 | In progress |

## Milestone 3 plan (due 11.12.2026)

Milestone 3 is a **progress report** on the actual implementation, written in the course template and uploaded to Ninova by the team leader. Each report section needs real SQL, code and screenshots from our repository. The table follows the report sections; the dates are a proposal for the team to agree on.

| Report section (points) | What we still need | Owner | Target |
|---|---|---|---|
| 2. Schema implementation (20) | Implementation status of each table, `CREATE TABLE` excerpts, DBeaver / `psql` screenshots of the tables, changes from M2 | Each member for their own tables; assembled by Eren Yahya Yöndeş | 08.12 |
| 3. Keys, relationships, constraints (15) | Key and constraint tables; **verification tests** for the important constraints (rejected `INSERT`s with the error output, rolled back afterwards) | Each member for their own tables | 08.12 |
| 4. Data population (10) | Source and row count per table, generator excerpts, sample records and related-record queries; optionally real OSM venues (`fetch_osm.py`) | Ramazan Keskin | 08.12 |
| 5. Flask structure and configuration (10) | Technology stack, directory structure, configuration and start-up code | Regaip Cuma Erdihan | 07.12 |
| 6. Connectivity and raw SQL (15) | Connection code, parameterized queries executed through Flask, screenshots of Flask output (DBMS screenshots alone are not accepted) | Each member for their own routes | 10.12 |
| 7. Routes and endpoints (20) | Main routes of each area working end to end (request → route → SQL → response), route table, code snippets and screenshots | Each member for their own area; login / register by Ferhat Altın first | 10.12 |
| 9. Individual contributions (5) | Completed and remaining work per member, GitHub usernames; every member commits from their own account | Each member; assembled by Eren Yahya Yöndeş | 11.12 |
| Final check | Rebuild from scratch, all pages work, report complete, checklist ticked, guidance text removed | Team | 11.12 |

Main routes per area (Section 7):

| Member | Area | Routes to implement in M3 |
|---|---|---|
| Ferhat Altın | Accounts & profiles | register, login / logout, view and edit profile (FR-01 – FR-03) |
| Eren Yahya Yöndeş | Sports, discovery & messaging | sports and positions list, player search (FR-06 – FR-08), match / team room messages (FR-26) |
| Ramazan Keskin | Venues, courts & matches | venue and court list, create match, open match finder (FR-10 – FR-12) |
| Yusuf Çavuş | Participation & skills | my sports, join / leave a match, match history and statistics (FR-15 – FR-17, FR-19) |
| Regaip Cuma Erdihan | Teams | create team, team list and page, join request, approve / reject (FR-20 – FR-23) |

The complete, fully integrated application (all FRs, CRUD UI, complex queries in the UI) is Milestone 4.
