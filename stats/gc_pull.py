# GoatCounter pull (owner, 2026-10-07): full export of individual pageviews/events via the API, for the weekly report.
#   reports/data/goatcounter/hits.csv     page visits (site madeira-levadinho; holds the interactions too until 2026-10-07)
#   reports/data/goatcounter/events.csv   interactions from engage.js (site madeira-levadinho-events, since 2026-10-07)
#   Each file: every hit since the start (path, event, browser, system, session, referrer,
#                                       screen size, location, first visit, date UTC). Cookie-free data (GoatCounter
#                                       keeps no IP/user agent; "Session" is a random id valid for 8 h).
# Token: ~/.config/levadinho/goatcounter-token (never in the repo). Free; rate limit 4 req/s.
# Exports: ONE per hour per IP address, across both sites, and a refused request uses the hour too. So the two sites
# are pulled an hour apart: the script waits for the limit (run it in the background, ~1 h). "format" is required.
#   python3 stats/gc_pull.py            both sites (waits between them)
#   python3 stats/gc_pull.py events     one site (hits | events)
import gzip, io, json, os, re, sys, time, urllib.error, urllib.request

SITES = {"hits": "https://madeira-levadinho.goatcounter.com/api/v0",
         "events": "https://madeira-levadinho-events.goatcounter.com/api/v0"}
TOKEN = open(os.path.expanduser("~/.config/levadinho/goatcounter-token")).read().strip()
OUT = os.path.join((os.environ.get("LEVADINHO_DATA") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")), "stats", "goatcounter")


def api(site, method, path, body=None, raw=False):
    req = urllib.request.Request(site + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = r.read()
    return data if raw else json.loads(data or b"{}")


def start_export(name, site, wait=True):
    while True:
        try:
            return api(site, "POST", "/export", {"format": "csv"})
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace")
            if not wait:  # stats.py: use the file we have rather than sit out the hour
                print(f"goatcounter {name}: export not available now ({e.code})", file=sys.stderr)
                return None
            m = re.search(r"try again in (?:(\d+)h)?(?:(\d+)m)?([\d.]+)s", msg)
            if e.code not in (400, 429) or not m:
                raise SystemExit(f"goatcounter {name}: {e.code} {msg[:200]}")
            wait = int(m[1] or 0) * 3600 + int(m[2] or 0) * 60 + float(m[3]) + 30
            print(f"goatcounter {name}: export limit, waiting {wait / 60:.0f} min", flush=True)
            time.sleep(wait)


def pull(name, site, wait=True):
    job = start_export(name, site, wait)
    if job is None:
        return False
    eid = job["id"]
    for _ in range(60):
        st = api(site, "GET", f"/export/{eid}")
        if st.get("finished_at"):
            break
        time.sleep(3)
    else:
        sys.exit(f"{name}: export did not finish in 3 minutes")
    data = api(site, "GET", f"/export/{eid}/download", raw=True)
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    open(os.path.join(OUT, f"{name}.csv"), "wb").write(data)
    print(f"goatcounter {name}: {data.count(10) - 1} row(s) -> {OUT}/{name}.csv", file=sys.stderr if not wait else sys.stdout)
    return True


def main():
    os.makedirs(OUT, exist_ok=True)
    names = sys.argv[1:] or list(SITES)
    for name in names:
        pull(name, SITES[name])


if __name__ == "__main__":
    main()
