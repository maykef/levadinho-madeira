# The owner's standard stats report (owner, 2026-10-15): one row per day from 1 Oct to the moment of the question
# (Search Console impressions / clicks / CTR / rank + GoatCounter visits), a TOTAL row, then an averages table
# (all days, and complete days only). CTR and rank are Search Console's own values (per day, and a no-dimension
# query for each period), never computed here.
# GSC days are Pacific time, GoatCounter days Madeira time; today's row is partial.
# Owner, 2026-11-04: GoatCounter counts one visit per page per session, so one person browsing inflates visits. Added:
# Sessions and Devices (estimate: same country + system + browser + screen) from the export (reports/data/goatcounter/
# hits.csv, refreshed here when over 65 min old; exports are limited to 1 per hour), Conversations (a visitor's first
# bot turn, as reports/full_stats/run.sh) and Conversion = conversations / sessions, with the old / visits next to it.
#   python3 stats/stats.py [start YYYY-MM-DD]
import collections, csv, datetime as dt, json, os, re, subprocess, sys, time, urllib.request
from zoneinfo import ZoneInfo
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gsc_pull as g
import gc_pull

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HITS = os.path.join(gc_pull.OUT, "hits.csv")

M = ZoneInfo("Atlantic/Madeira")
now = dt.datetime.now(M)
start = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date(2026, 10, 1)
days = [start + dt.timedelta(d) for d in range((now.date() - start).days + 1)]

g.TOK = g.token()
gsc = {r["keys"][0]: r for r in g.query({"startDate": str(start), "endDate": str(now.date()), "dataState": "all",
                                         "dimensions": ["date"], "rowLimit": 1000})}
tok = open(os.path.expanduser("~/.config/levadinho/goatcounter-token")).read().strip()
# Page visits only: until 2026-10-07 the engage.js events were counted on this site too (60 on 4-7 Oct), and
# /stats/total includes them, so sum the non-event paths of /stats/hits instead.
gc, ex = {}, []
while True:
    req = urllib.request.Request("https://madeira-levadinho.goatcounter.com/api/v0/stats/hits"
                                 f"?start={start}T00:00:00Z&end={now.date()}T23:59:59Z&limit=100"
                                 + (f"&exclude_paths={','.join(ex)}" if ex else ""),
                                 headers={"Authorization": f"Bearer {tok}"})
    h = json.load(urllib.request.urlopen(req, timeout=30))
    for p in h["hits"]:
        ex.append(str(p["path_id"]))
        for s in p["stats"] if not p["event"] else []:
            gc[s["day"]] = gc.get(s["day"], 0) + s["daily"]
    if not h["more"]:
        break

# The owner's own sessions (owner, 2026-11-08: "this is me, delete these views"). GoatCounter can't delete single views
# (its API has no delete; the site's purge removes a whole path for all time), so they come off here: their first visits
# from the daily visit counts, the sessions from Sessions / Devices.
OWNER = os.path.join(gc_pull.OUT, "owner_sessions.txt")
OWN_VISITS = {}
OWN = {l.strip() for l in open(OWNER) if l.strip() and not l.startswith("#")} if os.path.exists(OWNER) else set()


def export_days():
    """{day: (sessions, devices)} from GoatCounter's export; refreshed first when it is over 65 minutes old."""
    if not os.path.exists(HITS) or time.time() - os.path.getmtime(HITS) > 65 * 60:
        try:
            gc_pull.pull("hits", gc_pull.SITES["hits"], wait=False)
        except (Exception, SystemExit) as e:
            print(f"goatcounter export failed: {e}", file=sys.stderr)
    ses, dev = collections.defaultdict(set), collections.defaultdict(set)
    try:
        for r in csv.DictReader(open(HITS, encoding="utf-8")):
            if r["Event"] != "0" or r["FirstVisit"] != "1" or r["Bot"] != "0":
                continue
            d = str(dt.datetime.fromisoformat(r["Date"].replace("Z", "+00:00")).astimezone(M).date())
            if r["Session"] in OWN:
                OWN_VISITS[d] = OWN_VISITS.get(d, 0) + 1
                continue
            ses[d].add(r["Session"])
            dev[d].add((r["Location"], r["System"], r["Browser"], r["Screen size"]))
    except OSError:
        pass
    return {d: (len(ses[d]), len(dev[d])) for d in ses}


def conversations():
    """{day: new conversations}, Madeira time; d4ac3d = meeting attendee, excluded (owner, 19 Oct)."""
    env = open(os.path.join(ROOT, "bot", ".env")).read()
    url = re.search(r"^DB_URL=(.*)$", env, re.M)
    sql = ("WITH v AS (SELECT visitor_id, min(occurred_at) f FROM conversation_turn GROUP BY 1) "
           "SELECT (f AT TIME ZONE 'Atlantic/Madeira')::date, count(*) FROM v WHERE visitor_id NOT LIKE 'd4ac3d%' GROUP BY 1")
    try:
        out = subprocess.run(["psql", url[1].strip(), "-At", "-F|", "-c", sql], capture_output=True, text=True, timeout=30, check=True).stdout
        return {l.split("|")[0]: int(l.split("|")[1]) for l in out.splitlines()}
    except Exception as e:
        print(f"conversations unavailable: {e}", file=sys.stderr)
        return None


ex_days, conv = export_days(), conversations()
for _d, _n in OWN_VISITS.items():   # the owner's own first visits off GoatCounter's daily counts
    gc[_d] = max(0, gc.get(_d, 0) - _n)
export_age = time.time() - os.path.getmtime(HITS) if os.path.exists(HITS) else 1e9
TODAY = str(now.date())


def extra(ks, visits):
    """Sessions | Devices | Conversations | Conversion | old conversion, for these days. Sessions come from the export, so
    a day it doesn't cover shows –, and so does today when the export is stale (conversions would look too high)."""
    covered = [k for k in ks if k in ex_days and (k != TODAY or export_age <= 70 * 60)]
    n, d = sum(ex_days[k][0] for k in covered), sum(ex_days[k][1] for k in covered)
    if conv is None:
        c, cc = None, None
    else:
        c, cc = sum(conv.get(k, 0) for k in ks), sum(conv.get(k, 0) for k in covered)
    return n if covered else None, d if covered else None, c, (100 * cc / n if covered and n and cc is not None else None), \
        (100 * c / visits if c is not None and visits else None)


def cells(n, d, c, p, old, per=1):
    v = lambda x, f: "–" if x is None else f(x)
    fmt = (lambda x: f"{x:,}") if per == 1 else (lambda x: f"{x / per:.1f}")
    return " | ".join([v(n, fmt), v(d, fmt), v(c, fmt), v(p, lambda x: f"{x:.1f}%"), v(old, lambda x: f"{x:.1f}%")])


HEAD = "GoatCounter visits | Sessions | Devices | Conversations | Conversion | Old (÷ visits) |"
RULE = "|---|---|---|---|---|---|---|---|---|---|---|"


def row(k):
    r = gsc.get(k, {"impressions": 0, "clicks": 0, "ctr": 0, "position": 0})
    return int(r["impressions"]), int(r["clicks"]), r["ctr"], r["position"], gc.get(k, 0)

def agg(ks):  # GSC's own totals, CTR and position for the period
    r = (g.query({"startDate": str(ks[0]), "endDate": str(ks[-1]), "dataState": "all"}) or
         [{"impressions": 0, "clicks": 0, "ctr": 0, "position": 0}])[0]
    return int(r["impressions"]), int(r["clicks"]), r["ctr"], r["position"], sum(gc.get(str(k), 0) for k in ks)

print(f"| Date | Impressions | Clicks | CTR | Rank | {HEAD}\n{RULE}")
for d in days:
    i, c, ctr, p, v = row(str(d))
    print(f"| {d:%a %-d}{'*' if d == now.date() else ''} | {i:,} | {c} | {100 * ctr:.1f}% | "
          f"{p:.1f} | {v} | {cells(*extra([str(d)], v))} |")
i, c, ctr, p, v = agg(days)
print(f"| **Total** | **{i:,}** | **{c}** | **{100 * ctr:.1f}%** | **{p:.1f}** | **{v:,}** | {cells(*extra([str(x) for x in days], v))} |")
print(f"\n(*partial day, up to {now:%H:%M} Madeira time. Sessions and devices from the export of "
      f"{dt.datetime.fromtimestamp(os.path.getmtime(HITS), M):%-d %b %H:%M}; devices are an estimate. Conversion = conversations ÷ sessions.)\n")
print("| Period | Impressions/day | Clicks/day | CTR | Rank | GoatCounter visits/day | Sessions/day | Devices/day | Conversations/day | Conversion | Old (÷ visits) |\n" + RULE)
for label, ks in ((f"{start:%-d %b}–{now:%-d %b}", days), (f"{start:%-d %b}–{days[-2]:%-d %b} (complete days)", days[:-1])):
    if not ks: continue
    i, c, ctr, p, v = agg(ks); n = len(ks)
    print(f"| {label} | {i / n:,.0f} | {c / n:.1f} | {100 * ctr:.1f}% | {p:.1f} | {v / n:.1f} | {cells(*extra([str(x) for x in ks], v), per=n)} |")
