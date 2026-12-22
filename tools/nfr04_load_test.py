"""NFR-04 (b) load test: 20 concurrent users on the match search page and the
match page; the 95th percentile of the server response time must be <= 300 ms.

Standard library only (no Locust needed). Start the app first, then in a
second terminal:

    python tools/nfr04_load_test.py                      # 20 users x 25 requests (after 2 warm-up requests each)
    python tools/nfr04_load_test.py --users 20 --requests 50 --url http://127.0.0.1:5000

Each virtual user opens the open match finder (/matches/find, the first page
and the "Next 20" page) and match pages (/matches/<id>) as a guest - both
pages are public (FR-12). The server time is read from the Server-Timing
header that app/venues.py adds to every response (request received -> HTML
ready); the client time (incl. network) is printed next to it. Before the
measured run every user sends a few warm-up requests that are not counted,
so the first database connections of a freshly started app (the pool opens
them on demand) do not distort the result; the test measures steady use.
"""
import argparse
import random
import re
import statistics
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

LIMIT_MS = 300


def fetch(url):
    started = time.perf_counter()
    with urllib.request.urlopen(url, timeout=30) as resp:
        body = resp.read().decode("utf-8", "replace")
        timing = resp.headers.get("Server-Timing", "")
        status = resp.status
    client_ms = (time.perf_counter() - started) * 1000
    m = re.search(r"dur=([\d.]+)", timing)
    return status, body, (float(m.group(1)) if m else None), client_ms


def p95(values):
    values = sorted(values)
    return values[max(0, int(round(0.95 * len(values))) - 1)]


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default="http://127.0.0.1:5000")
    ap.add_argument("--users", type=int, default=20)
    ap.add_argument("--requests", type=int, default=25, help="requests per user")
    ap.add_argument("--warmup", type=int, default=2, help="uncounted warm-up requests per user")
    args = ap.parse_args()
    base = args.url.rstrip("/")

    # warm-up: collect match ids and the "Next 20" link of the finder
    status, page, _, _ = fetch(base + "/matches/find")
    if status != 200:
        sys.exit(f"/matches/find answered {status}; is the app running at {base}?")
    ids = sorted(set(re.findall(r'href="/matches/(\d+)"', page)))
    nxt = re.search(r'href="(/matches/find\?[^"]*after[^"]*)"', page)
    finder_urls = [base + "/matches/find"] + ([base + nxt.group(1).replace("&amp;", "&")] if nxt else [])
    if not ids:
        sys.exit("No upcoming match found on /matches/find - rebuild the database with the seed first.")

    def user(n):
        rnd = random.Random(n)
        out = []
        for i in range(args.requests):
            if i % 2 == 0:
                kind, url = "match search", rnd.choice(finder_urls)
            else:
                kind, url = "match page", f"{base}/matches/{rnd.choice(ids)}"
            try:
                status, _, server_ms, client_ms = fetch(url)
            except Exception as err:          # counted as a failed request
                out.append((kind, None, None, str(err)))
                continue
            out.append((kind, server_ms, client_ms, None if status == 200 else f"HTTP {status}"))
        return out

    def warm(n):
        for i in range(args.warmup):
            try:
                fetch(finder_urls[0] if i % 2 == 0 else f"{base}/matches/{ids[(n + i) % len(ids)]}")
            except Exception:
                pass

    print(f"NFR-04 load test: {args.users} concurrent users x {args.requests} requests on {base}")
    if args.warmup:
        with ThreadPoolExecutor(max_workers=args.users) as pool:
            list(pool.map(warm, range(args.users)))
        print(f"warm-up: {args.users * args.warmup} requests (not counted)")
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.users) as pool:
        results = [r for rows in pool.map(user, range(args.users)) for r in rows]
    wall = time.perf_counter() - started

    errors = [r for r in results if r[3]]
    ok = [r for r in results if not r[3] and r[1] is not None]
    print(f"{len(results)} requests in {wall:.1f} s ({len(results) / wall:.0f} req/s), {len(errors)} failed\n")
    print(f"{'page':<14}{'requests':>9}{'server p50':>12}{'server p95':>12}{'server max':>12}{'client p95':>12}")
    passed = not errors
    for kind in ("match search", "match page"):
        rows = [r for r in ok if r[0] == kind]
        if not rows:
            continue
        server = [r[1] for r in rows]
        client = [r[2] for r in rows]
        print(f"{kind:<14}{len(rows):>9}{statistics.median(server):>10.1f}ms{p95(server):>10.1f}ms"
              f"{max(server):>10.1f}ms{p95(client):>10.1f}ms")
        passed &= p95(server) <= LIMIT_MS
    for e in errors[:5]:
        print("failed:", e[0], e[3])
    print(f"\nNFR-04 (b) server p95 <= {LIMIT_MS} ms: {'PASS' if passed else 'FAIL'}")
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
