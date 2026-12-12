"""Arrivals into Madeira: cruise calls (APRAM, the port authority) and aircraft around the airport (adsb.lol + adsbdb).
Writes to $LEVADINHO_DATA/cruise/ (data/cruise/):
  cruise_calls.json      every ship call listed by APRAM: "movimento-navios" (next weeks, with origin/destination)
                         and "reserva-cais" (berth bookings, filtered from today to +4 years: they ran to Dec 2028),
                         Funchal / Caniçal / Porto Santo. Bookings change rarely: re-run now and then, not daily.
  aircraft.jsonl         one line per aircraft per snapshot within 120 nm of the airport, with the route when known
  routes_cache.json      callsign -> route (adsbdb), so each callsign is looked up once a day
The airport's own flight board (aeroportomadeira.pt) is behind hCaptcha: not used.
    python3 grab.py ships | air | all
"""
import datetime as dt, html, json, os, re, sys, time, urllib.request

D = os.path.join(os.environ.get("LEVADINHO_DATA") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data"), "cruise")
UA = {"User-Agent": "Mozilla/5.0 (compatible; LevadinhoResearch/1.0; +https://levadinho-madeira.com)"}
PORTS = {"ptfnc": "Funchal", "ptcnl": "Caniçal", "ptpxo": "Porto Santo"}
LPMA = (32.6979, -16.7745)


def get(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read().decode("utf-8", "replace")


def lines(page):
    s = re.sub(r"(?s)<script.*?</script>|<style.*?</style>", "", page)
    return [l.strip() for l in html.unescape(re.sub(r"<[^>]+>", "\n", s)).split("\n") if l.strip()]


def when(s):  # "08/10/2026 07:00" (Lisbon/Madeira local time) -> ISO
    return dt.datetime.strptime(s, "%d/%m/%Y %H:%M").strftime("%Y-%m-%dT%H:%M") if s else None


def movimento(port):
    page = get(f"https://apram.pt/movimento-navios?port={port}")
    imo = re.findall(r"https://apram\.pt/storage/\d+/(\d{7})\.(?:jpg|png)", page)
    L = lines(page)
    L = L[next(i for i, l in enumerate(L) if l.startswith("Todos os dados")) + 1:]
    out, cur = [], None
    for i, l in enumerate(L):
        if i + 1 < len(L) and L[i + 1] == "Porto de Escala":
            cur = {"ship": l}
            out.append(cur)
        elif cur is not None and i + 1 < len(L) and l in ("Porto de Escala", "Agente", "Chegada", "Porto de Origem",
                                                          "Partida", "Porto de Destino"):
            cur[l] = L[i + 1]
    return [{"port": PORTS[port], "ship": c["ship"], "berth": c.get("Porto de Escala"), "agent": c.get("Agente"),
             "arrival": when(c.get("Chegada")), "departure": when(c.get("Partida")),
             "from": c.get("Porto de Origem"), "to": c.get("Porto de Destino"),
             "imo_photo": imo[n] if n < len(imo) else None, "source": "movimento-navios"} for n, c in enumerate(out)]


def reservas(port):
    """Berth bookings: rows 'DD | SHIP | arrival | departure | [port |] agent' under month headings."""
    # The unfiltered page shows ~2 months; berths.js (headless Chrome) sets the page's own date filter instead.
    # Bookings run years ahead (to Dec 2028 when checked), so ask for today + 4 years.
    import subprocess, tempfile
    today = dt.date.today()
    with tempfile.NamedTemporaryFile(suffix=".html") as tmp:
        subprocess.run(["node", os.path.join(os.path.dirname(os.path.abspath(__file__)), "berths.js"),
                        f"https://apram.pt/reserva-cais?port={port}", today.isoformat(),
                        today.replace(year=today.year + 4).isoformat(), tmp.name],
                       check=True, timeout=180, capture_output=True,
                       env={**os.environ, "NODE_PATH": os.environ.get("NODE_PATH", "/opt/node/node_modules")})
        L = lines(open(tmp.name, encoding="utf-8").read())
    out, i = [], 0
    while i < len(L) - 3:
        if re.fullmatch(r"\d{2}", L[i]) and re.fullmatch(r"\d{2}/\d{2}/\d{4} \d{2}:\d{2}", L[i + 2]) \
                and re.fullmatch(r"\d{2}/\d{2}/\d{4} \d{2}:\d{2}", L[i + 3]):
            # Usually just the agent; a few rows carry one port before it, and the page doesn't say whether it is
            # the origin or the destination, so it is kept as "other_port".
            agent_like = lambda x: bool(re.search(r"Lda|S\.A\.|Ltd", x))
            k = i + 4
            ports = []
            while k < i + 6 and not agent_like(L[k]):
                ports.append(L[k]); k += 1
            two = len(ports) == 2
            out.append({"port": PORTS[port], "ship": L[i + 1], "arrival": when(L[i + 2]), "departure": when(L[i + 3]),
                        "agent": L[k], "other_port": ports[0] if len(ports) == 1 else None,
                        "from": ports[0] if two else None, "to": ports[1] if two else None, "source": "reserva-cais"})
            i = k + 1
        else:
            i += 1
    return out


def ships():
    calls = []
    for p in PORTS:
        calls += movimento(p) + reservas(p)
        time.sleep(2)
    # one row per (port, ship, arrival day): the two pages sometimes differ by a few hours for the same call;
    # movimento-navios wins (it is the more current one and has origin/destination and the IMO photo id)
    seen = {}
    for c in calls:
        k = (c["port"], c["ship"], (c["arrival"] or "")[:10])
        if k not in seen or c["source"] == "movimento-navios":
            seen[k] = c
    rows = sorted(seen.values(), key=lambda c: (c["arrival"] or "", c["port"]))
    json.dump({"fetched": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "calls": rows},
              open(os.path.join(D, "cruise_calls.json"), "w"), ensure_ascii=False, indent=1)
    print(f"ships: {len(rows)} calls ({sum(c['source'] == 'movimento-navios' for c in rows)} with origin/destination)")


def air():
    snap = json.loads(get(f"https://api.adsb.lol/v2/lat/{LPMA[0]}/lon/{LPMA[1]}/dist/120"))
    cache_f = os.path.join(D, "routes_cache.json")
    cache = json.load(open(cache_f)) if os.path.exists(cache_f) else {}
    today = dt.date.today().isoformat()
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    with open(os.path.join(D, "aircraft.jsonl"), "a") as f:
        for a in snap.get("ac", []):
            cs = (a.get("flight") or "").strip()
            if cs and cache.get(cs, {}).get("day") != today:
                try:
                    r = json.loads(get(f"https://api.adsbdb.com/v0/callsign/{cs}"))["response"]["flightroute"]
                    cache[cs] = {"day": today, "airline": r["airline"]["name"], "from": r["origin"]["iata_code"],
                                 "from_country": r["origin"]["country_iso_name"], "to": r["destination"]["iata_code"],
                                 "to_country": r["destination"]["country_iso_name"]}
                except Exception:
                    cache[cs] = {"day": today}
                time.sleep(1)
            f.write(json.dumps({"at": now, "callsign": cs, "reg": a.get("r"), "type": a.get("t"),
                                "alt_ft": a.get("alt_baro"), "lat": a.get("lat"), "lon": a.get("lon"),
                                "gs_kt": a.get("gs"), "route": {k: v for k, v in cache.get(cs, {}).items() if k != "day"}}) + "\n")
    json.dump(cache, open(cache_f, "w"), indent=0)
    print(f"air: {len(snap.get('ac', []))} aircraft within 120 nm")


if __name__ == "__main__":
    os.makedirs(D, exist_ok=True)
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    if what in ("ships", "all"):
        ships()
    if what in ("air", "all"):
        air()
