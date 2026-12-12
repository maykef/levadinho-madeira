#!/usr/bin/env python3
"""Fill the knowledge store (schema kb in levadinho-db) from what the site and the bot already hold.

  python3 backend/load.py init     apply backend/schema.sql (idempotent)
  python3 backend/load.py all      every loader (static facts + daily data)
  python3 backend/load.py daily    status, weather, history, forecasts (the daily updater's part)
  python3 backend/load.py <name>…  single loaders: sources trails status history fees facts transport bus docs forecast

Each loader replaces its own rows in one transaction, so a failed run leaves the previous data in place.
Sources: status.json, trail_extras.json, history/status-daily.jsonl, bot/trail_facts.json, bot/pr1_facts.md,
bot/transport_facts.md, scripts/gen_bus*.py, the site's pages (5 languages), reports/camtest/forecasts/ and
backend/seed.py. DB_URL comes from the environment or bot/.env.
"""
import datetime
import glob
import html
import json
import os
import re
import sys
import urllib.request
import zoneinfo

import psycopg
from psycopg.types.json import Jsonb

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE, os.path.join(ROOT, "scripts"), os.path.join(ROOT, "bot")]
import seed  # noqa: E402

SITE = "https://levadinho-madeira.com"
LANGS = ["en", "pt", "fr", "de", "pl"]
TS_CFG = {"en": "english", "pt": "portuguese", "fr": "french", "de": "german", "pl": "simple"}
MADEIRA = zoneinfo.ZoneInfo("Atlantic/Madeira")
NOW = datetime.datetime.now(datetime.UTC)


def db_url():
    if os.environ.get("DB_URL"):
        return os.environ["DB_URL"]
    for line in open(os.path.join(ROOT, "bot", ".env"), encoding="utf-8"):
        if line.startswith("DB_URL="):
            return line.split("=", 1)[1].strip()
    sys.exit("DB_URL not set and not in bot/.env")


def rj(path):
    return json.load(open(os.path.join(ROOT, path), encoding="utf-8"))


def live(path):
    """A file the daily GitHub Action publishes (status.json, history): the live site's copy, else the local one
    (this checkout is not pulled automatically)."""
    try:
        with urllib.request.urlopen(f"{SITE}/{path}", timeout=20) as r:
            return r.read().decode("utf-8")
    except OSError as e:
        print(f"  {path}: live site unreachable ({e}), using the local copy", file=sys.stderr)
        return open(os.path.join(ROOT, path), encoding="utf-8").read()


def mtime(path):
    return datetime.datetime.fromtimestamp(os.path.getmtime(os.path.join(ROOT, path)), datetime.UTC)


def num(s):
    m = re.search(r"\d+(?:[.,]\d+)?", s or "")
    return float(m.group().replace(",", ".")) if m else None


# ---------------------------------------------------------------- loaders: each returns (rows, detail)
def load_sources(cur):
    cur.executemany("""INSERT INTO kb.source (id, name, publisher, url, licence, kind) VALUES (%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, publisher=EXCLUDED.publisher, url=EXCLUDED.url,
                       licence=EXCLUDED.licence, kind=EXCLUDED.kind""", seed.SOURCES)
    return len(seed.SOURCES), "backend/seed.py"


def load_trails(cur):
    facts = rj("bot/trail_facts.json")
    extras = rj("trail_extras.json")
    status = {t["code"]: t for t in rj("status.json")["trails"]}
    checked = datetime.datetime.fromisoformat(facts["generated"]).replace(tzinfo=MADEIRA)
    rows = []
    for t in facts["trails"]:
        e = extras.get(t["code"]) or {}
        s = status.get(t["code"], {})
        fee = s.get("fee") if s else t.get("fee_eur")
        torch = {"yes": True, "no": False}.get(e.get("torch"))
        rows.append((t["code"], t["name"], t.get("region") or s.get("region"), t.get("type"), t.get("start"), t.get("end"),
                     num(t.get("distance")), t.get("distance"), t.get("duration"), t.get("difficulty"),
                     int(num(t["alt_min_m"])) if t.get("alt_min_m") else None, int(num(t["alt_max_m"])) if t.get("alt_max_m") else None,
                     float(fee) if fee else None, e.get("tunnels"), torch, e.get("exposure"),
                     Jsonb({k: e[k] for k in ("torch", "tunnel_count", "ifcn_warning", "source", "notes") if e.get(k) is not None}) if e else None,
                     t.get("lon"), t.get("lat"), t.get("page") or (SITE + s.get("page", "/")), t.get("official_url"),
                     "visitmadeira", checked))
    cur.executemany("""INSERT INTO kb.trail (code, name, region, route_type, start_name, end_name, distance_km, distance_txt,
                       duration, difficulty, alt_min_m, alt_max_m, fee_eur, tunnels, torch, exposure, extras, trailhead,
                       page_url, official_url, source_id, checked_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                               ST_SetSRID(ST_MakePoint(%s,%s),4326)::geography,%s,%s,%s,%s)
                       ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name, region=EXCLUDED.region, route_type=EXCLUDED.route_type,
                       start_name=EXCLUDED.start_name, end_name=EXCLUDED.end_name, distance_km=EXCLUDED.distance_km,
                       distance_txt=EXCLUDED.distance_txt, duration=EXCLUDED.duration, difficulty=EXCLUDED.difficulty,
                       alt_min_m=EXCLUDED.alt_min_m, alt_max_m=EXCLUDED.alt_max_m, fee_eur=EXCLUDED.fee_eur, tunnels=EXCLUDED.tunnels,
                       torch=EXCLUDED.torch, exposure=EXCLUDED.exposure, extras=EXCLUDED.extras, trailhead=EXCLUDED.trailhead,
                       page_url=EXCLUDED.page_url, official_url=EXCLUDED.official_url, source_id=EXCLUDED.source_id,
                       checked_at=EXCLUDED.checked_at""", rows)
    return len(rows), "bot/trail_facts.json + trail_extras.json + status.json fees"


def load_status(cur):
    """Today's status per trail + the weather readings, from status.json (the updater's output)."""
    s = json.loads(live("status.json"))
    checked = datetime.datetime.strptime(s["stamp"], "%Y-%m-%d %H:%M").replace(tzinfo=MADEIRA)
    upd = (s.get("source") or {}).get("updated")
    rows = []
    for t in s["trails"]:
        note = t.get("note") or (s.get("note") if t["code"] == "PR1" else None)
        if isinstance(note, str):
            note = {"en": note}
        c = t.get("closure") or {}
        if c.get("state") == "announced" and c.get("text"):   # a dated closure still to come: the bot says it too
            note = {l: ((note or {}).get(l, "") + " " + c["text"].get(l, c["text"].get("en", ""))).strip()
                    for l in set(note or {}) | set(c["text"])}
        rows.append((t["code"], t["status"], Jsonb(note) if note else None, "ifcn_warnings", upd, checked))
    cur.execute("DELETE FROM kb.trail_status")
    cur.executemany("INSERT INTO kb.trail_status VALUES (%s,%s,%s,%s,%s,%s)", rows)
    w = s.get("weather") or {}
    wx = []
    if w.get("ok"):
        wx.append(("summit_station", "Pico do Areeiro (IPMA summit station)", checked, w.get("temp_c"), w.get("wind_kmh"), None,
                   w.get("humidity"), w.get("in_cloud"), "ipma"))
    for r in s.get("regions") or []:
        wx.append((r["key"], r["place"], checked, r.get("temp"), r.get("wind"), r.get("rain"), None, r.get("in_cloud"), "ipma"))
    cur.executemany("""INSERT INTO kb.weather_obs VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (region, observed_at) DO NOTHING""", wx)
    return len(rows) + len(wx), f"status.json {s['stamp']} ({len(rows)} trails, {len(wx)} readings)"


def load_history(cur):
    rows = []
    for line in live("history/status-daily.jsonl").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        rows += [(d["date"], code, st, d.get("source") or "IFCN") for code, st in d["trails"].items()]
    cur.execute("DELETE FROM kb.status_day")
    cur.executemany("INSERT INTO kb.status_day VALUES (%s,%s,%s,%s)", rows)
    return len(rows), "history/status-daily.jsonl"


def load_fees(cur):
    checked = mtime("backend/seed.py")
    cur.execute("DELETE FROM kb.fee")
    cur.executemany("INSERT INTO kb.fee VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    [(i, a, Jsonb(l), ap, Jsonb(c) if c else None, src, checked) for i, a, l, ap, c, src in seed.FEES])
    return len(seed.FEES), "backend/seed.py"


# pr1_facts.md section → (topic, source)
PR1_SECTIONS = {
    "The trail": ("trail", "visitmadeira"),
    "Closures and reopening": ("closures", "ifcn_warnings"),
    "One-way rule": ("one_way", "ifcn_fees_faq"),
    "Getting there and back": ("transport", "horarios_funchal_areeiro"),
    "Fees and booking": ("fees_booking", "portaria_48_2026"),
    "Sold out?": ("sold_out", "levadinho_research"),
    "Refunds and closures": ("refunds", "portaria_48_2026"),
    "Sunrise": ("sunrise", "levadinho_research"),
    "Weather and safety": ("safety", "levadinho_research"),
    "Not confirmed": ("unconfirmed", "levadinho_research"),
}


def md_sections(path):
    """[(heading, [bullet text, …])] for the '## ' sections of a markdown file; sub-bullets and continuation lines
    are joined to their top-level bullet."""
    out, cur = [], None
    for line in open(os.path.join(ROOT, path), encoding="utf-8"):
        line = line.rstrip("\n")
        if line.startswith("## "):
            cur = (line[3:].strip(), [])
            out.append(cur)
        elif cur is None or not line.strip():
            continue
        elif line.startswith("- "):
            cur[1].append(line[2:].strip())
        elif cur[1]:
            cur[1][-1] += " " + line.strip()
        else:
            cur[1].append(line.strip())
    return out


def section_key(heading, table):
    return next((v for k, v in table.items() if heading.startswith(k)), None)


def load_facts(cur):
    import gen_bus
    import gen_bus_hub
    checked_pr1 = mtime("bot/pr1_facts.md")
    rows = []
    for heading, bullets in md_sections("bot/pr1_facts.md"):
        key = section_key(heading, PR1_SECTIONS)
        if not key:
            continue
        topic, src = key
        for n, b in enumerate(bullets, 1):
            # the return from the end of the full walk is its own topic: tools return it with the PR1 rules
            t = "getting_back" if topic == "transport" and "Achada do Teixeira" in b else topic
            rows.append((f"pr1:{topic}:{n}", t, "PR1", Jsonb({"en": re.sub(r"\*\*(.+?)\*\*", r"\1", b)}),
                         topic != "unconfirmed", src, checked_pr1))
    checked_t = mtime("backend/seed.py")
    rows += [(f"transport:{i}", topic, subj, Jsonb({"en": text}), True, src, checked_t)
             for i, topic, subj, text, src in seed.TRANSPORT_FACTS]
    rows += [(f"scope:{i}", topic, subj, Jsonb({"en": text}), True, src, checked_t)
             for i, topic, subj, text, src in seed.FEE_SCOPE_FACTS]
    rows += [(f"guide:{i}", topic, subj, Jsonb(text if isinstance(text, dict) else {"en": text}), True, "levadinho_guide", checked_t)
             for i, topic, subj, text in seed.OWNER_FACTS]  # a dict = the text already in 5 languages
    # the bus sentences each trail page shows ("no bus reaches the plateau", "the only bus of the day"…), 5 languages
    checked_b = mtime("scripts/gen_bus.py")
    for code, d in gen_bus_hub.DATA.items():
        n = 0
        for leg in ("there", "back", "nobus"):
            for item in d.get(leg, []):
                if isinstance(item, dict):
                    continue
                n += 1
                text = {lang: html.unescape(gen_bus.sentence(item, lang)) for lang in LANGS}
                rows.append((f"bus:{code}:{leg}:{n}", "bus", code, Jsonb(text), True, "siga", checked_b))
    cur.execute("DELETE FROM kb.fact")
    cur.executemany("INSERT INTO kb.fact VALUES (%s,%s,%s,%s,%s,%s,%s)", rows)
    unconf = sum(1 for r in rows if not r[4])
    return len(rows), f"pr1_facts.md + seed + bus sentences ({unconf} unconfirmed)"


def load_transport(cur):
    checked = mtime("bot/transport_facts.md")
    rows = []
    for line in open(os.path.join(ROOT, "bot/transport_facts.md"), encoding="utf-8"):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 3 or not cells[1].startswith("+351"):
            continue
        name, phones, trails = cells
        clean = re.sub(r"\s*\(.*?\)", "", name)
        town = re.sub(r"^Táxis\s+", "", clean)
        side = re.search(r"\((\w+) side\)", name)
        ascii_ = clean.lower().translate(str.maketrans("ãçáéíâó", "acaeiao"))
        slug = re.sub(r"[^a-z0-9]+", "_", ascii_).strip("_") + (f"_{side.group(1).lower()}" if side else "")
        rows.append((slug, "taxi", town, clean, [p.strip() for p in phones.split("/")], None,
                     [t.strip() for t in trails.split(",")], "ifcn_panels", checked))
    checked_s = mtime("backend/seed.py")
    rows += [(i, k, town, n, ph, url, None, src, checked_s) for i, k, town, n, ph, url, src in seed.ISLAND_TAXIS]
    if len(rows) < 10:
        raise SystemExit(f"transport: only {len(rows)} rows parsed from transport_facts.md; table format changed?")
    cur.execute("DELETE FROM kb.transport")
    cur.executemany("INSERT INTO kb.transport VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", rows)
    return len(rows), "bot/transport_facts.md taxi table + seed"


SHEET_OPERATOR = {"hf": "Horários do Funchal", "rodoeste": "Rodoeste", "sam": "CAM", "cam": "CAM"}
SHEET_DAYS = {"daily": [("daily", None)], "mon_fri": [("mon_fri", None)], "sat": [("sat", None)],
              "sun_hol": [("sun_hol", None)], "sat_sun": [("sat_sun", None)], "sat_sun_hol": [("sat_sun_hol", None)],
              "mon_fri_school": [("mon_fri", "school term only")],
              "mon_fri_school_period": [("mon_fri", "school term only")],
              "mon_sat": [("mon_fri", None), ("sat", None)]}
_SHEET_TIME = re.compile(r"^(\d{1,2})[:.hH](\d{2})\s*(.*)$")   # "06:00", "06.00" and "06h00" (2 Dec: 100/115/163 print "h" and loaded 0 rows)

# 2 Dec 2026: the sheets print abbreviations ("Ponta Sol", "Rª Brava", "Cª Lobos"), and bus() matches by substring, so
# "Ponta do Sol" missed line 142 and "Ribeira Brava" missed every Rodoeste sheet. Stops are stored under one full name.
_STOP_STRIP = re.compile(r"\s+(ER \d+|\((\d|Partida|Igreja|Salão|2nd column)\)|\(\d\)|[ab]\))\s*$")
_STOP_WORDS = [(r"^Rª ", "Ribeira "), (r"^Qª Grande$", "Quinta Grande"), (r"^Qta\. ", "Quinta "),
               (r"^Estreito (Cª|C\.) ?[Ll]obos$", "Estreito de Câmara de Lobos"), (r"^(Cª|C\.) ?Lobos$", "Câmara de Lobos"),
               (r"^Ponta Sol$", "Ponta do Sol"), (r"^Madalena Mar$", "Madalena do Mar"), (r"^(Paúl|Pául|Paul|Paúl do) ?(do )?Mar$", "Paul do Mar"),
               (r"^Jardim Mar$", "Jardim do Mar"), (r"^Lugar Baixo$", "Lugar de Baixo"), (r"^Ponta Pargo$", "Ponta do Pargo"),
               (r"^Fajã Ovelha$", "Fajã da Ovelha"), (r"^Arco Calheta$", "Arco da Calheta"), (r"^Estreito Calheta$", "Estreito da Calheta"),
               (r"^Estrela Calheta$", "Estrela da Calheta"), (r"^Vila Calheta$", "Vila da Calheta"), (r"^Fajã Calheta$", "Fajã da Calheta"),
               (r"^C\. ?S(\.|[aá]?[uú]de) Calheta$", "Centro de Saúde da Calheta"), (r"^Achadas Cruz$", "Achadas da Cruz"),
               (r"^Santa P\.Moniz$", "Santa (Porto Moniz)"), (r"^Arco (de )?(São|S\.) Jorge$", "Arco de São Jorge"), (r"^F\. Penedo$", "Fajã do Penedo"),
               (r"^Fajã Penedo$", "Fajã do Penedo"), (r"^P\. Delgada$", "Ponta Delgada"), (r"^P\. ?Cruz.*$", "Porto da Cruz"),
               (r"^Serra Água$", "Serra de Água"), (r"^Ribeira Janela$", "Ribeira da Janela"), (r"^S\. Roque do Faial$", "São Roque do Faial"),
               (r"^St\. Cruz$", "Santa Cruz"), (r"^S\.Serra$", "Santo da Serra"), (r"^J\. Serra$", "Jardim da Serra"), (r"^R\.Machico$", "Ribeira de Machico"),
               (r"^Rot\. Ledo$", "Rotunda do Ledo"), (r"^Ach\. Castanheiro$", "Achada do Castanheiro"), (r"^Túnel Encum\.$", "Túnel da Encumeada"),
               (r"^L\. São João$", "Lombada de São João"), (r"^Levada Poiso$", "Levada do Poiso"), (r"^Estreito C\.Lobos$", "Estreito de Câmara de Lobos")]


def stop_name(raw):
    """A printed stop name → the one full name stored in kb.bus_trip (suffixes like 'ER 222', '(1)', '(Partida)' dropped)."""
    s = raw.strip()
    while True:
        t = _STOP_STRIP.sub("", s)
        if t == s:
            break
        s = t
    for pat, rep in _STOP_WORDS:
        s = re.sub(pat, rep, s)
    return s


# 2 Dec 2026: Rodoeste's new line numbers (SIGA line pages, "Nova numeração e denominação das carreiras"). One old line has
# several new numbers by direction and route, so a trip gets one only when its own stops settle it; otherwise new_line stays
# NULL (the bot must not guess: on 2 Dec it called 4/8/142 "new numbers").
_SLOW = {"Campanário", "Quinta Grande", "Câmara de Lobos", "Estreito de Câmara de Lobos"}


def rodoeste_new(line, stops, obs):
    """(line, new_line) for one Rodoeste trip; stops = its timed stops in order, full names."""
    if " / " in line:                       # route field already "6 / 300" (one printed "139 / 353,")
        a, b = line.split(" / ", 1)
        return a.strip(), b.strip(" ,;")
    if line.startswith("146 → 115"):        # 115 sheet: Funchal 16h30 runs as 146 to Ribeira Brava, then 115
        return "115", "370"
    if line in ("380", "381"):              # sheet 80 keyed by the new numbers
        return "80", line
    out, back = stops[0] == "Funchal", stops[-1] == "Funchal"
    fast = "VIA RÁPIDA" in obs.upper() or not (_SLOW & set(stops))
    pick = lambda o, b: o if out else (b if back else None)
    if line == "8":
        return line, pick("328", "329")
    if line == "80":
        return line, pick("380", "381")
    if line == "115":
        return line, pick("370", "371")
    if line in ("100", "150", "163"):
        return line, {"100": "220", "150": "250", "163": "263"}[line]
    if line == "4":
        return line, pick("320" if fast else "322", "321" if fast else "323")
    if line == "107":
        return line, pick("372", "379" if "Madalena do Mar" in stops else "373")
    if line == "146":
        if not (out or back):
            return line, "336" if stops[0] == "Ribeira Brava" else ("337" if stops[-1] == "Ribeira Brava" else None)
        if "Monte" in stops and not fast:
            return line, pick("334", "335")
        return line, pick("326" if fast else "324", "327" if fast else "325")
    if line == "142":
        if "Madalena do Mar" in stops:
            return line, pick("398", "399")
        if "Vila da Calheta" in stops:
            return line, pick("396", "397")
        return line, None                   # 390-395: "via Canhas" vs "via Canhas e Calheta" not settled by the stops
    if line == "6":
        end = stops[-1] if out else (stops[0] if back else None)
        if end == "São Vicente":
            return line, pick("300" if fast else "302", "301" if fast else "303")
        if end == "Arco de São Jorge":
            return line, pick("310" if fast else "304", "311" if fast else "305")
        if end == "Boaventura" and not fast:
            return line, pick("306", "307")
    return line, None


def load_bus_sheets():
    """Every printed trip of the transcribed line sheets (seo_research/facts/bus/*.json, SIGA / HF /
    Rodoeste / CAM) as kb.bus_trip rows: one row per ordered pair of timed stops of a trip, so
    from_stop/to_stop queries answer town-to-town questions (owner, 2026-10-21). Trips whose obs says
    SUSPECT (misprints) are left out, as are the sheets' SUSPECT notes. leg stays NULL (not a trail leg)."""
    rows = []
    for p in sorted(glob.glob(os.path.join(ROOT, "facts", "bus", "*.json"))):
        name = os.path.basename(p)[:-5]
        op = SHEET_OPERATOR.get(name.split("_")[0])
        if not op:
            continue
        d = json.load(open(p, encoding="utf-8"))
        checked = datetime.datetime.fromtimestamp(os.path.getmtime(p), datetime.UTC)
        legend = {}
        for n in d.get("notes", []):
            m = re.match(r"OBSERVAÇÕES:\s*(\S+)\s*-\s*(.*)", n)
            if m:
                txt = m.group(2).strip()
                mm = re.search(r"\(([^)]+)\)\s*$", txt)   # prefer the English gloss in parentheses
                legend[m.group(1)] = (mm.group(1) if mm else txt).strip()
        line_default = name.split("_")[1].lstrip("0")
        for key, direction in d.items():
            if key in ("source", "notes") or not isinstance(direction, dict):
                continue
            stop_order = direction.get("stops") or []
            for daykey, trips in direction.items():
                if daykey in ("stops", "route_stops", "note", "route") or not isinstance(trips, list):
                    continue
                for days, extra_mark in SHEET_DAYS.get(daykey, []):
                    for t in trips:
                        if not isinstance(t, dict):
                            continue
                        # 2 Dec: a SUSPECT note drops only the stops it names (it used to drop the whole trip, e.g. the
                        # 15:00 Ponta do Sol → Funchal 142 lost over a doubtful Calheta cell); a SUSPECT naming no stop drops the trip
                        sus = " ".join((t.get("obs") or "").split("SUSPECT:")[1:])
                        bad = {st for st in (t.get("times") or {}) if sus and st in sus}
                        if sus and not bad:
                            continue
                        timed = []
                        for stop, raw in (t.get("times") or {}).items():
                            if stop in bad:
                                continue
                            m = _SHEET_TIME.match(str(raw).strip())
                            if m:
                                marks = [legend.get(x.strip("()"), x.strip("()"))
                                         for x in m.group(3).split() if x.strip("()")]
                                timed.append((stop, f"{int(m.group(1)):02d}:{m.group(2)}", marks))
                        timed.sort(key=lambda x: stop_order.index(x[0]) if x[0] in stop_order else 99)
                        line = str(t.get("route") or line_default)
                        obs = (t.get("obs") or "").strip()
                        new_no = None
                        if op == "Rodoeste" and timed:
                            line, new_no = rodoeste_new(line, [stop_name(x[0]) for x in timed], obs)
                        base_marks = ([extra_mark] if extra_mark else []) + ([obs] if obs else [])
                        if len(timed) >= 2:
                            for i in range(len(timed) - 1):
                                for j in range(i + 1, len(timed)):
                                    if stop_name(timed[i][0]) == stop_name(timed[j][0]):   # Ribeira Brava (1) → (2)
                                        continue
                                    rows.append((op, line, new_no, stop_name(timed[i][0]), stop_name(timed[j][0]), timed[i][1], timed[j][1],
                                                 days, base_marks + timed[i][2], None, None, None, None, None,
                                                 "siga", checked))
                        elif timed and stop_order and timed[0][0] != stop_order[-1]:
                            rows.append((op, line, new_no, stop_name(timed[0][0]), stop_name(stop_order[-1]), timed[0][1], None,
                                         days, base_marks + timed[0][2], None, None, None, None, None,
                                         "siga", checked))
    return rows


def load_bus(cur):
    import gen_bus_hub
    checked = mtime("scripts/gen_bus.py")
    rows = []
    for code, d in gen_bus_hub.DATA.items():
        for leg in ("there", "back"):
            for s in d.get(leg, []):
                if not isinstance(s, dict):
                    continue
                line = "Santana network" if s["n"] == "Santana" else s["n"]
                for days, trips in s["trips"].items():
                    for dep, arr, marks in trips:
                        rows.append((s["op"], line, s["new"], s["a"], s["b"], dep, arr, days, marks.split(),
                                     s["change_at"], code, leg, None, None, "siga", checked))
    checked_a = mtime("backend/seed.py")
    for dep, arr, a, b, leg, vf, vt in seed.AREEIRO_BUS:
        rows.append(("Horários do Funchal", "Pico do Areeiro", None, a, b, dep, arr, "daily", [], None, "PR1", leg, vf, vt,
                     "horarios_funchal_areeiro", checked_a))
    sheet_rows = load_bus_sheets()
    cur.execute("DELETE FROM kb.bus_trip")
    cur.executemany("""INSERT INTO kb.bus_trip (operator, line, new_line, from_stop, to_stop, dep, arr, days, marks, change_at,
                       trail_code, leg, valid_from, valid_to, source_id, checked_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", rows + sheet_rows)
    return len(rows) + len(sheet_rows), (f"gen_bus TRAILS + gen_bus_hub EXTRA + PR1 Areeiro bus ({len(gen_bus_hub.DATA)} trails) "
                                         f"+ {len(sheet_rows)} town-to-town rows from the transcribed line sheets")


def chunks(text, max_chars=1800):
    """Split page text at its '## ' headings; long sections are cut at paragraph breaks."""
    out = []
    for part in re.split(r"\n(?=## )", "\n" + text):
        part = part.strip()
        if not part:
            continue
        title = part.split("\n", 1)[0].lstrip("# ").strip()
        while len(part) > max_chars:
            cut = part.rfind("\n\n", 0, max_chars)
            cut = cut if cut > 200 else max_chars
            out.append((title, part[:cut].strip()))
            part = part[cut:].strip()
        if len(part) > 40:
            out.append((title, part))
    return out


def load_docs(cur):
    import build_kb
    facts = rj("bot/trail_facts.json")
    pages = [(t["code"], t["page"].replace(SITE, "")) for t in facts["trails"]]
    pages += [(f"guide:{k}", p) for k, p in build_kb.GUIDES.items()]
    pages += [("guide:closures", "/trail-closures/"), ("guide:about", "/about/"), ("guide:funchal", "/funchal/")]
    rows = []
    for subject, path in pages:
        for lang in LANGS:
            p = path if lang == "en" else f"/{lang}{path}"
            try:
                text = build_kb.page_text(p)
            except FileNotFoundError:
                continue
            checked = mtime(p.strip("/") if p.endswith(".html") else p.strip("/") + "/index.html")
            for n, (title, body) in enumerate(chunks(text)):
                rows.append((f"page:{lang}:{subject}:{n}", "page", subject, lang, title, SITE + p, body, TS_CFG[lang],
                             "levadinho_site", checked))
    checked_pr1 = mtime("bot/pr1_facts.md")
    for heading, bullets in md_sections("bot/pr1_facts.md"):
        key = section_key(heading, PR1_SECTIONS)
        if not key or key[0] == "unconfirmed":
            continue
        body = "\n".join("- " + re.sub(r"\*\*(.+?)\*\*", r"\1", b) for b in bullets)
        rows.append((f"facts:en:PR1:{key[0]}", "facts", "PR1", "en", f"PR1 {heading}", SITE + "/pr1/", body, "english",
                     key[1], checked_pr1))
    # what official sources do NOT regulate (owner, 2026-10-22, after the bot invented a cycling ban): a searchable
    # sheet so no-rule questions (bikes, dogs, drones, camping, picnics) ground on this instead of improvising
    # the owner's first-hand answers, searchable (parking, the road, the café, crowds at Pico do Areeiro…)
    rows.append(("facts:en:guide:areeiro", "facts", "PR1", "en",
                 "Pico do Areeiro: driving up, parking, the road, the café, crowds, slots (Levadinho's guide)",
                 SITE + "/pr1-sunrise-transport/",
                 "\n".join("- " + text for i, topic, subj, text in seed.OWNER_FACTS
                           if i in ("areeiro_car", "areeiro_cafe", "pr1_crowds", "pr1_slots", "ruivo_sunrise", "ruivo_refuge")),
                 "english", "levadinho_guide", mtime("backend/seed.py")))
    rows.append(("facts:en:scope:unregulated", "facts", None, "en",
                 "Dogs, bicycles, drones, camping, picnics: what official sources say", SITE + "/do-i-need-a-permit/",
                 "Our official sources (IFCN, SIMplifica, Portaria 48/2026, DLR 24/2022/M) regulate access fees, "
                 "booking and closures on the classified PR trails. They contain NO rule about dogs (pets), bicycles "
                 "(bikes, cycling, mountain biking), drones, camping (overnight stays, wild camping) or picnics "
                 "(barbecues) on the levadas and PR trails. EXCEPTIONS from Levadinho's guide (first-hand, give these): dogs are not allowed on PR1; flying a drone in any protected area in Madeira needs a permit; you can't stay overnight at the Pico Ruivo refuge. For the rest, THE ANSWER TO GIVE, word for word in the visitor's "
                 "language: \"There is no official rule about <topic> on the levadas in our sources, so I can't say "
                 "whether it is allowed — you can ask hello@levadinho-madeira.com.\" Saying 'not allowed' or "
                 "'forbidden' would be inventing a rule. (The PR routes are classified as percursos pedestres — "
                 "walking routes; that is a name, not a stated ban on anything.)",
                 "english", "levadinho_research", checked_pr1))
    # two different walks called "Levada Nova" (owner, 2026-11-16, after a live WhatsApp question "is levada nova at
    # corujeira open"); facts in seo_research/facts/levada_nova.md
    rows.append(("facts:en:walk:levada-nova", "facts", None, "en",
                 "Levada Nova (Corujeira, Ribeira da Tabua valley, Ribeira Brava; and Lombada, Ponta do Sol): is it open, do I need a ticket",
                 SITE + "/free-walks/",
                 "Several levadas are called \"Levada Nova\". Neither of the two walked ones below is an IFCN classified PR "
                 "trail: they are not on IFCN's trail-warnings list, so they have NO official open/closed status, are not "
                 "on SIMplifica, need no ticket, and IFCN does not maintain or recommend them (walk at your own risk). "
                 "THE ANSWER TO GIVE when asked if one is open: say it is a non-classified levada with no official "
                 "open/closed status, then the facts of the right walk below; never call it OPEN or CLOSED.\n"
                 "- Levada Nova from Corujeira (also called Levada Nova de Corujeira / da Corujeira / na Corujeira; Ribeira da Tabua valley, municipality of Ribeira Brava, south-west coast; "
                 "NOT the Corujeira above Monte in Funchal): start at a small car park (2–3 cars) by the \"Levada Nova\" "
                 "sign at Corujeira, reached by the narrow road up from Ribeira Brava church towards Furna. It follows "
                 "the levada west along the Tabua valley to the edge of Candelária and back the same way: about 12.8 km "
                 "there and back, about 3 h 20 min, easy, highest point 445 m, about 140 m up and down; some exposed "
                 "sections and a 75 m tunnel. No PR trail on this walk, and it has NOTHING to do with PR7 Levada do Moinho: for "
                 "Corujeira, Tabua, Ribeira Brava, Furna or Candelária never mention PR7. (Source: Bergwelten route description.)\n"
                 "- Levada Nova from Lombada, Ponta do Sol (also called Levada Nova da Lombada / de Ponta do Sol; loop start at Lombada church): the popular loop combines it "
                 "with a \"Levada do Moinho\". The long tunnel people mention on Levada do Moinho walks is on this "
                 "unofficial Levada Nova extension, not on PR7. Any part of the route on IFCN's PR7 Levada do Moinho "
                 "(Ribeira da Cruz) IS classified: it needs a €4.50 SIMplifica ticket and follows PR7's IFCN status — "
                 "call trail_status PR7 and give it (if PR7 is CLOSED, say the Levada do Moinho part is closed). "
                 "(Source: Levadinho's free-walks and tunnels pages.)\n"
                 "- If the visitor doesn't say which Levada Nova, name both walks in one line each (Corujeira / Ribeira Brava: "
                 "no official status; Lombada / Ponta do Sol: no official status, but its Levada do Moinho part is PR7 — "
                 "say PR7's actual status from trail_status).",
                 "english", "levadinho_research", mtime("backend/load.py")))
    # the Nun's Path, Eira do Serrado -> Curral das Freiras (owner, 2026-11-26, after a live web chat "is the nunth
    # path open today ... bus back to Lido" got PR10 Levada do Furado); facts in seo_research/facts/nuns_path.md
    rows.append(("facts:en:walk:nuns-path", "facts", None, "en",
                 "Nun's Path (Nuns' Path, Caminho das Freiras, Vereda da Eira do Serrado): the walk from the Eira do Serrado "
                 "viewpoint down to Curral das Freiras (Nun's Valley): is it open, how long, bus back to Funchal",
                 SITE + "/free-walks/",
                 "The Nun's Path is the old cobbled footpath from the Eira do Serrado viewpoint down to the village of "
                 "Curral das Freiras (Nun's Valley). It is NOT an IFCN classified PR trail: it is not on IFCN's "
                 "trail-warnings list, so it has NO official open/closed status, is not on SIMplifica and needs no ticket. "
                 "It has nothing to do with PR10 Levada do Furado or any other PR trail: never name a PR trail for it.\n"
                 "THE ANSWER TO GIVE when asked if it is open: say it is not a classified trail, so there is no official "
                 "open/closed status and Levadinho has no closure notice for it; never call it OPEN or CLOSED, and say "
                 "nothing else about its condition (no 'generally accessible', 'usually open', 'conditions vary'). Then "
                 "give only the facts below that were asked.\n"
                 "- A visitor who reaches Eira do Serrado by taxi, Uber, Bolt or car and wants to walk: the walk down "
                 "takes about 2 hours and ends in Curral das Freiras; the bus back to Funchal is taken there, in the "
                 "village (line 81, times below). Give the bus times for the day they ask about.\n"
                 "- The walk (parish council of Curral das Freiras): starts at Eira do Serrado (viewpoint at 1,095 m), ends in "
                 "the centre of Curral das Freiras (654 m). 2.7 km, about 2 hours, mostly old cobbled paving, uneven "
                 "ground, rated easy overall. It can be walked both ways, but walking up from Curral das Freiras takes "
                 "more effort, so start at Eira do Serrado and walk down. About halfway down there is a small viewpoint, "
                 "Poqueão.\n"
                 "- Levadinho's guide (first-hand): it gets a bit steep in places.\n"
                 "- Bus back: from Curral das Freiras take Horários do Funchal line 81 (new number 181) to Funchal. It "
                 "ends in Funchal centre (cable car terminus on the seafront, after Marina and Praça do Povo). Lido is "
                 "not on this line's stop list: say the bus goes to Funchal centre, not to Lido.\n"
                 "- Line 81 to Funchal leaves its terminus at Lombo Chão, just above the village, and passes the village "
                 "centre shortly after (the time in the village is not printed). Departures from Lombo Chão: Monday to "
                 "Friday 06:10, 06:30, 07:00 (school days only), 07:15, 07:25, 07:55, 08:45, 09:30, 10:15, 11:15, 12:25, "
                 "13:40, 14:30, 16:15, 17:55, 19:45, 20:50, 22:45; Saturday 06:30, 07:30, 08:45, 10:00, 12:00, 13:15, "
                 "14:30, 17:45, 20:45; Sunday and public holidays 06:30, 07:45, 10:30, 13:00, 14:30, 17:35, 20:35. No "
                 "service on 25 December.\n"
                 "- Bus to the start: these line 81 buses from Funchal go via Eira do Serrado (tell the driver when "
                 "boarding): Monday to Friday 09:00 (on request), 10:00, 11:00; Saturday 08:45, 10:00, 11:30; Sunday and "
                 "public holidays 09:05, 11:40.\n"
                 "- Getting ON a bus at Eira do Serrado is only possible by booking it by phone (291 705 563 or "
                 "965 059 005) by midnight the day before: otherwise walk down and take the bus in Curral das Freiras.\n"
                 "(Sources: Junta de Freguesia do Curral das Freiras walk page; Horários do Funchal line 181 timetable on SIGA.)",
                 "english", "levadinho_research", mtime("backend/load.py")))
    cur.execute("DELETE FROM kb.doc")
    cur.executemany("""INSERT INTO kb.doc (id, kind, subject, lang, title, url, body, cfg, source_id, checked_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s::regconfig,%s,%s)""", rows)
    return len(rows), f"{len(pages)} pages × 5 languages + pr1_facts.md sections"


CATEGORY = {"cable": "cable_car", "market": "market", "museum": "museum", "garden": "garden", "toboggan": "toboggan",
            "church": "landmark", "landmark": "landmark", "viewpoint": "viewpoint"}
DAYS = [("mon", "Mon"), ("tue", "Tue"), ("wed", "Wed"), ("thu", "Thu"), ("fri", "Fri"), ("sat", "Sat"), ("sun", "Sun"), ("hol", "public holidays")]


def hours_text(hours):
    """{"mon": [["07:00","19:00"]], …} → "Mon–Fri 07:00–19:00; Sat 07:00–14:00; closed Sun, public holidays"."""
    groups, closed = [], []
    for key, label in DAYS:
        spans = ", ".join(f"{a}–{b}" for a, b in (hours or {}).get(key, []))
        if not spans:
            closed.append(label)
        elif groups and groups[-1][1] == spans and key != "hol":
            groups[-1][0].append(label)
        else:
            groups.append(([label], spans))
    out = [(f"{d[0]}–{d[-1]}" if len(d) > 2 else ", ".join(d)) + " " + sp for d, sp in groups]
    return "; ".join(out) + (f"; closed {', '.join(closed)}" if closed else "")


def load_places(cur):
    """Funchal's places and lidos from funchal.json (the same data /funchal/ shows; opening rules in update_funchal.py)."""
    import update_funchal
    f = json.loads(live("funchal.json"))  # the live copy: this checkout isn't pulled (it was 3 days old on 11 Nov)
    f["places"] = update_funchal.PLACES + update_funchal.BOT_ONLY_PLACES  # opening rules straight from the code
    rows = []
    for p in f.get("places", []):
        text = f"{p['name']}: {hours_text(p.get('hours'))}."
        if p.get("closed"):
            text += " Also closed on " + ", ".join(p["closed"]) + " (month-day)."
        if p.get("months"):
            text += " These hours apply in months " + ", ".join(map(str, p["months"])) + "."
        if p.get("free"):
            text += " Free entry."
        if p.get("entry"):
            text += f" Entry {p['entry']}."
        if p["id"] == "cablecar":
            lb = (f.get("last_bus") or {}).get("monte") or {}
            last = "; ".join(f"{k} {v[0]} (line {v[1]})" for k, v in lb.items())
            text += (" This is the way up to Monte from the Old Town (Zona Velha). Most people ride it down too; after it "
                     "stops, city buses run from Monte down to the centre, or you can walk down."
                     + (f" Last bus from Monte towards the centre (Horários do Funchal): {last}." if last else ""))
        rows.append((p["id"], p["name"], [CATEGORY.get(p.get("kind"), p.get("kind") or "place")], p.get("area"), "Funchal",
                     json.dumps(p.get("hours")), None, None, p.get("url"), json.dumps({"en": text}), "funchal_places", NOW))
    for l in f.get("lidos", []):
        text = (f"{l['name']}: {l['hours'][0]}–{l['hours'][1]} {l.get('days', 'daily')}, season window "
                f"{l['window'][0]} to {l['window'][1]}.") if l.get("hours") else f"{l['name']}: closed for the season."
        pr = f.get("lido_price") or {}
        if pr and l["name"] not in pr.get("free", []):
            text += f" Entry €{pr.get('adult')} adults, €{pr.get('youth_7_17')} ages 7–17, free under {pr.get('free_under')}."
        rows.append(("lido-" + l["id"], l["name"], ["sea_pool"], None, "Funchal", json.dumps({"window": l.get("window"), "hours": l.get("hours")}),
                     json.dumps(pr) if pr else None, None, l.get("url"), json.dumps({"en": text}), "frentemar", NOW))
    cur.execute("DELETE FROM kb.place")
    cur.executemany("""INSERT INTO kb.place (id, name, category, neighbourhood, municipality, hours, price, phone, website,
                       description, source_id, checked_at) VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s::jsonb,%s,%s)""", rows)
    return len(rows), "funchal.json places + lidos"


CRUISE_CALLS = os.path.join((os.environ.get("LEVADINHO_DATA") or os.path.join(ROOT, "data")), "cruise", "cruise_calls.json")
NOT_CRUISE_NAMES = {"LOHANKA"}   # 12 Nov: a 40 m private yacht, listed by APRAM at the South Terminal 8-14 Nov
# Owner, 12 Nov: the cameras only CONFIRM a call until the São Roque cam is validated (13-15 Nov calls); Pontinha alone
# missed 54 of 168 big-ship grabs (far end of the South Terminal), so a "not seen" must not drop a call yet.
CAMERA_VETO = False


def load_notices(cur):
    """Cruise ships in Funchal port (APRAM) and Funchal events, today to 14 days ahead."""
    rows, today = [], NOW.astimezone(MADEIRA).date()
    horizon = (today + datetime.timedelta(days=14)).isoformat()
    try:
        calls = json.load(open(CRUISE_CALLS, encoding="utf-8"))["calls"]
    except (OSError, ValueError, KeyError):
        calls = []
    try:
        seen = json.load(open(os.path.join(os.path.dirname(CRUISE_CALLS), "cruise_seen.json"), encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    for c in calls:
        a, d = c.get("arrival") or "", c.get("departure") or ""
        if c.get("port") != "Funchal" or not a or not (today.isoformat() <= a[:10] <= horizon):
            continue
        # APRAM lists every ship: leave out cargo and the Porto Santo ferry (cement terminal, anchorage, Transinsular)
        if re.search(r"Cimenteiro|Fora das 3", c.get("berth") or "") or (c.get("agent") or "").startswith("Transinsular"):
            continue
        if c["ship"].upper().strip() in NOT_CRUISE_NAMES:   # private yachts at the cruise terminals (cruise_watch.py)
            continue
        # the camera decides (owner, 12 Nov): due an hour ago but no cruise ship on Pontinha's camera today -> not in port
        if CAMERA_VETO and seen.get("date") == today.isoformat() and seen.get("seen") is False and a[:10] <= today.isoformat() \
                and datetime.datetime.fromisoformat(a) + datetime.timedelta(hours=1) <= NOW.astimezone(MADEIRA).replace(tzinfo=None):
            continue
        ship = " ".join(w if len(w) <= 3 else w.title() for w in c["ship"].split())
        rows.append((f"cruise:{c['ship']}:{a}", "funchal-port", "cruise",
                     datetime.datetime.fromisoformat(a).replace(tzinfo=MADEIRA), datetime.datetime.fromisoformat(d).replace(tzinfo=MADEIRA) if d else None,
                     json.dumps({"en": f"Cruise ship {ship} in Funchal port: arrives {a[:10]} {a[11:16]}, leaves "
                                       + (f"{d[11:16]}" if d[:10] == a[:10] else f"{d[:10]} {d[11:16]}" if d else "time not published") + "."}),
                     "apram", NOW))
    for e in rj("funchal.json").get("events", []):
        if (e.get("end") or e.get("start") or "")[:10] < today.isoformat() or (e.get("start") or "")[:10] > horizon:
            continue
        when = e["start"].replace("T", " ") if e.get("start") == e.get("end") or not e.get("end") else f"{e['start']} to {e['end']}".replace("T", " ")
        rows.append((f"event:{e.get('url') or e['title']}", "funchal", "event",
                     datetime.datetime.fromisoformat(e["start"]).replace(tzinfo=MADEIRA) if e.get("start") else None,
                     datetime.datetime.fromisoformat(e["end"] if "T" in e["end"] else e["end"] + "T23:59").replace(tzinfo=MADEIRA) if e.get("end") else None,
                     json.dumps({"en": f"{e['title']}" + (f" at {e['venue']}" if e.get("venue") else "") + f", {when}. {e.get('url') or ''}".strip()}),
                     "funchal_events", NOW))
    cur.execute("DELETE FROM kb.notice WHERE kind IN ('cruise', 'event')")
    cur.executemany("""INSERT INTO kb.notice (id, subject, kind, starts, ends, text, source_id, checked_at)
                       VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s,%s) ON CONFLICT (id) DO NOTHING""", rows)
    return len(rows), "APRAM cruise calls + funchal.json events, 14 days"


def load_forecast(cur):
    rows = []
    files = sorted(glob.glob(os.path.join((os.environ.get("LEVADINHO_DATA") or os.path.join(ROOT, "data")), "forecasts", "20*.json")))
    # latest.json = the 06:07 / 12:07 run (owner, 2026-10-24: three a day); it stands in for its day's run when it is the
    # newer of the two (the dated file is the 20:07 run).
    latest = os.path.join((os.environ.get("LEVADINHO_DATA") or os.path.join(ROOT, "data")), "forecasts", "latest.json")
    if os.path.exists(latest):
        day = json.load(open(latest, encoding="utf-8")).get("saved_utc", "")[:10]
        dated = os.path.join((os.environ.get("LEVADINHO_DATA") or os.path.join(ROOT, "data")), "forecasts", f"{day}.json")
        if not os.path.exists(dated) or os.path.getmtime(latest) > os.path.getmtime(dated):
            files = [f for f in files if f != dated] + [latest]
    for f in files:
        d = json.load(open(f, encoding="utf-8"))
        run = d.get("saved_utc", "")[:10] if f == latest else os.path.basename(f)[:10]
        for spot, s in d["spots"].items():
            rows.append((spot, run, s.get("latitude"), s.get("longitude"), s.get("elevation"),
                         Jsonb({"units": s.get("hourly_units"), "hourly": s["hourly"], "saved_utc": d.get("saved_utc"),
                                "timezone": s.get("timezone")}), "open_meteo"))
    cur.executemany("""INSERT INTO kb.forecast VALUES (%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (spot, run_date) DO UPDATE SET hourly=EXCLUDED.hourly""", rows)
    return len(rows), "data/forecasts/*.json"


def load_stations(cur):
    """Hourly IPMA readings of every Madeira / Porto Santo station; IPMA's API only holds the last 24 h."""
    base = "https://api.ipma.pt/open-data/observation/meteorology/stations/"
    st = json.loads(urllib.request.urlopen(base + "stations.json", timeout=60).read())
    mad = {f["properties"]["idEstacao"]: (f["properties"]["localEstacao"], *f["geometry"]["coordinates"][::-1])
           for f in st if 32.5 < f["geometry"]["coordinates"][1] < 33.2 and -17.4 < f["geometry"]["coordinates"][0] < -16.2}
    cur.executemany("""INSERT INTO kb.station VALUES (%s,%s,%s,%s)
                       ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, lat=EXCLUDED.lat, lon=EXCLUDED.lon""",
                    [(i, n, la, lo) for i, (n, la, lo) in mad.items()])
    obs = json.loads(urllib.request.urlopen(base + "observations.json", timeout=60).read())

    def v(r, k):
        x = r.get(k)
        return None if x is None or x <= -99 else x
    rows = []
    for t, by in obs.items():
        for sid, r in by.items():
            if r and int(sid) in mad:
                rows.append((int(sid), t + "Z", v(r, "temperatura"), v(r, "humidade"), v(r, "intensidadeVentoKM"),
                             v(r, "idDireccVento"), v(r, "pressao"), v(r, "precAcumulada"), v(r, "radiacao"), Jsonb(r)))
    cur.executemany("""INSERT INTO kb.station_obs VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (station_id, observed_at) DO UPDATE SET temp_c=EXCLUDED.temp_c,
                       humidity=EXCLUDED.humidity, wind_kmh=EXCLUDED.wind_kmh, wind_dir=EXCLUDED.wind_dir,
                       pressure_hpa=EXCLUDED.pressure_hpa, rain_mm=EXCLUDED.rain_mm, radiation=EXCLUDED.radiation,
                       raw=EXCLUDED.raw""", rows)
    return len(rows), f"IPMA observations, {len(mad)} stations, {len(obs)} hours"


LOADERS = {"sources": load_sources, "trails": load_trails, "status": load_status, "history": load_history,
           "fees": load_fees, "facts": load_facts, "transport": load_transport, "bus": load_bus, "docs": load_docs,
           "forecast": load_forecast, "stations": load_stations, "places": load_places, "notices": load_notices}
# cron runs this every hour; docs since 2026-10-10 (the updater changes pages daily, the bot must read today's text)
DAILY = ["sources", "status", "history", "forecast", "stations", "places", "notices", "docs"]


def run(names):
    with psycopg.connect(db_url()) as conn:
        for name in names:
            with conn.transaction():
                with conn.cursor() as cur:
                    rows, detail = LOADERS[name](cur)
                    cur.execute("INSERT INTO kb.load_run (loader, rows, detail) VALUES (%s,%s,%s)", (name, rows, detail))
            print(f"{name:10s} {rows:6d}  {detail}")


def main(argv):
    if not argv:
        sys.exit(__doc__)
    if argv[0] == "init":
        with psycopg.connect(db_url(), autocommit=True) as conn:
            conn.execute(open(os.path.join(HERE, "schema.sql"), encoding="utf-8").read())
        print("schema kb applied")
        return
    names = list(LOADERS) if argv[0] == "all" else DAILY if argv[0] == "daily" else argv
    bad = [n for n in names if n not in LOADERS]
    if bad:
        sys.exit(f"unknown loader(s): {bad}")
    run(names)


if __name__ == "__main__":
    main(sys.argv[1:])
