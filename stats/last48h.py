# Last 48 hours, hour by hour, Madeira time (owner, 2026-10-15): Search Console impressions / clicks / CTR / position,
# GoatCounter visits, bot conversations (messages in + visitor country). Prints a pipe table.
#   python3 stats/last48h.py [hours]
# GSC hourly data reaches ~5–17 h before now and a day's clicks fill in late (14 Oct showed 0 clicks in the morning,
# 7 by the evening). GoatCounter comes from the stats API (/stats/total, hourly in the site's timezone Europe/London =
# Madeira time), which is NOT limited like the export (one per hour).
import datetime as dt, json, os, subprocess, sys, urllib.request
from zoneinfo import ZoneInfo
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gsc_pull as g

H = int(sys.argv[1]) if len(sys.argv) > 1 else 48
M = ZoneInfo("Atlantic/Madeira")
now = dt.datetime.now(M).replace(minute=0, second=0, microsecond=0)
start = now - dt.timedelta(hours=H - 1)
key = lambda t: t.strftime("%Y-%m-%d %H")

g.TOK = g.token()
gsc = {key(dt.datetime.fromisoformat(r["keys"][0]).astimezone(M)): r for r in g.query(
    {"startDate": str(start.date() - dt.timedelta(days=1)), "endDate": str(now.date()), "dataState": "hourly_all",
     "dimensions": ["hour"], "rowLimit": 1000})}

tok = open(os.path.expanduser("~/.config/levadinho/goatcounter-token")).read().strip()
req = urllib.request.Request("https://madeira-levadinho.goatcounter.com/api/v0/stats/total"
                             f"?start={start.date() - dt.timedelta(days=1)}T00:00:00Z"
                             f"&end={dt.datetime.now(dt.timezone.utc):%FT%TZ}", headers={"Authorization": f"Bearer {tok}"})
gc = {f"{s['day']} {h:02d}": v for s in json.load(urllib.request.urlopen(req, timeout=30))["stats"]
      for h, v in enumerate(s["hourly"])}

sql = ("select to_char(date_trunc('hour', t.occurred_at at time zone 'Atlantic/Madeira'), 'YYYY-MM-DD HH24'), "
       "count(*) filter (where direction = 'in'), string_agg(distinct coalesce(v.country, '?'), ' ') "
       f"from conversation_turn t left join visitor v using (visitor_id) where t.occurred_at > now() - interval '{H + 1} hours' "
       "group by 1")
out = subprocess.run(["docker", "exec", "levadinho-db", "sh", "-c",
                      f'psql -U ${{POSTGRES_USER:-postgres}} -d ${{POSTGRES_DB:-postgres}} -At -F"|" -c "{sql}"'],
                     capture_output=True, text=True, check=True).stdout
conv = {l.split("|")[0]: l.split("|")[1:] for l in out.splitlines() if l}

print("Madeira time|Impr|Clicks|CTR|Pos|GC visits|Bot msgs in (country)")
ti = tc = tv = tm = 0
for i in range(H):
    t = start + dt.timedelta(hours=i); k = key(t); r = gsc.get(k); v = gc.get(k, 0); c = conv.get(k)
    if r: ti += int(r["impressions"]); tc += int(r["clicks"])
    tv += v; tm += int(c[0]) if c else 0
    print(f"{t:%a %d %H}h", int(r["impressions"]) if r else "", int(r["clicks"]) if r else "",
          f"{100 * r['clicks'] / r['impressions']:.1f}%" if r and r["impressions"] else "",
          f"{r['position']:.1f}" if r else "", v, f"{c[0]} ({c[1]})" if c else "", sep="|")
print(f"TOTAL|{ti}|{tc}|{100 * tc / ti:.1f}%||{tv}|{tm}" if ti else f"TOTAL|0|0|||{tv}|{tm}")
print(f"(GSC hourly data up to {max(gsc) if gsc else 'none'}h; now {dt.datetime.now(M):%a %d %H:%M})")
