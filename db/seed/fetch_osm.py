#!/usr/bin/env python3
"""
Fetch real İstanbul sports venues and courts from OpenStreetMap (Overpass API)
and write the cleaned list that generate_seed.py loads.

    python db/seed/fetch_osm.py                    # downloads and writes data/istanbul_venues.json
    python db/seed/fetch_osm.py --raw saved.json   # re-clean an earlier download without the network
    python db/seed/fetch_osm.py --url https://overpass.kumi.systems/api/interpreter   # mirror if busy

Run it once (it needs internet access) and commit data/istanbul_venues.json, so
everybody builds the same database without downloading again.
Data © OpenStreetMap contributors, available under the ODbL
(https://www.openstreetmap.org/copyright).

Cleaning rules (proposal 2.3, M2 section 7; refined on the real download, 22.12.2026):
  * pitches (leisure=pitch) with sport = soccer, futsal, basketball, volleyball or
    tennis become courts; sports centres (leisure=sports_centre) become venues
  * centres that are not ball-sport facilities are dropped: a sport tag with only
    swimming, fitness, climbing, karting, shooting, ... or a name such as gym,
    pilates, fitness, spa, yüzme havuzu, go kart, plaj (unless the name also says
    "spor merkezi / kompleksi / tesisi / salonu / kulübü")
  * a pitch within 250 m of a named sports centre is a court of that centre
  * the other pitches are clustered: a named pitch joins a cluster when it is
    within 120 m of it, or within 300 m with the same base name ("Şampiyon
    Halısaha" and "Şampiyon Halısaha 2" are one facility); an unnamed pitch joins
    a cluster within 80 m. A cluster with a usable name becomes one venue with
    several courts; unnamed clusters (mostly school and park pitches) are skipped
  * a usable name is not just a number or a court label ("6", "Kapalı 2", "Kort 3");
    such pitches keep their label as the court name
  * a named indoor hall without mapped pitches (sport tag, or "spor salonu",
    "spor sarayı" in the name) gets one court per sport in its sport tag; without
    a sport tag a multi-purpose hall gets basketball, volleyball and futsal
  * district = addr:district when it is a known İstanbul district, otherwise
    the nearest district centre
  * indoor = indoor=yes / covered=yes / building tag; an indoor or covered soccer
    pitch and a pitch whose name says futsal are futsal
  * osm_id is stored as "type/id" (ids are unique only per element type)
  * venue names are unique per district, court names per venue, compared with
    name_key() like the UNIQUE indexes (case-insensitive, I / ı / i alike)
"""

import argparse
import datetime as dt
import json
import math
import re
import os
import sys
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import seed_text as T  # noqa: E402

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OVERPASS_MIRROR = "https://overpass.kumi.systems/api/interpreter"   # use with --url if the main server is busy
QUERY = """
[out:json][timeout:180];
area["ISO3166-2"="TR-34"]["admin_level"="4"]->.ist;
(
  nwr["leisure"="sports_centre"](area.ist);
  nwr["leisure"="pitch"]["sport"~"soccer|futsal|basketball|volleyball|tennis"](area.ist);
);
out tags center;
"""

SPORT_MAP = {"soccer": "Football", "futsal": "Futsal", "basketball": "Basketball",
             "volleyball": "Volleyball", "tennis": "Tennis"}
COURT_WORD = {s["name"]: s["court_word"] for s in T.SPORTS}
ATTACH_METERS = 250
MAX_VENUES = 500


def distance_m(lat1, lon1, lat2, lon2):
    """Equirectangular approximation, good enough inside one city."""
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    y = math.radians(lat2 - lat1)
    return 6371000 * math.hypot(x, y)


def coords(el):
    if "lat" in el and "lon" in el:
        return el["lat"], el["lon"]
    c = el.get("center")
    if c:
        return c["lat"], c["lon"]
    return None, None


def sports_of(tags):
    out = []
    for token in tags.get("sport", "").replace(",", ";").split(";"):
        s = SPORT_MAP.get(token.strip().lower())
        if s and s not in out:
            out.append(s)
    return out


def is_indoor(tags):
    return tags.get("indoor") in ("yes", "room", "area") or tags.get("covered") == "yes" or "building" in tags


def district_of(tags, lat, lon):
    d = (tags.get("addr:district") or "").strip()
    for name in T.ISTANBUL_DISTRICTS:
        if d.casefold() == name.casefold():
            return name
    return min(T.ISTANBUL_DISTRICTS,
               key=lambda n: distance_m(lat, lon, T.ISTANBUL_DISTRICTS[n][0], T.ISTANBUL_DISTRICTS[n][1]))


def address_of(tags):
    street = tags.get("addr:street")
    if not street:
        return None
    no = tags.get("addr:housenumber")
    return f"{street} No:{no}" if no else street


def clean_name(s):
    return " ".join(s.split())[:100] if s else None


NON_BALL_SPORTS = {"swimming", "fitness", "climbing", "karting", "shooting", "gymnastics", "equestrian",
                   "yoga", "boxing", "martial_arts", "dance", "bowling", "ice_skating", "motor", "archery",
                   "paintball", "diving", "billiards", "chess", "running", "athletics", "table_tennis"}
NON_BALL_WORDS = ("gym", "pilates", "fitness", "fit ", "bfit", "spa ", "spa&", " spa", "yüzme", "havuz", "go kart",
                  "gokart", "karting", "plaj", "atıcılık", "binicilik", "yoga", "dans ", "bowling", "buz pisti")
FACILITY_WORDS = ("spor merkez", "spor kompleks", "spor tesis", "spor salon", "spor kulüb", "spor parkı", "spor sarayı")
HALL_WORDS = ("spor salonu", "spor sarayı", "kapalı spor", "spor salon")
LABEL_RE = re.compile(r"^\W*(\d+|[a-zçğıöşü]{1,2}|(kapalı|kort|saha|court|pitch|no)\.?\s*\d+)(\s*\(.*\))?\W*$", re.I)
# keyword lists are compared in name_key() form (ı -> i), like the names
NON_BALL_WORDS, FACILITY_WORDS, HALL_WORDS = ([T.name_key(w) for w in ws] for ws in (NON_BALL_WORDS, FACILITY_WORDS, HALL_WORDS))
CLUSTER_M, SAME_NAME_M, UNNAMED_M = 120, 300, 80
HALL_SPORT_TR = {"Basketball": "Basketbol", "Volleyball": "Voleybol", "Futsal": "Futsal",
                 "Football": "Futbol", "Tennis": "Tenis"}


def courts_names(courts):
    return {c["name"] for c in courts}


def lower_tr(s):
    return T.name_key(s or "")


def is_ball_centre(tags):
    name = f" {lower_tr(tags.get('name'))} "
    if any(w in name for w in FACILITY_WORDS):         # "... Yüzme Havuzu ve Spor Merkezi" stays
        return True
    sports = {t.strip().lower() for t in tags.get("sport", "").replace(",", ";").split(";") if t.strip()}
    if sports and sports <= NON_BALL_SPORTS:
        return False
    return not any(w in name for w in NON_BALL_WORDS)


def usable_name(s):
    """A venue name, not a court label such as '6', 'B' or 'Kapalı 2'."""
    return bool(s) and not LABEL_RE.match(s)


def base_name(s):
    """'Şampiyon Halısaha (2)' / 'Futbol Park 2. Saha' -> comparable stem."""
    b = re.sub(r"\(\s*\d+\s*\)|\b\d+\.?\s*(saha|kort)?\b", " ", lower_tr(s))
    return " ".join(b.split())


def fetch(timeout, url=OVERPASS_URL):
    data = urllib.parse.urlencode({"data": QUERY}).encode()
    req = urllib.request.Request(url, data=data,
                                 headers={"User-Agent": "MatchMakers-BBF302E-student-project/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def clean(raw):
    centres, pitches, dropped = [], [], 0
    for el in raw.get("elements", []):
        tags = el.get("tags", {})
        lat, lon = coords(el)
        if lat is None:
            continue
        item = {"osm_id": f"{el['type']}/{el['id']}", "tags": tags, "lat": lat, "lon": lon}
        if tags.get("leisure") == "sports_centre":
            if clean_name(tags.get("name")):
                if is_ball_centre(tags):
                    centres.append(item)
                else:
                    dropped += 1
        elif tags.get("leisure") == "pitch" and sports_of(tags):
            pitches.append(item)

    venues = {}
    for c in centres:
        venues[c["osm_id"]] = {"src": c, "name": clean_name(c["tags"]["name"]), "courts": []}

    def near(points, p, radius):
        cell = 0.005
        gx, gy = int(p["lat"] / cell), int(p["lon"] / cell)
        best, best_d = None, radius
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for c in points.get((gx + dx, gy + dy), []):
                    d = distance_m(p["lat"], p["lon"], c["lat"], c["lon"])
                    if d < best_d:
                        best, best_d = c, d
        return best

    grid = {}
    for c in centres:
        grid.setdefault((int(c["lat"] / 0.005), int(c["lon"] / 0.005)), []).append(c)
    lone = []
    for p in pitches:
        best = near(grid, p, ATTACH_METERS)
        if best is not None:
            venues[best["osm_id"]]["courts"].append(p)
        else:
            lone.append(p)

    # cluster the lone pitches (union-find); named pitches first
    named = [p for p in lone if clean_name(p["tags"].get("name"))]
    unnamed = [p for p in lone if not clean_name(p["tags"].get("name"))]
    parent = list(range(len(named)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(named):
        for j in range(i + 1, len(named)):
            b = named[j]
            if abs(a["lat"] - b["lat"]) > 0.004 or abs(a["lon"] - b["lon"]) > 0.005:
                continue
            d = distance_m(a["lat"], a["lon"], b["lat"], b["lon"])
            na, nb = a["tags"]["name"], b["tags"]["name"]
            if d <= CLUSTER_M or (d <= SAME_NAME_M and base_name(na) and base_name(na) == base_name(nb)):
                parent[find(i)] = find(j)
    clusters = {}
    for i, p in enumerate(named):
        clusters.setdefault(find(i), []).append(p)
    cgrid = {}
    for k, members in clusters.items():
        for p in members:
            cgrid.setdefault((int(p["lat"] / 0.005), int(p["lon"] / 0.005)), []).append({**p, "cluster": k})
    for p in unnamed:
        best = near(cgrid, p, UNNAMED_M)
        if best is not None:
            clusters[best["cluster"]].append(p)
    for k, members in clusters.items():
        names = [clean_name(p["tags"].get("name")) for p in members if usable_name(clean_name(p["tags"].get("name")))]
        if not names:
            continue                      # only court labels: no facility name to show
        # the shortest stem of the most common base name, e.g. "Şampiyon Halısaha"
        stems = {}
        for n in names:
            stems.setdefault(base_name(n), []).append(n)
        group = max(stems.values(), key=lambda g: (len(g), -min(len(x) for x in g)))
        first = min(group, key=len)
        src = next(p for p in members if clean_name(p["tags"].get("name")) == first)
        name = first
        if len(group) > 1:                # "Futbol Park 1. Saha" + "Futbol Park 2. Saha" -> "Futbol Park"
            name = re.sub(r"\s*\(\d+\)$|\s+\d+\.?\s*(Saha|Sahası|Kort|Kortu)?$", "", first, flags=re.I) or first
        venues[src["osm_id"]] = {"src": src, "name": name, "courts": members, "cluster": True}

    out, used_names = [], set()
    for key, v in venues.items():
        src = v["src"]
        tags = src["tags"]
        name = v["name"]
        district = district_of(tags, src["lat"], src["lon"])
        courts, names, counter = [], set(), {}
        court_sources = v["courts"] or [src]
        is_hall = tags.get("leisure") == "sports_centre" and any(w in lower_tr(name) for w in HALL_WORDS)
        if is_hall and v["courts"]:
            court_sources = v["courts"] + [src]     # the hall itself, next to its outdoor pitches
        for p in court_sources:
            ptags = p["tags"]
            hall = p is src and tags.get("leisure") == "sports_centre"
            sports = sports_of(ptags) or sports_of(tags)
            if hall and not sports and any(w in lower_tr(name) for w in HALL_WORDS):
                sports = ["Basketball", "Volleyball", "Futsal"]     # multi-purpose indoor hall
            if not sports:
                continue
            indoor = is_indoor(ptags) or hall
            own = clean_name(ptags.get("name")) if (p is not src or v.get("cluster")) else None
            hall_label = hall and is_hall
            # a sports centre without mapped pitches: one court per sport it lists;
            # a pitch is one court, so a multi-sport pitch keeps its first sport
            for sport in (sports if hall else sports[:1]):
                if sport == "Football" and (indoor and (ptags.get("indoor") == "yes" or ptags.get("covered") == "yes")
                                            or "futsal" in lower_tr(own or ptags.get("name"))):
                    sport = "Futsal"
                if hall_label and f"Kapalı Salon ({HALL_SPORT_TR[sport]})" not in courts_names(courts):
                    cname = f"Kapalı Salon ({HALL_SPORT_TR[sport]})"
                elif own and not own.strip().isdigit() and T.name_key(own) != T.name_key(name) \
                        and T.name_key(own[:60]) not in names:
                    cname = own[:60]
                else:
                    counter[sport] = counter.get(sport, 0) + 1
                    cname = f"{COURT_WORD[sport]} {counter[sport]}"
                    while T.name_key(cname) in names:
                        counter[sport] += 1
                        cname = f"{COURT_WORD[sport]} {counter[sport]}"
                names.add(T.name_key(cname))
                courts.append({"name": cname, "sport": sport, "is_indoor": bool(indoor)})
        if not courts:
            continue
        base, k = name, 2
        while (T.name_key(name), district) in used_names:
            name = f"{base} ({k})"[:100]
            k += 1
        used_names.add((T.name_key(name), district))
        out.append({"osm_id": key, "name": name, "district": district, "address": address_of(tags),
                    "lat": round(src["lat"], 6), "lon": round(src["lon"], 6), "courts": courts})

    # keep the venues with most courts first, then by OSM id for a stable order
    out.sort(key=lambda v: (-len(v["courts"]), v["osm_id"]))
    return out[:MAX_VENUES], len(centres), len(pitches), dropped


def main():
    ap = argparse.ArgumentParser(description="Fetch and clean İstanbul venues from OpenStreetMap.")
    ap.add_argument("--raw", help="use a saved Overpass JSON file instead of downloading")
    ap.add_argument("--save-raw", default=os.path.join(HERE, "data", "osm_raw.json"),
                    help="where to keep the raw download (not committed)")
    ap.add_argument("--out", default=os.path.join(HERE, "data", "istanbul_venues.json"))
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--url", default=OVERPASS_URL, help=f"Overpass endpoint (mirror: {OVERPASS_MIRROR})")
    args = ap.parse_args()

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    if args.raw:
        with open(args.raw, encoding="utf-8") as f:
            raw = json.load(f)
    else:
        print("querying Overpass API (can take 1-3 minutes) ...")
        raw = fetch(args.timeout, args.url)
        with open(args.save_raw, "w", encoding="utf-8") as f:
            json.dump(raw, f, ensure_ascii=False)
    if not raw.get("elements"):
        sys.exit("Overpass returned no elements (server busy or the area query failed); try again later.")
    venues, n_centres, n_pitches, n_dropped = clean(raw)
    doc = {
        "source": "OpenStreetMap via Overpass API",
        "license": "© OpenStreetMap contributors, ODbL 1.0 - https://www.openstreetmap.org/copyright",
        "fetched_at": raw.get("osm3s", {}).get("timestamp_osm_base") or dt.datetime.now(dt.timezone.utc).isoformat(),
        "venues": venues,
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    n_courts = sum(len(v["courts"]) for v in venues)
    print(f"OSM elements: {n_centres} named ball-sport centres ({n_dropped} other centres dropped), {n_pitches} pitches")
    print(f"wrote {args.out}: {len(venues)} venues, {n_courts} courts")
    by_sport = {}
    for v in venues:
        for c in v["courts"]:
            by_sport[c["sport"]] = by_sport.get(c["sport"], 0) + 1
    print("courts per sport:", ", ".join(f"{k} {n}" for k, n in sorted(by_sport.items())))


if __name__ == "__main__":
    main()
