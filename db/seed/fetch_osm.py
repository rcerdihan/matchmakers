#!/usr/bin/env python3
"""
Fetch real İstanbul sports venues and courts from OpenStreetMap (Overpass API)
and write the cleaned list that generate_seed.py loads.

    python db/seed/fetch_osm.py                    # downloads and writes data/istanbul_venues.json
    python db/seed/fetch_osm.py --raw saved.json   # re-clean an earlier download without the network

Run it once (it needs internet access) and commit data/istanbul_venues.json, so
everybody builds the same database without downloading again.
Data © OpenStreetMap contributors, available under the ODbL
(https://www.openstreetmap.org/copyright).

Cleaning rules (proposal 2.3, M2 section 7):
  * pitches (leisure=pitch) with sport = soccer, futsal, basketball, volleyball or
    tennis become courts; sports centres (leisure=sports_centre) become venues
  * a pitch within 250 m of a named sports centre is a court of that centre;
    a named pitch on its own becomes a one-court venue; unnamed lone pitches
    (mostly school and park pitches) are skipped
  * a named sports centre without mapped pitches gets one court per sport in
    its sport tag (indoor halls)
  * district = addr:district when it is a known İstanbul district, otherwise
    the nearest district centre
  * indoor = indoor=yes / covered=yes / building tag; an indoor soccer pitch is
    treated as futsal
  * osm_id is stored as "type/id" (ids are unique only per element type)
  * venue names are unique per district (case-insensitive), court names per venue
"""

import argparse
import datetime as dt
import json
import math
import os
import sys
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import seed_text as T  # noqa: E402

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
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


def fetch(timeout):
    data = urllib.parse.urlencode({"data": QUERY}).encode()
    req = urllib.request.Request(OVERPASS_URL, data=data,
                                 headers={"User-Agent": "MatchMakers-BBF302E-student-project/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def clean(raw):
    centres, pitches = [], []
    for el in raw.get("elements", []):
        tags = el.get("tags", {})
        lat, lon = coords(el)
        if lat is None:
            continue
        item = {"osm_id": f"{el['type']}/{el['id']}", "tags": tags, "lat": lat, "lon": lon}
        if tags.get("leisure") == "sports_centre":
            if clean_name(tags.get("name")):
                centres.append(item)
        elif tags.get("leisure") == "pitch" and sports_of(tags):
            pitches.append(item)

    venues = {}
    for c in centres:
        venues[c["osm_id"]] = {"src": c, "courts": []}

    # grid index of the centres for the 250 m search
    cell = 0.005
    grid = {}
    for c in centres:
        grid.setdefault((int(c["lat"] / cell), int(c["lon"] / cell)), []).append(c)

    for p in pitches:
        gx, gy = int(p["lat"] / cell), int(p["lon"] / cell)
        best, best_d = None, ATTACH_METERS
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for c in grid.get((gx + dx, gy + dy), []):
                    d = distance_m(p["lat"], p["lon"], c["lat"], c["lon"])
                    if d < best_d:
                        best, best_d = c, d
        if best is not None:
            venues[best["osm_id"]]["courts"].append(p)
        elif clean_name(p["tags"].get("name")):
            venues[p["osm_id"]] = {"src": p, "courts": [p]}

    out, used_names = [], set()
    for key, v in venues.items():
        src = v["src"]
        tags = src["tags"]
        name = clean_name(tags.get("name"))
        district = district_of(tags, src["lat"], src["lon"])
        courts, names, counter = [], set(), {}
        court_sources = v["courts"] or [src]
        for p in court_sources:
            ptags = p["tags"]
            sports = sports_of(ptags) or sports_of(tags)
            if not sports:
                continue
            hall = p is src and tags.get("leisure") == "sports_centre"
            indoor = is_indoor(ptags) or hall
            # a sports centre without mapped pitches: one court per sport it lists;
            # a pitch is one court, so a multi-sport pitch keeps its first sport
            for sport in (sports if hall else sports[:1]):
                if sport == "Football" and indoor and ptags.get("indoor") == "yes":
                    sport = "Futsal"
                own = clean_name(ptags.get("name")) if p is not src else None
                if own and own.lower() != name.lower() and own.lower() not in names:
                    cname = own[:60]
                else:
                    counter[sport] = counter.get(sport, 0) + 1
                    cname = f"{COURT_WORD[sport]} {counter[sport]}"
                    while cname.lower() in names:
                        counter[sport] += 1
                        cname = f"{COURT_WORD[sport]} {counter[sport]}"
                names.add(cname.lower())
                courts.append({"name": cname, "sport": sport, "is_indoor": bool(indoor)})
        if not courts:
            continue
        base, k = name, 2
        while (name.lower(), district) in used_names:
            name = f"{base} ({k})"[:100]
            k += 1
        used_names.add((name.lower(), district))
        out.append({"osm_id": key, "name": name, "district": district, "address": address_of(tags),
                    "lat": round(src["lat"], 6), "lon": round(src["lon"], 6), "courts": courts})

    # keep the venues with most courts first, then by OSM id for a stable order
    out.sort(key=lambda v: (-len(v["courts"]), v["osm_id"]))
    return out[:MAX_VENUES], len(centres), len(pitches)


def main():
    ap = argparse.ArgumentParser(description="Fetch and clean İstanbul venues from OpenStreetMap.")
    ap.add_argument("--raw", help="use a saved Overpass JSON file instead of downloading")
    ap.add_argument("--save-raw", default=os.path.join(HERE, "data", "osm_raw.json"),
                    help="where to keep the raw download (not committed)")
    ap.add_argument("--out", default=os.path.join(HERE, "data", "istanbul_venues.json"))
    ap.add_argument("--timeout", type=int, default=240)
    args = ap.parse_args()

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    if args.raw:
        with open(args.raw, encoding="utf-8") as f:
            raw = json.load(f)
    else:
        print("querying Overpass API (can take 1-3 minutes) ...")
        raw = fetch(args.timeout)
        with open(args.save_raw, "w", encoding="utf-8") as f:
            json.dump(raw, f, ensure_ascii=False)
    if not raw.get("elements"):
        sys.exit("Overpass returned no elements (server busy or the area query failed); try again later.")
    venues, n_centres, n_pitches = clean(raw)
    doc = {
        "source": "OpenStreetMap via Overpass API",
        "license": "© OpenStreetMap contributors, ODbL 1.0 - https://www.openstreetmap.org/copyright",
        "fetched_at": raw.get("osm3s", {}).get("timestamp_osm_base") or dt.datetime.now(dt.timezone.utc).isoformat(),
        "venues": venues,
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    n_courts = sum(len(v["courts"]) for v in venues)
    print(f"OSM elements: {n_centres} named sports centres, {n_pitches} pitches")
    print(f"wrote {args.out}: {len(venues)} venues, {n_courts} courts")
    by_sport = {}
    for v in venues:
        for c in v["courts"]:
            by_sport[c["sport"]] = by_sport.get(c["sport"], 0) + 1
    print("courts per sport:", ", ".join(f"{k} {n}" for k, n in sorted(by_sport.items())))


if __name__ == "__main__":
    main()
