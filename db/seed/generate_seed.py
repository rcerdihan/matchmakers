#!/usr/bin/env python3
"""
MatchMakers seed data generator (Milestone 3, data population).

Writes one SQL file that fills all 13 tables of db/schema_m2.sql with
realistic synthetic data, in foreign-key order and inside one transaction.

    python db/seed/generate_seed.py                  # -> db/seed/seed.sql
    python db/seed/generate_seed.py --scale 0.1      # small dataset for quick tests

Only the Python standard library is used (Python 3.9+), so nothing has to
be installed. The output is deterministic for a given --seed and --now.

Venues and courts come from db/seed/data/istanbul_venues.json, which
fetch_osm.py builds from OpenStreetMap (© OpenStreetMap contributors, ODbL).
If that file is missing, a generated fallback list of İstanbul venues is used.

Every row is generated so that it satisfies both the constraints declared in
the schema (they stay enabled while loading, so PostgreSQL rejects any bad
row) and the rules that the application checks in its transactions:
  BR-03/BR-11  players only join or organize matches of a sport in their profile
               whose skill range includes their level
  BR-11        no player is confirmed in two overlapping matches
  BR-18        no court hosts two overlapping matches (also the EXCLUDE constraint)
  BR-10/BR-25  players + guests never exceed capacity (also trigger + CHECK)
  BR-14        team members play the team's sport; active members <= max_members
  BR-20        results are recorded inside the 72-hour window
  BR-24        only room members post; outsiders write only to the organizer/captain
  FR-04        deleted accounts are anonymized, have no profile and no later activity
"""

import argparse
import bisect
import datetime as dt
import hashlib
import json
import math
import os
import random
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import seed_text as T  # noqa: E402

UTC = dt.timezone.utc
LOCAL_OFFSET = dt.timedelta(hours=3)          # Europe/Istanbul, no DST since 2016
FAR_FUTURE = dt.datetime(9999, 1, 1, tzinfo=UTC)
MIN = dt.timedelta(minutes=1)
HOUR = dt.timedelta(hours=1)
DAY = dt.timedelta(days=1)

DEMO_PASSWORD = "MatchMakers2026!"

TR_ASCII = str.maketrans("çğıöşüâîûÇĞİÖŞÜÂÎÛ", "cgiosuaiuCGIOSUAIU")


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def wchoice(rng, pairs):
    """Pick a value from [(value, weight), ...]."""
    total = sum(w for _, w in pairs)
    r = rng.random() * total
    for value, w in pairs:
        r -= w
        if r < 0:
            return value
    return pairs[-1][0]


def between(rng, a, b):
    """Uniform datetime in [a, b]."""
    if b <= a:
        return a
    return a + dt.timedelta(seconds=rng.uniform(0, (b - a).total_seconds()))


def round_minute(t):
    return t.replace(second=0, microsecond=0)


def overlaps(intervals, start, end):
    """intervals: sorted list of (start, end). True if [start, end) overlaps one."""
    i = bisect.bisect_left(intervals, (start, start))
    if i > 0 and intervals[i - 1][1] > start:
        return True
    if i < len(intervals) and intervals[i][0] < end:
        return True
    return False


def werkzeug_scrypt(password, salt):
    """Same format as werkzeug.security.generate_password_hash (scrypt)."""
    n, r, p = 2 ** 15, 8, 1
    h = hashlib.scrypt(password.encode(), salt=salt.encode(), n=n, r=r, p=p, maxmem=132 * n * r * p)
    return f"scrypt:{n}:{r}:{p}${salt}${h.hex()}"


def copy_value(v):
    if v is None:
        return r"\N"
    if isinstance(v, bool):
        return "t" if v else "f"
    if isinstance(v, dt.datetime):
        return v.astimezone(UTC).isoformat(sep=" ", timespec="seconds")
    if isinstance(v, dt.date):
        return v.isoformat()
    s = str(v)
    return s.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")


# ---------------------------------------------------------------------------
# in-memory model
# ---------------------------------------------------------------------------
class User:
    __slots__ = ("id", "email", "role", "status", "created", "active_until", "first", "last",
                 "city", "district", "side", "birth", "bio", "activeness", "sports",
                 "intervals", "last_login", "session_version", "failed", "locked_until",
                 "profile_updated", "reliability")

    def __init__(self, uid):
        self.id = uid
        self.sports = {}        # sport_id -> [level, preferred_position_id, looking, created]
        self.intervals = []     # confirmed matches: sorted (start, end)
        self.session_version = 1
        self.failed = 0
        self.locked_until = None
        self.bio = None

    @property
    def name(self):
        return f"{self.first} {self.last}"

    def can_act(self, t_from, t_to):
        return self.created <= t_from and self.active_until > t_to


class Court:
    __slots__ = ("id", "venue", "sport", "name", "indoor", "created_by", "created", "active",
                 "hourly", "weight", "intervals")


class Venue:
    __slots__ = ("id", "name", "city", "district", "address", "lat", "lon", "osm_id", "status",
                 "created_by", "merged_into", "active", "created", "courts")


class Match:
    __slots__ = ("id", "organizer", "creator", "court", "title", "description", "start", "end",
                 "capacity", "min_skill", "max_skill", "cost", "status", "score_a", "score_b",
                 "recorded", "created", "cancelled_at", "rows", "spots")


class Part:
    __slots__ = ("user", "status", "guests", "note", "side", "position", "attended", "joined", "updated")


class Team:
    __slots__ = ("id", "name", "sport", "captain", "captain_history", "city", "district",
                 "description", "recruiting", "max_members", "created", "members")


class Member:
    __slots__ = ("user", "status", "requested", "joined", "ended")


# ---------------------------------------------------------------------------
# generator
# ---------------------------------------------------------------------------
class Generator:
    def __init__(self, args):
        self.args = args
        self.rng = random.Random(args.seed)
        self.now = args.now
        self.history_start = self.now - 365 * DAY       # first matches
        self.launch = self.history_start - 30 * DAY     # first registrations
        self.import_time = self.launch - 7 * DAY        # OSM import
        self.users, self.players = [], []
        self.sports, self.positions = [], []            # rows
        self.sport_by_name = {}
        self.pos_by_sport = defaultdict(list)            # sport_id -> [(position_id, weight)]
        self.venues, self.courts = [], []
        self.matches, self.teams = [], []
        self.tokens, self.messages = [], []
        self.pool_cache = {}
        self.memberships = defaultdict(list)            # (user_id, sport_id) -> [(team, Member)]
        self.stats = {}

    def n(self, base):
        return max(1, int(round(base * self.args.scale)))

    # -- sports & positions ------------------------------------------------
    def make_sports(self):
        pid = 0
        for sid, s in enumerate(T.SPORTS, start=1):
            self.sports.append({"id": sid, **s})
            self.sport_by_name[s["name"]] = sid
            for code, name, w in s["positions"]:
                pid += 1
                self.positions.append((pid, sid, code, name))
                self.pos_by_sport[sid].append((pid, w))

    def sport(self, sid):
        return self.sports[sid - 1]

    # -- users, profiles, player sports ------------------------------------
    def make_users(self):
        rng = self.rng
        n_users = self.n(self.args.users)
        emails = set()
        districts = [(d, v[2]) for d, v in T.ISTANBUL_DISTRICTS.items()]

        def new_email(first, last):
            base = f"{first}.{last}".translate(TR_ASCII).lower().replace(" ", "")   # ASCII first: "İ".lower() would add a combining dot
            domain = wchoice(rng, [("example.com", 5), ("example.org", 2), ("example.net", 2), ("mail.test", 1)])
            for k in range(100):
                suffix = "" if k == 0 and rng.random() < 0.4 else str(rng.randint(1, 999))
                e = f"{base}{suffix}@{domain}"
                if e not in emails:
                    emails.add(e)
                    return e
            raise RuntimeError("could not make a unique e-mail")

        # three admins (no player profile)
        for i, (first, last) in enumerate([("Admin", "One"), ("Admin", "Two"), ("Admin", "Three")], start=1):
            u = User(i)
            u.email = ["admin@matchmakers.test", "admin2@matchmakers.test", "admin3@matchmakers.test"][i - 1]
            emails.add(u.email)
            u.role, u.status = "admin", "active"
            u.created = self.launch - 10 * DAY + i * HOUR
            u.active_until = FAR_FUTURE
            u.first, u.last = first, last
            u.last_login = between(rng, self.now - 3 * DAY, self.now - HOUR)
            self.users.append(u)

        n_players = n_users - 3
        span = (self.now - DAY) - self.launch
        for k in range(n_players):
            u = User(len(self.users) + 1)
            u.role = "player"
            female = rng.random() < 0.22
            u.first = rng.choice(T.FIRST_NAMES_FEMALE if female else T.FIRST_NAMES_MALE)
            u.last = rng.choice(T.LAST_NAMES)
            if k == 0:   # demo account with a rich history
                u.first, u.last = "Deniz", "Yılmaz"
                u.email = "demo@matchmakers.test"
                emails.add(u.email)
                u.created = self.launch + 2 * HOUR
            else:
                u.email = new_email(u.first, u.last)
                if rng.random() < 0.22:          # early adopters in the launch month
                    u.created = between(rng, self.launch, self.launch + 30 * DAY)
                else:                            # growing platform: more sign-ups later
                    u.created = self.launch + span * (rng.random() ** 0.8)
            u.created = round_minute(u.created)
            # where the player lives
            if k == 0:
                u.city, u.district = "İstanbul", "Kadıköy"
            elif rng.random() < 0.05:
                u.city = rng.choice(list(T.OTHER_CITIES))
                u.district = rng.choice(list(T.OTHER_CITIES[u.city]))
            else:
                u.city, u.district = "İstanbul", wchoice(rng, districts)
            u.side = T.ISTANBUL_DISTRICTS[u.district][3] if u.city == "İstanbul" else u.city
            age = min(60, max(18, int(rng.gammavariate(4.0, 2.2) + 18)))
            u.birth = (u.created - dt.timedelta(days=int(age * 365.25 + rng.randint(30, 330)))).date()
            u.bio = rng.choice(T.BIOS) if rng.random() < 0.4 else None
            u.activeness = 2.5 if k == 0 else min(4.0, rng.lognormvariate(0, 0.7))
            u.reliability = 0.97 if k == 0 else min(0.985, 0.70 + 0.30 * rng.betavariate(4, 1.3))
            # status: a few suspended and deleted (anonymized) accounts
            r = rng.random()
            u.status, u.active_until = "active", FAR_FUTURE
            if k > 0 and r < 0.04 and (self.now - u.created) > 40 * DAY:
                u.status = "deleted" if r < 0.02 else "suspended"
                u.active_until = round_minute(between(rng, u.created + 30 * DAY, self.now - 2 * DAY))
            last_seen = min(self.now, u.active_until)
            u.last_login = round_minute(between(rng, max(u.created, last_seen - 30 * DAY), last_seen))
            u.profile_updated = round_minute(between(rng, u.created, min(last_seen, u.created + 120 * DAY)))
            if u.status == "active" and rng.random() < 0.01:
                u.failed = 5
                u.locked_until = self.now + rng.randint(2, 14) * MIN
            elif u.status == "active" and rng.random() < 0.05:
                u.failed = rng.randint(1, 3)
            self.users.append(u)
            self.players.append(u)
            self.make_player_sports(u, demo=(k == 0))

    def make_player_sports(self, u, demo=False):
        rng = self.rng
        if demo:
            chosen = ["Football", "Basketball"]
        else:
            chosen = [name for name, share in T.SPORT_PLAYER_SHARE.items() if rng.random() < share]
            if not chosen and rng.random() < 0.97:
                chosen = [wchoice(rng, list(T.SPORT_PLAYER_SHARE.items()))]
        for name in chosen:
            sid = self.sport_by_name[name]
            level = 4 if demo else min(5, max(1, int(round(rng.gauss(3.0, 1.0)))))
            pos = None
            if self.pos_by_sport[sid] and rng.random() < 0.8:
                pos = wchoice(rng, self.pos_by_sport[sid])
            if demo and name == "Football":
                pos = self.pos_by_sport[sid][2][0]   # Midfielder
            looking = rng.random() < 0.25
            created = u.created + dt.timedelta(minutes=rng.randint(1, 60 * 24 * 3))
            u.sports[sid] = [level, pos, looking, created]

    # -- password reset tokens ----------------------------------------------
    def make_tokens(self):
        rng = self.rng
        candidates = [u for u in self.users if u.status != "deleted"]
        for i in range(self.n(self.args.tokens)):
            u = rng.choice(candidates)
            token_hash = hashlib.sha256(rng.getrandbits(256).to_bytes(32, "big")).hexdigest()
            r = rng.random()
            if r < 0.05:     # still valid
                created = self.now - dt.timedelta(minutes=rng.randint(1, 20))
                used = None
            else:
                created = between(rng, u.created + HOUR, min(self.now, u.active_until) - HOUR)
                used = created + dt.timedelta(minutes=rng.randint(1, 25)) if r < 0.75 else None
                if used:
                    u.session_version += 1
            created = round_minute(created)
            self.tokens.append((i + 1, u.id, token_hash, created, created + 30 * MIN, used and round_minute(used)))

    # -- venues & courts ---------------------------------------------------
    def load_venues(self):
        path = self.args.venues
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            raw = data["venues"]
            self.stats["venue_source"] = f"OpenStreetMap ({os.path.basename(path)})"
        else:
            raw = self.fallback_venues()
            self.stats["venue_source"] = "generated fallback list (run fetch_osm.py for real OSM data)"
        seen = set()
        for rv in raw:
            key = (T.name_key(rv["name"]), "İstanbul", rv["district"])
            if key in seen or not rv["courts"]:
                continue
            seen.add(key)
            v = self.add_venue(rv["name"], "İstanbul", rv["district"], rv.get("address"),
                               rv.get("lat"), rv.get("lon"), rv.get("osm_id"), "verified", None, self.import_time)
            names = set()
            for rc in rv["courts"]:
                sid = self.sport_by_name.get(rc["sport"])
                if not sid or T.name_key(rc["name"]) in names:
                    continue
                names.add(T.name_key(rc["name"]))
                self.add_court(v, sid, rc["name"], bool(rc.get("is_indoor")), None, self.import_time)
        self.venues = [v for v in self.venues if v.courts]
        for i, v in enumerate(self.venues, start=1):
            v.id = i
        for i, c in enumerate(self.courts, start=1):
            c.id = i

    def fallback_venues(self):
        rng = self.rng
        out, used = [], set()
        districts = [(d, v[2]) for d, v in T.ISTANBUL_DISTRICTS.items()]
        kinds = [("Football", 52), ("Mixed", 16), ("Basketball", 8), ("Volleyball", 6), ("Tennis", 10), ("Futsal", 8)]
        for _ in range(self.n(self.args.fallback_venues)):
            district = wchoice(rng, districts)
            kind = wchoice(rng, kinds)
            for _ in range(20):
                name = f"{district} {rng.choice(T.VENUE_WORDS)} {rng.choice(T.VENUE_KINDS[kind])}"
                if (T.name_key(name), district) not in used:
                    break
            used.add((T.name_key(name), district))
            lat, lon, _, _ = T.ISTANBUL_DISTRICTS[district]
            courts = []
            if kind == "Football":
                for i in range(wchoice(rng, [(1, 35), (2, 40), (3, 20), (4, 5)])):
                    courts.append(("Football", rng.random() < 0.25))
                if rng.random() < 0.15:
                    courts.append(("Futsal", True))
            elif kind == "Mixed":
                for sp in ["Football", "Basketball", "Volleyball", "Tennis", "Futsal"]:
                    for i in range(rng.choice([0, 1, 1, 2])):
                        courts.append((sp, sp in ("Volleyball", "Futsal") or rng.random() < 0.4))
                if not courts:
                    courts.append(("Football", False))
            elif kind == "Tennis":
                courts = [("Tennis", rng.random() < 0.2) for _ in range(rng.randint(2, 6))]
            else:
                courts = [(kind, kind != "Basketball" or rng.random() < 0.5) for _ in range(rng.choice([1, 1, 2]))]
            counter = defaultdict(int)
            named = []
            for sp, indoor in courts:
                counter[sp] += 1
                word = T.SPORTS[self.sport_by_name[sp] - 1]["court_word"]
                named.append({"name": f"{word} {counter[sp]}", "sport": sp, "is_indoor": indoor})
            out.append({
                "osm_id": None, "name": name, "district": district,
                "address": f"{rng.choice(T.STREET_WORDS)} {rng.choice(T.STREET_KINDS)} No:{rng.randint(1, 180)}",
                "lat": round(lat + rng.uniform(-0.025, 0.025), 6), "lon": round(lon + rng.uniform(-0.03, 0.03), 6),
                "courts": named,
            })
        return out

    def add_venue(self, name, city, district, address, lat, lon, osm_id, status, created_by, created):
        v = Venue()
        v.id = len(self.venues) + 1
        v.name, v.city, v.district = name[:100], city, district
        v.address = address[:255] if address else None
        v.lat = round(lat, 6) if lat is not None and lon is not None else None
        v.lon = round(lon, 6) if lat is not None and lon is not None else None
        v.osm_id, v.status, v.created_by, v.created = osm_id, status, created_by, created
        v.merged_into, v.active, v.courts = None, True, []
        self.venues.append(v)
        return v

    def add_court(self, venue, sid, name, indoor, created_by, created):
        rng = self.rng
        c = Court()
        c.id = len(self.courts) + 1
        c.venue, c.sport, c.name, c.indoor = venue, sid, name[:60], indoor
        c.created_by, c.created, c.active = created_by, created, True
        lo, hi = self.sport(sid)["price"][indoor]
        factor = 1.0
        if venue.district in T.PREMIUM_DISTRICTS:
            factor = 1.2
        elif venue.district in T.OUTER_DISTRICTS or venue.city != "İstanbul":
            factor = 0.85
        c.hourly = rng.uniform(lo, hi) * factor
        c.weight = rng.lognormvariate(0, 0.8) * self.sport(sid)["popularity"]
        c.intervals = []
        venue.courts.append(c)
        self.courts.append(c)
        return c

    def make_player_venues(self):
        """FR-31: venues added by players (some verified, some not) and a few merged duplicates."""
        rng = self.rng
        n_added = self.n(self.args.player_venues)
        names = {(T.name_key(v.name), v.city, v.district) for v in self.venues}
        eligible = [u for u in self.players if u.sports and u.status == "active"]
        outside = [u for u in eligible if u.city != "İstanbul"]
        for i in range(n_added):
            u = rng.choice(outside) if (outside and i < max(2, n_added // 3)) else rng.choice(eligible)
            sid = rng.choice(list(u.sports))
            sp = self.sport(sid)
            created = round_minute(between(rng, max(u.created, self.launch + 30 * DAY), self.now - 2 * DAY))
            for _ in range(20):
                kind = sp["name"] if sp["name"] in T.VENUE_KINDS else "Mixed"
                name = f"{u.district} {rng.choice(T.VENUE_WORDS)} {rng.choice(T.VENUE_KINDS[kind])}"
                if (T.name_key(name), u.city, u.district) not in names:
                    break
            names.add((T.name_key(name), u.city, u.district))
            if u.city == "İstanbul":
                lat, lon = T.ISTANBUL_DISTRICTS[u.district][:2]
            else:
                lat, lon = T.OTHER_CITIES[u.city][u.district]
            has_point = rng.random() < 0.7
            status = "verified" if rng.random() < 0.35 else "unverified"
            v = self.add_venue(name, u.city, u.district,
                               f"{rng.choice(T.STREET_WORDS)} {rng.choice(T.STREET_KINDS)} No:{rng.randint(1, 120)}",
                               lat + rng.uniform(-0.02, 0.02) if has_point else None,
                               lon + rng.uniform(-0.02, 0.02) if has_point else None,
                               None, status, u.id, created)
            self.add_court(v, sid, f"{sp['court_word']} 1", rng.random() < 0.4, u.id, created)
        # duplicates that an admin merged into the existing venue (BR-27)
        imported = [v for v in self.venues if v.created_by is None]
        for _ in range(min(3, len(imported))):
            kept = rng.choice(imported)
            dup_name = kept.name + " Tesisleri" if not kept.name.endswith("Tesisleri") else kept.name.replace(" Tesisleri", "")
            if (T.name_key(dup_name), kept.city, kept.district) in names:
                continue
            names.add((T.name_key(dup_name), kept.city, kept.district))
            u = rng.choice([p for p in eligible if p.city == "İstanbul"])
            created = round_minute(between(rng, max(u.created, self.launch + 30 * DAY), self.now - 10 * DAY))
            v = self.add_venue(dup_name, kept.city, kept.district, None, None, None, None, "unverified", u.id, created)
            v.merged_into, v.active = kept.id, False

    # -- player sampling ---------------------------------------------------
    def pool(self, sid, city, district):
        key = (sid, city, district)
        if key not in self.pool_cache:
            side = T.ISTANBUL_DISTRICTS[district][3] if city == "İstanbul" else city
            pool, cum, total = [], [], 0.0
            for u in self.players:
                if sid not in u.sports:
                    continue
                if u.city != city:
                    loc = 0.01
                elif u.district == district:
                    loc = 8.0
                elif u.side == side:
                    loc = 2.0
                else:
                    loc = 0.5
                total += u.activeness * loc
                pool.append(u)
                cum.append(total)
            self.pool_cache[key] = (pool, cum)
        return self.pool_cache[key]

    def pick_player(self, sid, venue, t_from, t_to, start, end, exclude, lo=None, hi=None, tries=40):
        pool, cum = self.pool(sid, venue.city, venue.district)
        if not pool:
            return None
        rng = self.rng
        for _ in range(tries):
            u = pool[bisect.bisect_left(cum, rng.random() * cum[-1])]
            if u.id in exclude or not u.can_act(t_from, t_to):
                continue
            if lo is not None and not (lo <= u.sports[sid][0] <= hi):
                continue
            if overlaps(u.intervals, start, end):
                continue
            return u
        return None

    # -- teams -------------------------------------------------------------
    def make_teams(self):
        rng = self.rng
        n_teams = self.n(self.args.teams)
        team_sport = [("Football", 50), ("Futsal", 14), ("Basketball", 20), ("Volleyball", 12), ("Tennis", 4)]
        max_by_sport = {"Football": (12, 20), "Futsal": (8, 14), "Basketball": (8, 15), "Volleyball": (8, 16), "Tennis": (4, 10)}
        names = set()
        for i in range(n_teams):
            sname = wchoice(rng, team_sport)
            sid = self.sport_by_name[sname]
            captains = [u for u in self.players if sid in u.sports and u.status == "active"
                        and u.created < self.now - 10 * DAY]
            captain = rng.choices(captains, weights=[u.activeness for u in captains])[0]
            if i == 0:   # the demo player captains the first team
                captain = self.players[0]
                sid = self.sport_by_name["Football"]
            t = Team()
            t.id = len(self.teams) + 1
            t.sport = sid
            t.created = round_minute(between(rng, max(captain.created + DAY, self.launch + 7 * DAY), self.now - 5 * DAY))
            for _ in range(50):
                prefix = rng.choice([captain.district, rng.choice(T.TEAM_PREFIXES)])
                name = f"{prefix} {rng.choice(T.TEAM_WORDS_1)}"
                if (sid, name.lower()) not in names:
                    break
            names.add((sid, name.lower()))
            t.name = name[:60]
            t.city, t.district = captain.city, captain.district
            t.description = rng.choice(T.TEAM_DESCRIPTIONS) if rng.random() < 0.65 else None
            t.recruiting = rng.random() < 0.55
            lo, hi = max_by_sport[self.sport(sid)["name"]]
            t.max_members = rng.randint(lo, hi)
            t.captain = captain
            t.captain_history = [(t.created, captain)]
            t.members = {}
            self.add_member(t, captain, "active", t.created, t.created, None)

            # active members
            n_active = min(t.max_members, max(3, int(rng.gauss(9.5, 2.5))))
            pool, cum = self.pool(sid, t.city, t.district)
            tries = 0
            while self.count_active(t) < n_active and tries < 200:
                tries += 1
                u = pool[bisect.bisect_left(cum, rng.random() * cum[-1])]
                if u.id in t.members or u.created > self.now - 2 * DAY:
                    continue
                req = round_minute(between(rng, max(t.created, u.created) + HOUR, self.now - 2 * HOUR))
                joined = round_minute(min(req + dt.timedelta(hours=rng.uniform(0.5, 96)), self.now - HOUR))
                if u.active_until < FAR_FUTURE:            # suspended or deleted later
                    if joined >= u.active_until:
                        continue
                    if u.status == "deleted":              # FR-04: memberships become 'left'
                        self.add_member(t, u, "left", req, joined, u.active_until)
                        continue
                self.add_member(t, u, "active", req, joined, None)

            # membership history: left, removed, rejected, expired, pending (BR-23)
            for _ in range(max(0, int(rng.gauss(4.0, 1.6)))):
                u = pool[bisect.bisect_left(cum, rng.random() * cum[-1])]
                if u.id in t.members or u.created > self.now - 20 * DAY:
                    continue
                limit = min(self.now, u.active_until) - HOUR
                kind = wchoice(rng, [("left", 35), ("rejected", 22), ("expired", 18), ("removed", 8), ("pending", 17)])
                if kind == "pending":
                    if u.status != "active":
                        continue
                    req = round_minute(between(rng, max(t.created, self.now - 13 * DAY), self.now - HOUR))
                    self.add_member(t, u, "pending", req, None, None)
                elif kind == "expired":
                    req = round_minute(between(rng, max(t.created, u.created) + HOUR, limit - 15 * DAY))
                    if req + 14 * DAY > limit:
                        continue
                    self.add_member(t, u, "expired", req, None, req + 14 * DAY)
                elif kind == "rejected":
                    req = round_minute(between(rng, max(t.created, u.created) + HOUR, limit - 6 * DAY))
                    end = round_minute(req + dt.timedelta(hours=rng.uniform(1, 120)))
                    if end > limit:
                        continue
                    self.add_member(t, u, "rejected", req, None, end)
                else:
                    req = round_minute(between(rng, max(t.created, u.created) + HOUR, limit - 20 * DAY))
                    joined = round_minute(req + dt.timedelta(hours=rng.uniform(1, 72)))
                    end = round_minute(between(rng, joined + DAY, limit))
                    if not (req < joined < end <= limit):
                        continue
                    self.add_member(t, u, kind, req, joined, end)

            # captaincy transferred to another active member (FR-21)
            if rng.random() < 0.06:
                others = [m for m in t.members.values() if m.status == "active" and m.user is not captain
                          and m.user.status == "active"]
                if others:
                    m = rng.choice(others)
                    when = round_minute(between(rng, m.joined + HOUR, self.now - HOUR))
                    if when > m.joined:
                        t.captain = m.user
                        t.captain_history.append((when, m.user))
            self.teams.append(t)

    def add_member(self, team, u, status, req, joined, ended):
        m = Member()
        m.user, m.status, m.requested, m.joined, m.ended = u, status, req, joined, ended
        team.members[u.id] = m
        if joined:
            self.memberships[(u.id, team.sport)].append((team, m))

    @staticmethod
    def count_active(team):
        return sum(1 for m in team.members.values() if m.status == "active")

    def teammates(self, organizer, sid, t):
        out = []
        for team, m in self.memberships.get((organizer.id, sid), []):
            if m.joined <= t and (m.ended is None or m.ended > t):
                for other in team.members.values():
                    if other.user is not organizer and other.joined and other.joined <= t \
                            and (other.ended is None or other.ended > t):
                        out.append(other.user)
        return out

    # -- matches & participation --------------------------------------------
    def users_by_time(self):
        created = sorted(u.created for u in self.players)
        return lambda t: bisect.bisect_right(created, t) / len(created)

    def sample_start(self, upcoming, growth):
        rng = self.rng
        while True:
            if upcoming:
                d = rng.uniform(0, 28)
                if rng.random() > ((29 - d) / 29) ** 1.3:
                    continue
                day = (self.now + LOCAL_OFFSET).date() + dt.timedelta(days=int(d))
            else:
                d = rng.uniform(0, 365)
                day_t = self.history_start + dt.timedelta(days=d)
                if rng.random() > 0.3 + 0.7 * growth(day_t):
                    continue
                day = (day_t + LOCAL_OFFSET).date()
            dow = day.weekday()
            if rng.random() > [0.62, 0.62, 0.65, 0.68, 0.75, 1.0, 0.95][dow]:
                continue
            if dow >= 5:
                hours = [(9, 3), (10, 5), (11, 6), (12, 6), (13, 5), (14, 5), (15, 5), (16, 6),
                         (17, 6), (18, 6), (19, 7), (20, 7), (21, 6), (22, 3), (23, 1)]
            else:
                hours = [(8, 1), (9, 1), (10, 1), (11, 1), (12, 1), (13, 1), (14, 1), (15, 1), (16, 2),
                         (17, 4), (18, 7), (19, 10), (20, 10), (21, 9), (22, 6), (23, 2)]
            hour = wchoice(rng, hours)
            minute = 30 if rng.random() < 0.25 else 0
            local = dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)
            start = local - LOCAL_OFFSET           # stored in UTC
            if upcoming and start < self.now + HOUR:
                continue
            if not upcoming and start >= self.now - 2 * HOUR:
                continue
            return start

    def make_matches(self):
        rng = self.rng
        total = self.n(self.args.matches)
        n_up = int(round(total * 0.035))   # matches already created for the next 4 weeks
        growth = self.users_by_time()
        courts_cum, acc = [], 0.0
        for c in self.courts:
            acc += c.weight
            courts_cum.append(acc)
        failures = 0
        for k in range(total):
            upcoming = k >= total - n_up
            for attempt in range(150):
                m = self.try_match(upcoming, growth, courts_cum)
                if m:
                    break
            else:
                failures += 1
        self.stats["match_failures"] = failures
        self.matches.sort(key=lambda m: (m.created, m.start))
        for i, m in enumerate(self.matches, start=1):
            m.id = i

    def try_match(self, upcoming, growth, courts_cum):
        rng = self.rng
        start = self.sample_start(upcoming, growth)
        court = self.courts[bisect.bisect_left(courts_cum, rng.random() * courts_cum[-1])]
        sid = court.sport
        sp = self.sport(sid)
        end = start + dt.timedelta(minutes=wchoice(rng, sp["duration"]))
        if overlaps(court.intervals, start, end):
            return None
        # how long before the start the match was created: mostly a few days,
        # sometimes weeks; a match that would be created in the future does not exist yet
        if rng.random() < 0.7:
            lead_h = max(3.0, rng.expovariate(1 / 48))
        else:
            lead_h = rng.uniform(72, 24 * 21)
        created = round_minute(start - dt.timedelta(hours=lead_h))
        if created >= self.now or created < court.created or created < self.launch:
            return None
        venue = court.venue
        # organizer: plays the sport, active long enough, free in that slot (BR-11)
        until = FAR_FUTURE - DAY if upcoming else end + 4 * DAY
        org = self.pick_player(sid, venue, created, min(until, FAR_FUTURE - DAY), start, end, set())
        if org is None or org.sports[sid][3] > created:
            return None
        level = org.sports[sid][0]
        lo = hi = None
        if rng.random() < 0.55:
            lo = max(1, level - rng.choice([0, 1, 1, 2]))
            hi = min(5, level + rng.choice([0, 1, 1, 2]))

        m = Match()
        m.court, m.start, m.end, m.created = court, start, end, created
        m.organizer = m.creator = org
        m.capacity = wchoice(rng, sp["capacity"])
        m.min_skill, m.max_skill = lo, hi
        hours = (end - start).total_seconds() / 3600
        inflation = 1 - 0.28 * max(0.0, (self.now - start).days) / 365
        m.cost = min(50000, max(0, round(court.hourly * hours * inflation * rng.uniform(0.9, 1.1) / 50) * 50))
        m.score_a = m.score_b = m.recorded = m.cancelled_at = None
        m.rows, m.spots = {}, 0

        # status from the timeline (FR-13, FR-14, BR-20)
        window_end = end + 72 * HOUR
        r = rng.random()
        if window_end <= self.now:
            m.status = "cancelled" if r < 0.08 else ("unreported" if r < 0.13 else "completed")
        elif end <= self.now:
            m.status = "cancelled" if r < 0.05 else ("completed" if r < 0.5 else "scheduled")
        else:
            m.status = "cancelled" if r < 0.06 else "scheduled"
        if m.status == "cancelled":
            m.cancelled_at = round_minute(between(rng, created + 10 * MIN, min(start, self.now) - MIN))

        # titles
        local = start + LOCAL_OFFSET
        m.title = rng.choice(T.MATCH_TITLES[sp["name"]]).format(
            day=T.DAY_NAMES_TR[local.weekday()], district=venue.district, cap_half=max(1, m.capacity // 2),
            venue=venue.name, hour=local.strftime("%H:%M"))[:100]
        m.description = rng.choice(T.MATCH_DESCRIPTIONS) if rng.random() < 0.55 else None

        # register the booking, then the participants
        bisect.insort(court.intervals, (start, end))
        self.add_part(m, org, created, sid)
        self.fill_match(m, sid, upcoming)
        if m.status == "completed":
            self.finish_match(m, sid)
        elif m.status in ("unreported", "scheduled") and end <= self.now and rng.random() < 0.5:
            self.assign_sides(m, sid)
        elif upcoming and rng.random() < 0.15:
            self.assign_sides(m, sid)
        self.matches.append(m)
        return m

    def add_part(self, m, u, joined, sid, guests=0, note=None, status="confirmed", updated=None):
        rng = self.rng
        p = Part()
        p.user, p.status, p.guests, p.note = u, status, guests, note
        p.side = p.attended = None
        p.joined = joined
        p.updated = updated or joined
        p.position = None
        if status == "confirmed" and self.pos_by_sport[sid] and rng.random() < 0.5:
            pref = u.sports[sid][1]
            p.position = pref if pref and rng.random() < 0.75 else wchoice(rng, self.pos_by_sport[sid])
        m.rows[u.id] = p
        if status == "confirmed":
            m.spots += 1 + guests
            bisect.insort(u.intervals, (m.start, m.end))
        return p

    def fill_match(self, m, sid, upcoming):
        rng = self.rng
        cap = m.capacity
        if m.status == "completed" or (not upcoming and m.status != "cancelled"):
            occ = 1.0 if rng.random() < 0.65 else rng.uniform(0.75, 1.0)
        elif m.status == "cancelled":
            occ = rng.uniform(0.2, 0.9)
        else:
            days = (m.start - self.now).total_seconds() / 86400
            occ = rng.uniform(0.5, 1.0) if days < 3 else rng.uniform(0.15, 0.75)
            if rng.random() < 0.12:
                occ = 1.0
        target = max(1, min(cap, int(round(cap * occ))))
        latest_join = min(m.start - 15 * MIN, self.now - MIN,
                          m.cancelled_at - MIN if m.cancelled_at else FAR_FUTURE)
        if latest_join <= m.created:
            return
        friends = []
        if rng.random() < 0.45:   # teams play together (Q-11) and friends meet again (Q-01)
            friends = self.teammates(m.organizer, sid, m.created)
            rng.shuffle(friends)
        # organizer may bring guests too
        if rng.random() < 0.04 and target - m.spots >= 1:
            g = 1
            m.rows[m.organizer.id].guests = g
            m.rows[m.organizer.id].note = rng.choice(T.GUEST_NOTES)
            m.spots += g
        fails = 0
        while m.spots < target and fails < 25:
            u = None
            while friends and u is None:
                cand = friends.pop()
                if cand.id in m.rows or not cand.can_act(m.created, m.end) or overlaps(cand.intervals, m.start, m.end):
                    continue
                if m.min_skill is not None and not (m.min_skill <= cand.sports[sid][0] <= m.max_skill):
                    continue
                u = cand
            if u is None:
                u = self.pick_player(sid, m.court.venue, m.created, m.end, m.start, m.end, m.rows,
                                     m.min_skill, m.max_skill)
            if u is None:
                fails += 1
                continue
            lower = max(m.created, u.sports[sid][3]) + MIN
            if lower >= latest_join:
                fails += 1
                continue
            joined = round_minute(between(rng, lower, latest_join))
            guests, note = 0, None
            free = target - m.spots - 1
            if free >= 1 and rng.random() < 0.05:
                guests = 2 if (free >= 2 and rng.random() < 0.25) else 1
                note = rng.choice(T.GUEST_NOTES)
            self.add_part(m, u, joined, sid, guests, note)
            # somebody else joined and later left or was removed (BR-09)
            r = rng.random()
            if r < 0.12:
                lu = self.pick_player(sid, m.court.venue, m.created, m.start, m.start, m.end, m.rows,
                                      m.min_skill, m.max_skill, tries=10)
                if lu is not None:
                    lower = max(m.created, lu.sports[sid][3]) + MIN
                    if lower < latest_join - 10 * MIN:
                        j = round_minute(between(rng, lower, latest_join - 10 * MIN))
                        left = round_minute(between(rng, j + 5 * MIN, latest_join))
                        self.add_part(m, lu, j, sid, status="left" if r < 0.10 else "removed", updated=left)

    def assign_sides(self, m, sid):
        """FR-18: balanced sides from skill levels; guests play on the host's side."""
        confirmed = [p for p in m.rows.values() if p.status == "confirmed"]
        confirmed.sort(key=lambda p: (-p.user.sports[sid][0], p.user.id))
        half = math.ceil(m.spots / 2)
        size = {"A": 0, "B": 0}
        skill = {"A": 0, "B": 0}
        for p in confirmed:
            need = 1 + p.guests
            order = sorted("AB", key=lambda s: (skill[s], size[s]))
            side = order[0] if size[order[0]] + need <= half else order[1]
            p.side = side
            size[side] += need
            skill[side] += need * p.user.sports[sid][0]

    def finish_match(self, m, sid):
        """FR-14 / FR-18: score, attendance and result time inside the 72-hour window."""
        rng = self.rng
        self.assign_sides(m, sid)
        name = self.sport(sid)["name"]
        if name in ("Football", "Futsal"):
            a, b = int(rng.gammavariate(2.0, 2.3)), int(rng.gammavariate(2.0, 2.3))
        elif name == "Basketball":
            if m.capacity <= 6:
                a, b = 21, rng.randint(9, 19)
            else:
                a, b = rng.randint(45, 95), rng.randint(40, 90)
                if a == b:
                    a += rng.choice([-2, 2])
            if rng.random() < 0.5:
                a, b = b, a
        elif name == "Volleyball":
            a, b = 3, rng.randint(0, 2)
            if rng.random() < 0.5:
                a, b = b, a
        else:
            a, b = 2, rng.randint(0, 1)
            if rng.random() < 0.5:
                a, b = b, a
        m.score_a, m.score_b = min(a, 300), min(b, 300)
        r = rng.random()
        delay = rng.uniform(10, 360) if r < 0.7 else (rng.uniform(360, 2880) if r < 0.95 else rng.uniform(2880, 4260))
        m.recorded = round_minute(min(m.end + dt.timedelta(minutes=delay), self.now - MIN))
        if m.recorded < m.end:
            m.recorded = m.end
        if rng.random() < 0.88:
            for p in m.rows.values():
                if p.status == "confirmed":
                    p.attended = True if p.user is m.organizer else rng.random() < p.user.reliability
                    p.updated = m.recorded

    def transfer_organizers(self):
        """FR-29: some matches changed their organizer; a system message records it."""
        rng = self.rng
        for m in self.matches:
            if m.status == "cancelled" or rng.random() > 0.012:
                continue
            cands = [p for p in m.rows.values() if p.status == "confirmed" and p.user is not m.organizer
                     and p.user.status == "active"]
            if not cands:
                continue
            p = rng.choice(cands)
            lo, hi = p.joined + MIN, min(m.start, self.now) - MIN
            if hi <= lo:
                continue
            when = round_minute(between(rng, lo, hi))
            m.organizer = p.user
            self.add_message(m, None, None, None, "system", T.SYSTEM_ORGANIZER_CHANGED.format(name=p.user.name), when)

    def deactivate_courts(self):
        rng = self.rng
        upcoming = {m.court.id for m in self.matches if m.end > self.now}
        for c in self.courts:
            if c.id not in upcoming and c.created_by is None and rng.random() < 0.015:
                c.active = False

    # -- messages ------------------------------------------------------------
    def add_message(self, match, team, sender, recipient, kind, body, when, deleted=None, hidden=False):
        self.messages.append([match, team, sender, recipient, kind, body, when, deleted, hidden])

    def make_messages(self):
        rng = self.rng
        target = self.n(self.args.messages)
        t_match, t_team, t_private = target * 0.70, target * 0.20, target * 0.07

        # system messages for cancelled matches (FR-26)
        for m in self.matches:
            if m.status == "cancelled":
                self.add_message(m, None, None, None, "system", T.SYSTEM_MATCH_CANCELLED, m.cancelled_at)

        # match rooms
        eligible = [m for m in self.matches if sum(p.status == "confirmed" for p in m.rows.values()) >= 2
                    and m.created < self.now]
        p_has = 0.6
        mean = t_match / max(1, p_has * len(eligible))
        for m in eligible:
            if rng.random() > p_has:
                continue
            k = min(25, max(1, int(round(rng.expovariate(1 / mean)))))
            members = [p for p in m.rows.values() if p.status == "confirmed"]
            for _ in range(k):
                p = rng.choice(members)
                hi = min(m.end + 6 * HOUR, self.now - MIN, p.user.active_until - MIN,
                         m.cancelled_at if m.cancelled_at else FAR_FUTURE)
                lo = p.joined + MIN
                if hi <= lo:
                    continue
                when = round_minute(between(rng, lo, hi))
                body = rng.choice(T.MATCH_ROOM_AFTER if when > m.end else T.MATCH_ROOM_MESSAGES)
                self.add_message(m, None, p.user, None, "user", body, when)

        # team rooms
        weights = []
        for t in self.teams:
            age = max(1.0, (self.now - t.created).days)
            weights.append(age * len(t.members))
        scale = t_team / max(1.0, sum(weights))
        for t, w in zip(self.teams, weights):
            k = int(round(w * scale * rng.uniform(0.5, 1.5)))
            rows = [m for m in t.members.values() if m.joined]
            for _ in range(k):
                when = round_minute(between(rng, t.created + MIN, self.now - MIN))
                active = [m for m in rows if m.joined <= when and (m.ended is None or m.ended > when)
                          and m.user.active_until > when]
                if not active:
                    continue
                m = rng.choice(active)
                self.add_message(None, t, m.user, None, "user", rng.choice(T.TEAM_ROOM_MESSAGES), when)
            for when, cap in t.captain_history[1:]:
                self.add_message(None, t, None, None, "system", T.SYSTEM_CAPTAIN_CHANGED.format(name=cap.name), when)

        # private inquiries to organizers / captains and their replies (FR-27)
        n_inq = int(t_private / 1.7)
        open_matches = [m for m in self.matches if m.status != "cancelled" and m.organizer is m.creator]
        for _ in range(n_inq):
            if rng.random() < 0.7 and open_matches:
                m = rng.choice(open_matches)
                sid = m.court.sport
                hi = min(m.start, self.now) - MIN
                if hi <= m.created + MIN:
                    continue
                when = round_minute(between(rng, m.created + MIN, hi))
                u = self.pick_player(sid, m.court.venue, when, when, m.start, m.start, m.rows, tries=15)
                if u is None:
                    continue
                self.add_message(m, None, u, m.organizer, "user", rng.choice(T.INQUIRY_MESSAGES), when)
                if rng.random() < 0.7:
                    reply = round_minute(when + dt.timedelta(minutes=rng.uniform(5, 720)))
                    if reply < self.now and reply < m.organizer.active_until:
                        self.add_message(m, None, m.organizer, u, "user", rng.choice(T.REPLY_MESSAGES), reply)
            else:
                t = rng.choice(self.teams)
                when = round_minute(between(rng, t.created + HOUR, self.now - MIN))
                fake = Venue()
                fake.city, fake.district = t.city, t.district
                u = self.pick_player(t.sport, fake, when, when, when, when, t.members, tries=15)
                if u is None:
                    continue
                captain = [c for (since, c) in t.captain_history if since <= when][-1]
                self.add_message(None, t, u, captain, "user", rng.choice(T.INQUIRY_MESSAGES), when)
                if rng.random() < 0.7:
                    reply = round_minute(when + dt.timedelta(minutes=rng.uniform(5, 1440)))
                    still = [c for (since, c) in t.captain_history if since <= reply][-1]
                    if reply < self.now and still is captain:
                        self.add_message(None, t, captain, u, "user", rng.choice(T.REPLY_MESSAGES), reply)

        # soft deletes by the sender and admin moderation
        for msg in self.messages:
            if msg[4] != "user":
                continue
            r = rng.random()
            if r < 0.02:
                d = round_minute(msg[6] + dt.timedelta(minutes=rng.uniform(1, 2880)))
                msg[7] = d if d < self.now else None
            elif r < 0.024:
                msg[8] = True
        self.messages.sort(key=lambda x: x[6])

    # -- output -------------------------------------------------------------
    def run(self):
        self.make_sports()
        self.make_users()
        self.make_tokens()
        self.load_venues()
        self.make_player_venues()
        self.make_teams()
        self.make_matches()
        self.transfer_organizers()
        self.deactivate_courts()
        self.make_messages()

    def write(self, path):
        pw_hash = werkzeug_scrypt(DEMO_PASSWORD, "mmSeed" + str(self.args.seed).rjust(10, "0"))
        out = open(path, "w", encoding="utf-8", newline="\n")
        w = out.write
        w("-- =====================================================================\n")
        w("--  MatchMakers seed data - GENERATED FILE, do not edit by hand.\n")
        w(f"--  generate_seed.py --seed {self.args.seed} --scale {self.args.scale} --now {self.now.isoformat()}\n")
        w(f"--  venues/courts: {self.stats['venue_source']}\n")
        w("--  Loads into an empty schema (run rebuild.sql first). Constraints stay enabled.\n")
        w("-- =====================================================================\n")
        w("\\set ON_ERROR_STOP on\nSET client_min_messages = warning;\nSET TIME ZONE 'UTC';\nBEGIN;\n\n")

        def copy(table, cols, rows):
            w(f"COPY {table} ({', '.join(cols)}) FROM stdin;\n")
            n = 0
            for r in rows:
                w("\t".join(copy_value(v) for v in r))
                w("\n")
                n += 1
            w("\\.\n\n")
            self.stats[table] = n

        def users():
            for u in self.users:
                if u.status == "deleted":
                    yield (u.id, f"deleted-{u.id}@deleted.invalid", "!deleted", u.role, u.status, 0, None,
                           u.session_version + 1, u.created, u.last_login)
                else:
                    yield (u.id, u.email, pw_hash, u.role, u.status, u.failed, u.locked_until,
                           u.session_version, u.created, u.last_login)
        copy("users", ["user_id", "email", "password_hash", "role", "status", "failed_login_count",
                       "locked_until", "session_version", "created_at", "last_login_at"], users())

        copy("player_profiles", ["user_id", "first_name", "last_name", "birth_date", "city", "district", "bio", "updated_at"],
             ((u.id, u.first, u.last, u.birth, u.city, u.district, u.bio, u.profile_updated)
              for u in self.players if u.status != "deleted"))

        copy("password_reset_tokens", ["token_id", "user_id", "token_hash", "created_at", "expires_at", "used_at"],
             self.tokens)

        copy("sports", ["sport_id", "name", "default_team_size", "is_active"],
             ((s["id"], s["name"], s["team_size"], True) for s in self.sports))
        copy("positions", ["position_id", "sport_id", "code", "name"], self.positions)

        copy("player_sports", ["user_id", "sport_id", "skill_level", "preferred_position_id", "looking_for_team", "created_at"],
             ((u.id, sid, v[0], v[1], v[2], v[3]) for u in self.players if u.status != "deleted"
              for sid, v in sorted(u.sports.items())))

        copy("venues", ["venue_id", "name", "city", "district", "address", "latitude", "longitude", "osm_id",
                        "status", "created_by", "merged_into", "is_active", "created_at"],
             ((v.id, v.name, v.city, v.district, v.address, v.lat, v.lon, v.osm_id, v.status, v.created_by,
               v.merged_into, v.active, v.created) for v in self.venues))

        copy("courts", ["court_id", "venue_id", "sport_id", "name", "is_indoor", "created_by", "is_active", "created_at"],
             ((c.id, c.venue.id, c.sport, c.name, c.indoor, c.created_by, c.active, c.created) for c in self.courts))

        copy("matches", ["match_id", "organizer_id", "court_id", "title", "description", "starts_at", "ends_at",
                         "capacity", "min_skill", "max_skill", "court_cost", "status", "score_a", "score_b",
                         "result_recorded_at", "created_at"],
             ((m.id, m.organizer.id, m.court.id, m.title, m.description, m.start, m.end, m.capacity,
               m.min_skill, m.max_skill, f"{m.cost:.2f}", m.status, m.score_a, m.score_b, m.recorded, m.created)
              for m in self.matches))

        w("-- confirmed_count is maintained by the mp_confirmed_count trigger while loading (BR-10)\n")
        copy("match_participants", ["match_id", "user_id", "status", "guest_count", "guest_note", "team_side",
                                    "position_id", "attended", "joined_at", "updated_at"],
             ((m.id, p.user.id, p.status, p.guests, p.note if p.guests else None, p.side, p.position,
               p.attended, p.joined, p.updated)
              for m in self.matches for p in sorted(m.rows.values(), key=lambda p: p.joined)))

        copy("teams", ["team_id", "name", "sport_id", "captain_id", "city", "district", "description",
                       "is_recruiting", "max_members", "created_at"],
             ((t.id, t.name, t.sport, t.captain.id, t.city, t.district, t.description, t.recruiting,
               t.max_members, t.created) for t in self.teams))
        copy("team_members", ["team_id", "user_id", "status", "requested_at", "joined_at", "ended_at"],
             ((t.id, m.user.id, m.status, m.requested, m.joined, m.ended)
              for t in self.teams for m in sorted(t.members.values(), key=lambda m: m.requested)))

        copy("messages", ["message_id", "match_id", "team_id", "sender_id", "recipient_id", "kind", "body",
                          "created_at", "deleted_at", "is_hidden"],
             ((i, mt.id if mt else None, tm.id if tm else None, s.id if s else None, r.id if r else None,
               kind, body, when, deleted, hidden)
              for i, (mt, tm, s, r, kind, body, when, deleted, hidden) in enumerate(self.messages, start=1)))

        w("-- identity sequences continue after the generated ids\nDO $$\nBEGIN\n")
        for table, col in [("users", "user_id"), ("password_reset_tokens", "token_id"), ("sports", "sport_id"),
                           ("positions", "position_id"), ("venues", "venue_id"), ("courts", "court_id"),
                           ("matches", "match_id"), ("teams", "team_id"), ("messages", "message_id")]:
            w(f"  PERFORM setval(pg_get_serial_sequence('{table}', '{col}'), (SELECT max({col}) FROM {table}));\n")
        w("  -- derived court reference prices (BR-19, NFR-12)\n  PERFORM refresh_reference_prices();\nEND $$;\n\n")
        w("COMMIT;\n\nANALYZE;\n")
        out.close()


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=os.path.join(HERE, "seed.sql"), help="output SQL file (default: db/seed/seed.sql)")
    ap.add_argument("--venues", default=os.path.join(HERE, "data", "istanbul_venues.json"),
                    help="cleaned OSM venue file from fetch_osm.py (fallback list if missing)")
    ap.add_argument("--seed", type=int, default=302, help="random seed (default 302)")
    ap.add_argument("--now", help="reference time, ISO 8601 (default: now, rounded down to the hour). "
                                  "Generate shortly before loading: past/upcoming matches are relative to it.")
    ap.add_argument("--scale", type=float, default=1.0, help="multiply all row counts (e.g. 0.1 for tests)")
    ap.add_argument("--users", type=int, default=2000)
    ap.add_argument("--matches", type=int, default=10000)
    ap.add_argument("--teams", type=int, default=300)
    ap.add_argument("--messages", type=int, default=30000)
    ap.add_argument("--tokens", type=int, default=200)
    ap.add_argument("--player-venues", type=int, default=30)
    ap.add_argument("--fallback-venues", type=int, default=400)
    args = ap.parse_args(argv)
    if args.now:
        now = dt.datetime.fromisoformat(args.now)
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
    else:
        now = dt.datetime.now(UTC)
    args.now = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    return args


def main():
    args = parse_args()
    g = Generator(args)
    g.run()
    g.write(args.out)
    s = g.stats
    print(f"wrote {args.out}")
    print(f"  reference time : {args.now.isoformat()}  (seed {args.seed}, scale {args.scale})")
    print(f"  venues/courts  : {s['venue_source']}")
    for t in ["users", "player_profiles", "password_reset_tokens", "sports", "positions", "player_sports",
              "venues", "courts", "matches", "match_participants", "teams", "team_members", "messages"]:
        print(f"  {t:<22} {s[t]:>8,}")
    if s.get("match_failures"):
        print(f"  (could not place {s['match_failures']} matches; try a larger venue list)")
    print(f"  demo logins    : admin@matchmakers.test / demo@matchmakers.test, password {DEMO_PASSWORD}")


if __name__ == "__main__":
    main()
