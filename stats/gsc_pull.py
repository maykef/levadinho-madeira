# Search Console pull (owner, 2026-10-03): writes the same CSVs as the web exports, so nobody exports by hand.
#   google_search_console/<date>_last7d/, <date>_last28d/   daily data (what build_daily.py reads)
#   google_search_console/last24h/<date>_all/               hourly data, last 24 h (near real time)
# Auth: service account gsc-reader@levadinho-gsc.iam.gserviceaccount.com (Restricted user on the property),
# key at ~/.config/levadinho/gsc-key.json (never in the repo: GitHub Pages would publish it). Free, no credits.
import base64, csv, datetime as dt, json, os, sys, time, urllib.parse, urllib.request
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

KEYFILE = os.path.expanduser("~/.config/levadinho/gsc-key.json")
SITE = "sc-domain:levadinho-madeira.com"
R = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GSC = os.path.join((os.environ.get("LEVADINHO_DATA") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")), "stats", "gsc")
D = sys.argv[1] if len(sys.argv) > 1 else time.strftime("%F")


def token():
    k = json.load(open(KEYFILE))
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=")
    now = int(time.time())
    head = b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claim = b64(json.dumps({"iss": k["client_email"], "scope": "https://www.googleapis.com/auth/webmasters.readonly",
                            "aud": k["token_uri"], "iat": now, "exp": now + 3600}).encode())
    pkey = serialization.load_pem_private_key(k["private_key"].encode(), password=None)
    sig = b64(pkey.sign(head + b"." + claim, padding.PKCS1v15(), hashes.SHA256()))
    body = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                   "assertion": (head + b"." + claim + b"." + sig).decode()}).encode()
    return json.load(urllib.request.urlopen(k["token_uri"], body, timeout=30))["access_token"]


TOK = None
def query(body):
    url = f"https://searchconsole.googleapis.com/webmasters/v3/sites/{urllib.parse.quote(SITE, safe='')}/searchAnalytics/query"
    req = urllib.request.Request(url, json.dumps(body).encode(),
                                 {"Authorization": f"Bearer {TOK}", "Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=60)).get("rows", [])


def write(folder, name, first_col, rows, fmt=lambda k: k):
    with open(f"{folder}/{name}.csv", "w", newline="") as f:
        w = csv.writer(f); w.writerow([first_col, "Clicks", "Impressions", "CTR", "Position"])
        for r in rows:
            w.writerow([fmt(r["keys"][0]), int(r["clicks"]), int(r["impressions"]),
                        f"{r['ctr'] * 100:.2f}".rstrip("0").rstrip(".") + "%", round(r["position"], 2)])


def pull(folder, start, end, label, state, chart_dim, chart_col):
    os.makedirs(folder, exist_ok=True)
    base = {"startDate": start, "endDate": end, "dataState": state, "rowLimit": 1000}
    chart = sorted(query({**base, "dimensions": [chart_dim]}), key=lambda r: r["keys"][0])
    if chart_dim == "hour":  # 24 hourly slots like the web view, which ends about 5 h before now (its
        # "last update"); checked against the web view on 2026-10-03 (92 impressions both)
        last = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0) - dt.timedelta(hours=5)
        chart = [r for r in chart if last - dt.timedelta(hours=23) <= dt.datetime.fromisoformat(r["keys"][0]) <= last]
    write(folder, "Chart", chart_col, chart)
    for dim, name, col, fmt in [("query", "Queries", "Top queries", str), ("page", "Pages", "Top pages", str),
                                ("country", "Countries", "Country", str.upper), ("device", "Devices", "Device", str.title)]:
        # breakdowns are daily-grained even in the 24 h folder (hourly state only works with the hour dimension)
        rows = sorted(query({**base, "dataState": "all", "dimensions": [dim]}), key=lambda r: -r["impressions"])
        write(folder, name, col, rows, fmt)
    with open(f"{folder}/Filters.csv", "w") as f:
        f.write(f"Filter,Value\nSearch type,Web\nDate,{label}\nSource,Search Console API ({start} to {end})\n")
    print(f"gsc {os.path.basename(folder)}: {start} → {end} ok", flush=True)


if __name__ == "__main__":
    TOK = token()
    today = dt.date.fromisoformat(D)
    end = today - dt.timedelta(days=1)
    for n in (7, 28):
        pull(f"{GSC}/{D}_last{n}d", str(end - dt.timedelta(days=n - 1)), str(end), f"Last {n} days", "all", "date", "Date")
    # hourly, last 24 h (Search Console keeps hourly data for the last few days only; times are Pacific)
    pull(f"{GSC}/last24h/{D}_all", str(today - dt.timedelta(days=1)), str(today), "Last 24 hours",
         "hourly_all", "hour", "Time")
