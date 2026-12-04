"""Levadinho knowledge tools: read-only queries on the kb schema, shared by the MCP server (mcp_server.py), the bot
(phase 3) and the site generators. Plain functions returning JSON-able dicts; every record carries its source.

Connection: KB_URL (environment) or ~/.config/levadinho/kb-reader-url, the read-only kb_reader role.
"""
import datetime
import json
import os
import re
import threading
import time
import urllib.request
import zoneinfo

import psycopg
from psycopg.rows import dict_row

MADEIRA = zoneinfo.ZoneInfo("Atlantic/Madeira")
LANGS = ("en", "pt", "fr", "de", "pl")
TS_CFG = {"en": "english", "pt": "portuguese", "fr": "french", "de": "german", "pl": "simple"}
SITE = "https://levadinho-madeira.com"
STATUS_WORDS = {"OPEN", "PARTIAL", "CLOSED"}
REGIONS = ("summit", "north", "west", "east", "south")
FORECAST_SPOT = {"PR1": "pico-do-arieiro", "PR1.1": "achada-do-teixeira", "PR1.2": "achada-do-teixeira",
                 "PR1.3": "achada-do-teixeira", "summit": "pico-do-arieiro", "west": "rabacal-madeira"}
FORECAST_NAMES = {"pico-do-arieiro": "Pico do Areeiro", "achada-do-teixeira": "Achada do Teixeira",
                  "rabacal-madeira": "Rabaçal"}

_local = threading.local()


def _url():
    if os.environ.get("KB_URL"):
        return os.environ["KB_URL"]
    return open(os.path.expanduser("~/.config/levadinho/kb-reader-url"), encoding="utf-8").read().strip()


def _conn():
    c = getattr(_local, "conn", None)
    if c is None or c.closed or c.broken:
        c = psycopg.connect(_url(), row_factory=dict_row, autocommit=True)
        _local.conn = c
    return c


def _q(sql, args=()):
    try:
        return _conn().execute(sql, args).fetchall()
    except psycopg.OperationalError:
        _local.conn = None
        return _conn().execute(sql, args).fetchall()


def _lang(lang):
    lang = (lang or "en").lower()[:2]
    return lang if lang in LANGS else "en"


def _pick(j, lang):
    """A {"en": …, "pt": …} value in the asked language, else English, else the Portuguese original."""
    if not j:
        return None
    if isinstance(j, str):
        return j
    return j.get(lang) or j.get("en") or j.get("pt") or next(iter(j.values()), None)


def _page(url, lang):
    if not url or lang == "en" or not url.startswith(SITE):
        return url
    return SITE + f"/{lang}" + url[len(SITE):]


_SOURCES = {}


def _source(sid):
    if not _SOURCES:
        _SOURCES.update({r["id"]: {"name": r["name"], "url": r["url"]} for r in _q("SELECT id, name, url FROM kb.source")})
    return _SOURCES.get(sid, {"name": sid, "url": None})


def _day(ts):
    return ts.astimezone(MADEIRA).date().isoformat() if ts else None


ALIASES = {  # names the fuzzy match gets wrong or that aren't a trail's own name
    "levada do norte": "PR17",  # its ticketed stretch (the rest is non-classified and free)
    "arieiro": "PR1", "areeiro": "PR1",  # the old spelling of Pico do Areeiro (PR1's start)
}


OTHER_MANAGED = {  # classified, but not in kb.trail (no page of ours)
    "PR23": "PR23 Levada da Azenha (Caniço) is a classified PR trail run by the Caniço parish (Junta de Freguesia do "
            "Caniço), not by IFCN: it is not on SIMplifica and has no IFCN fee, so there is nothing to book or pay.",
}


def resolve_trail(text):
    """'pr 6.1', 'PR6,1', 'risco', 'Levada do Risco' → 'PR6.1' (or None)."""
    if not text:
        return None
    for alias, code in ALIASES.items():
        if alias in text.lower():
            return code
    m = re.search(r"\b(?:pr\s?-?|(?:levada|vereda|trail|percurso|trilho|sentier|wanderweg|szlak)\s+(?:n[ro]?\.?\s*)?)(\d{1,2}(?:[.,]\d)?)\b(?!\s*(?:fontes|km|m\b|min|h\b|hour|hora|heure|stund|godz|uhr|€|eur|day|dia|tag|jour|dni|dzie|people|person|pessoa))", text.lower())  # "levada 10" = PR10 (1 Nov, live chat)
    if m:
        code = "PR" + m.group(1).replace(",", ".")
        if _q("SELECT 1 FROM kb.trail WHERE code = %s", (code,)):
            return code
    rows = _q("""SELECT code FROM kb.trail WHERE kb.unaccent_i(name) ILIKE '%%' || kb.unaccent_i(%s) || '%%' ORDER BY code LIMIT 1""", (text,))
    if rows:
        return rows[0]["code"]
    # fuzzy, on the distinctive words only (25 Oct, live: "levada marokos" matched "Levada do Moinho" on "levada",
    # and "levada dos tornos", a non-classified levada, matched "Levada dos Cedros")
    core = _core(text)
    if len(core) < 4:
        return None
    rows = _q("""SELECT code, similarity(c, %s) s FROM unnest(%s::text[], %s::text[]) AS t(code, c)
                 WHERE similarity(c, %s) > 0.4 ORDER BY s DESC LIMIT 1""",
              (core, *map(list, zip(*_trail_cores())), core))
    if rows:
        return rows[0]["code"]
    # one misspelt word ("rizco", "furadu", "pico do arieiro"): word against word, 5+ letters, edit ratio (trigrams
    # score "rizco"/"risco" and "moniz"/"monte" alike)
    # only for a word our texts never use: "faial" is a real place one letter from "fanal" (25 Oct: Levada da Serra do
    # Faial → PR13 Fanal), "rizco" is a misspelling
    from difflib import SequenceMatcher
    _spell("")
    best = max(((SequenceMatcher(None, q, w).ratio(), -len(c), c) for c, n in _trail_cores() for w in n.split()
                for q in core.split() if len(q) >= 5 and len(w) >= 5 and q not in _VOCAB), default=None)
    return best[2] if best and best[0] >= 0.78 else None


GENERIC = {"levada", "levadas", "vereda", "veredas", "caminho", "trilho", "percurso", "pr", "do", "da", "dos", "das",
           "de", "e", "the", "trail", "walk", "path", "hike", "na", "no", "in", "at", "to", "of", "and", "w", "z", "le", "la", "les", "du", "des", "der", "die", "den", "am", "zum", "zur", "szlak", "trasa", "levade", "levady",
           "levadzie", "madeira", "ribeiro",  # Ribeiro Frio is a place, not Ribeira da Janela
           "is", "it", "a", "o", "um", "uma", "czy", "jest"}


def _core(text):
    words = re.findall(r"\w+", (_plain(text or "") or "").lower())
    return " ".join(w for w in words if w not in GENERIC and not w.isdigit())


_CORES = []


def _trail_cores():
    if not _CORES:
        _CORES.extend((r["code"], _core(r["name"])) for r in _q("SELECT code, name FROM kb.trail ORDER BY code"))
    return _CORES


def _need_trail(code):
    c = resolve_trail(code)
    if not c:
        known = "; ".join(f"{r['code']} {r['name']}" for r in _q("SELECT code, name FROM kb.trail ORDER BY code"))
        # 25 Oct (live, PL): "levada marokos" (Levada dos Maroços) got "there is no levada of that name"
        if re.search(r"azenha|\bpr ?23\b", (code or "").lower()):
            raise ValueError(OTHER_MANAGED["PR23"])
        raise ValueError(f"'{code}' is not one of IFCN's classified PR trails ({known}). If the visitor means a levada "
                         "or walk that is not on this list, it is a non-classified levada: nothing to book or pay on "
                         "SIMplifica (fees_and_rules), not maintained by IFCN. Call search with its name before answering "
                         "(our free-walks guide covers several). Never say it doesn't exist and never guess or correct "
                         "its name.")
    return c


# ---------------------------------------------------------------- tools
def trail_status(code: str | None = None, lang: str = "en") -> dict:
    """Today's official status (IFCN warnings list) of one trail, or of every trail when no code is given."""
    lang = _lang(lang)
    src = _source("ifcn_warnings")
    if code:
        c = _need_trail(code)
        r = _q("""SELECT t.code, t.name, s.status, s.note, s.checked_at, t.page_url FROM kb.trail t
                  JOIN kb.trail_status s USING (code) WHERE t.code = %s""", (c,))[0]
        rules = _q("""SELECT text, source_id FROM kb.fact WHERE subject = %s AND topic IN ('one_way', 'getting_back')
                      AND confirmed ORDER BY topic DESC, id""", (c,))
        return {"code": r["code"], "name": r["name"], "status": r["status"], "note": _pick(r["note"], lang),
                **({"rules": [_pick(x["text"], lang) for x in rules]} if rules else {}),
                "page": _page(r["page_url"], lang), "source": src}
    rows = _q("""SELECT t.code, t.name, s.status, s.note, s.checked_at FROM kb.trail t
                 JOIN kb.trail_status s USING (code) ORDER BY s.status, t.code""")
    counts = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"counts": counts,
            "trails": [{"code": r["code"], "name": r["name"], "status": r["status"],
                        **({"note": _pick(r["note"], lang)} if r["status"] != "OPEN" and r["note"] else {})} for r in rows],
            "source": src}


def areeiro_sunrise(day):
    """Sunrise at Pico do Areeiro (32.7355 N, 16.9283 W) on `day`, Madeira time, NOAA formula (standard refraction):
    matches our sunrise page's computed monthly table within 2 min. The summit, with a clear east horizon, sees the
    sun about 6 minutes earlier."""
    import math
    n = day.timetuple().tm_yday
    g = 2 * math.pi / 365 * (n - 1.25)
    eq = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g) - 0.014615 * math.cos(2 * g)
                   - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    lat = math.radians(32.7355)
    ha = math.degrees(math.acos(math.cos(math.radians(90.833)) / (math.cos(lat) * math.cos(decl))
                                - math.tan(lat) * math.tan(decl)))
    utc = datetime.datetime(day.year, day.month, day.day, tzinfo=datetime.UTC) \
        + datetime.timedelta(minutes=720 - 4 * (-16.9283 + ha) - eq)
    return utc.astimezone(MADEIRA)


def _y(month):
    """The year of that month's next (or current) occurrence."""
    today = datetime.datetime.now(MADEIRA).date()
    return today.year + (month < today.month)


def sunrise_now():
    """Today's and tomorrow's sunrise at Pico do Areeiro (the visitor asks about these, not the 1st of the month)."""
    today = datetime.datetime.now(MADEIRA).date()
    out = {}
    for key, d in (("today", today), ("tomorrow", today + datetime.timedelta(days=1))):
        t = areeiro_sunrise(d)
        slot = t.replace(second=0, microsecond=0) + datetime.timedelta(minutes=(30 - t.minute % 30) % 30 or 0)
        if slot <= t:
            slot += datetime.timedelta(minutes=30)
        out[key] = {"weekday": d.strftime("%A"), "sunrise": t.strftime("%H:%M"),
                    "summit_clear_horizon": (t - datetime.timedelta(minutes=6)).strftime("%H:%M"),
                    # slots start every 30 minutes; the model got "08:00 or 08:30" for an 08:17 sunrise (24 Oct)
                    "first_slot_after_sunrise": slot.strftime("%H:%M")}
    return out


def _slot_after(t):
    slot = t.replace(second=0, microsecond=0) + datetime.timedelta(minutes=(30 - t.minute % 30) % 30)
    return slot + datetime.timedelta(minutes=30) if slot <= t else slot


def sunrise_months():
    """{"November": "1st 07:25 (first slot after sunrise 07:30); 15th …; 30th …"} for the 12 months ahead."""
    import calendar
    today, out = datetime.datetime.now(MADEIRA).date(), {}
    for i in range(12):
        m = (today.month - 1 + i) % 12 + 1
        y = today.year + (today.month - 1 + i) // 12
        days = (1, 15, calendar.monthrange(y, m)[1])
        out[calendar.month_name[m]] = "; ".join(
            f"{d}{'st' if d in (1, 31) else 'th'} sunrise {areeiro_sunrise(datetime.date(y, m, d)):%H:%M} (first slot after "
            f"sunrise {_slot_after(areeiro_sunrise(datetime.date(y, m, d))):%H:%M})" for d in days)
    return out


def trail_facts(code: str, lang: str = "en") -> dict:
    """Facts about one trail: distance, time, difficulty, altitude, start/end, fee, tunnels/torch/exposure,
    trailhead coordinates, today's status, our page and the official page, plus curated notes."""
    lang = _lang(lang)
    c = _need_trail(code)
    t = _q("""SELECT t.*, ST_Y(trailhead::geometry) lat, ST_X(trailhead::geometry) lon, s.status, s.note
              FROM kb.trail t LEFT JOIN kb.trail_status s USING (code) WHERE code = %s""", (c,))[0]
    # bus timetables live in bus(), but the 'nobus' sentences carry the car-park and shuttle facts (Rabaçal ER105…)
    notes = _q("""SELECT topic, text, source_id FROM kb.fact WHERE subject = %s AND confirmed
                  AND (topic <> 'bus' OR id LIKE 'bus:%%:nobus:%%') ORDER BY id""", (c,))
    extra = [_pr1_car_extra()] if c == "PR1" and any(n["topic"] == "car" for n in notes) else []
    return {
        "code": t["code"], "name": t["name"], "status": t["status"], "status_note": _pick(t["note"], lang),
        "distance": t["distance_txt"], "duration": t["duration"], "difficulty": t["difficulty"],
        "altitude_m": [t["alt_min_m"], t["alt_max_m"]] if t["alt_min_m"] else None,
        "route_type": t["route_type"], "start": t["start_name"], "end": t["end_name"], "region": t["region"],
        "fee_eur": float(t["fee_eur"]) if t["fee_eur"] is not None else None,
        "fee_note": None if t["fee_eur"] is not None else "No IFCN fee for this trail.",
        # PR1's fee is not one number: hand the model the full tariff so a cost question gets all of it
        **({"fees": [{"label": _pick(f["label"], lang), "eur": float(f["amount_eur"])}
                     for f in _q("SELECT label, amount_eur FROM kb.fee WHERE applies_to = 'PR1' ORDER BY amount_eur DESC")]}
           if c == "PR1" else {}),
        # sunrise on the 1st of each month at Pico do Areeiro, Madeira time ±2 min (our sunrise page's computed
        # table) — a structured field because the model misread the prose note and invented December times
        # sunrise per month (1st / 15th / last day) with the first slot after it, computed (areeiro_sunrise): the
        # model did the slot arithmetic itself and got it wrong (8 Nov: "07:25 sunrise, the 07:30 slot is before it")
        **({"sunrise_by_month": sunrise_months(),
            "sunrise_today_tomorrow": sunrise_now(),
            "sunrise_note": "For today or tomorrow give sunrise_today_tomorrow (computed for that day). For another "
                            "month COPY the times and slots from sunrise_by_month, never estimate or compute one. "
                            "Which slot: to watch the sunrise from the viewpoint first, book the first slot after "
                            "sunrise as given there (slots every 30 minutes, 07:00–16:00); an earlier slot means "
                            "starting the walk in the dark with a headlamp. "
                            "The slot is only for walking onto PR1: the viewpoint by the car park is outside "
                            "the classified trail, so just watching the sunrise should not need a ticket "
                            "(no explicit official statement — say so)."}
           if c == "PR1" else {}),
        "tunnels": t["tunnels"], "torch_needed": {True: "yes", False: "no"}.get(t["torch"]), "exposure": t["exposure"],
        **({"panel_notes": _pick((t["extras"] or {}).get("notes"), lang)} if (t["extras"] or {}).get("notes") else {}),
        **({"ifcn_panel_warning": t["extras"]["ifcn_warning"].get("text_en")}
           if ((t["extras"] or {}).get("ifcn_warning") or {}).get("text_en") else {}),
        "tunnels_note": "tunnels/torch_needed/exposure null = no sourced data, not 'none'.",
        "trailhead": {"lat": t["lat"], "lon": t["lon"]},
        "page": _page(t["page_url"], lang), "official_page": t["official_url"],
        "notes": [{"topic": n["topic"], "text": _pick(n["text"], lang), "source": _source(n["source_id"])} for n in notes] + extra,
        "source": _source(t["source_id"]), "status_source": _source("ifcn_warnings"),
    }


# town and place centres for "near Funchal" (OpenStreetMap / Nominatim, 25 Oct 2026; parish or village centre)
TOWNS = {
    "Funchal": (32.64965, -16.90868),
    "Monte": (32.67634, -16.90379),
    "Câmara de Lobos": (32.64855, -16.97524),
    "Estreito de Câmara de Lobos": (32.6711, -16.97997),
    "Curral das Freiras": (32.72084, -16.96571),
    "Ribeira Brava": (32.67009, -17.06504),
    "Ponta do Sol": (32.68124, -17.10408),
    "Madalena do Mar": (32.70085, -17.13434),
    "Calheta": (32.72194, -17.17826),
    "Arco da Calheta": (32.7144, -17.14653),
    "Jardim do Mar": (32.73756, -17.21113),
    "Paul do Mar": (32.75477, -17.22724),
    "Prazeres": (32.75393, -17.20229),
    "Porto Moniz": (32.86696, -17.16663),
    "Seixal": (32.8257, -17.10664),
    "São Vicente": (32.80228, -17.04724),
    "Boaventura": (32.81996, -16.97352),
    "Ponta Delgada": (32.82821, -16.98745),
    "Santana": (32.80491, -16.8813),
    "Faial": (32.79081, -16.85165),
    "Porto da Cruz": (32.77251, -16.8286),
    "Machico": (32.72288, -16.76591),
    "Caniçal": (32.7391, -16.73931),
    "Santa Cruz": (32.68748, -16.79121),
    "Caniço": (32.65238, -16.84097),
    "Camacha": (32.67944, -16.84487),
    "Gaula": (32.67153, -16.81456),
    "Canhas": (32.69716, -17.11745),
    "Santo da Serra": (32.72423, -16.82053),
    "Encumeada": (32.72251, -17.0297),
    "Ribeiro Frio": (32.73962, -16.88694),
    "Pico do Areeiro": (32.73573, -16.92871),
    "Rabaçal": (32.76153, -17.13443),
    "Achada do Teixeira": (32.76533, -16.92085),
    "Paul da Serra": (32.76294, -17.09589),
    "Portela": (32.74699, -16.82581),
    "Queimadas": (32.7836, -16.90604),
    "Airport": (32.69896, -16.77303),
}
TOWN_ALIASES = {"aeroporto": "Airport", "aeroport": "Airport", "flughafen": "Airport", "lotnisko": "Airport",
                "arieiro": "Pico do Areeiro", "areeiro": "Pico do Areeiro", "santo antonio da serra": "Santo da Serra",
                # places that aren't towns (owner, 2026-12-04: "At my hotel in Garajau" was put in Câmara de Lobos)
                "garajau": "Caniço", "canico de baixo": "Caniço", "reis magos": "Caniço", "cristo rei": "Caniço",
                "praia formosa": "Funchal", "zona velha": "Funchal", "cabo girao": "Câmara de Lobos",
                "garachico": "Câmara de Lobos", "quinta grande": "Câmara de Lobos", "ribeira da janela": "Porto Moniz",
                "lugar de baixo": "Ponta do Sol"}


def _town(text):
    t = _plain(text or "")
    for alias, name in TOWN_ALIASES.items():
        if alias in t:
            return name
    hits = [n for n in TOWNS if _plain(n) in t]
    return max(hits, key=len) if hits else None


def find_trails(region: str | None = None, max_km: float | None = None, difficulty: str | None = None,
                no_vertigo: bool = False, has_tunnels: bool | None = None, open_only: bool = True,
                near_place: str | None = None, near_lat: float | None = None, near_lon: float | None = None,
                near_trail: str | None = None, exclude: str | None = None, limit: int = 8, lang: str = "en") -> dict:
    """Trails matching filters, e.g. alternatives when one is closed or full. region: summit|north|west|east|south.
    no_vertigo keeps only trails whose IFCN panel exposure is 'low'. near_place = a town or place the visitor names
    ("near Funchal", "from Machico", "close to Calheta"): ALWAYS use it for those, never a guessed region.
    near_lat/near_lon (or near_trail, a trail code: its trailhead, and that trail itself is left out) sorts by
    trailhead distance."""
    lang = _lang(lang)
    extra = {}
    if near_place:
        town = _town(near_place)
        if not town:
            raise ValueError(f"Unknown place '{near_place}'. Known places: {', '.join(TOWNS)}")
        near_lat, near_lon = TOWNS[town]
        region = None  # 25 Oct (test): "the easiest levada near Funchal" became region="west" → Lagoa do Vento
        extra["near"] = (f"{town}. km_from_point is a straight line from {town} to the trailhead, not the road distance "
                         "or travel time: if you give it, say \"in a straight line\"; never call it a driving distance.")
        if town == "Funchal":
            extra["by_bus"] = ("Which of these you can reach from Funchal by public bus, with the first bus there and the "
                               "last bus back: " + _page("https://levadinho-madeira.com/levadas-by-bus/", lang))
        if difficulty:
            unknown = [r["code"] for r in _q("SELECT code FROM kb.trail WHERE difficulty IS NULL ORDER BY code")]
            extra["difficulty_unknown"] = ("Visit Madeira gives no difficulty for " + ", ".join(unknown)
                                           + ": they are left out of a difficulty filter.")
    if near_trail:
        nt = _need_trail(near_trail)
        r = _q("SELECT ST_Y(trailhead::geometry) lat, ST_X(trailhead::geometry) lon FROM kb.trail WHERE code = %s", (nt,))[0]
        near_lat, near_lon, exclude = r["lat"], r["lon"], exclude or nt
    where, args = ["TRUE"], []
    if region:
        where.append("t.region = %s"); args.append(region.lower())
    if max_km is not None:
        where.append("t.distance_km <= %s"); args.append(max_km)
    if difficulty:
        where.append("t.difficulty ILIKE %s"); args.append(difficulty)
    if no_vertigo:
        where.append("t.exposure = 'low'")
    if has_tunnels is True:
        where.append("t.tunnels IS TRUE")
    if open_only and not _q("SELECT 1 FROM kb.trail_status WHERE status = 'OPEN' LIMIT 1"):
        # storm mode (owner, 2026-11-08): every trail closed → an empty list made the bot say "no easy levadas without
        # vertigo" and invent facts; planning questions get the trails, each with today's CLOSED status
        open_only = False
        extra["all_closed"] = ("Every classified trail is CLOSED today (IFCN). These trails are listed for planning a "
                               "later day: say once that they are closed today, then answer the question with them.")
    if open_only:
        where.append("s.status = 'OPEN'")
    if exclude:
        ex = resolve_trail(exclude)
        if ex:
            where.append("t.code <> %s"); args.append(ex)
    order = "t.code"
    dist = "NULL::float"
    if near_lat is not None and near_lon is not None:
        dist = "ST_Distance(t.trailhead, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography) / 1000"
        args = [near_lon, near_lat] + args
        order = "km"
    rows = _q(f"""SELECT t.code, t.name, t.region, t.distance_txt, t.duration, t.difficulty, t.exposure, t.tunnels,
                         t.fee_eur, t.page_url, s.status, s.note, {dist} AS km
                  FROM kb.trail t JOIN kb.trail_status s USING (code)
                  WHERE {' AND '.join(where)} ORDER BY {order} LIMIT %s""", args + [max(1, min(limit, 40))])
    far, reach = [], NEAR_KM
    if near_lat is not None and near_lon is not None:   # "nearby" means nearby: trailheads within NEAR_KM only
        # alternatives to one trail: widen to NEAR_KM_ALT when fewer than 3 are that close (1 Nov test: PR8 full →
        # only PR5 within 15 km, so the bot said "PR8 is the only walk in the east")
        reach = NEAR_KM_ALT if near_trail and sum(1 for r in rows if r["km"] is not None and r["km"] <= NEAR_KM) < 3 else NEAR_KM
        far = [r for r in rows if r["km"] is not None and r["km"] > reach]
        rows = [r for r in rows if r["km"] is None or r["km"] <= reach]
    if region and len(rows) < 3:
        extra["region_note"] = (f"Only {len(rows)} open trail(s) carry the '{region}' label, a broad one. For alternatives "
                                "near a trail call find_trails(near_trail=CODE); near a town, near_place.")
    return {**({"note": f"Only trails whose start is within {reach} km are listed."} if far else {}), **extra,
            "trails": [{"code": r["code"], "name": r["name"], "status": r["status"],
                        **({"note": _pick(r["note"], lang)} if r["status"] != "OPEN" and r["note"] else {}),
                        "region": r["region"], "distance": r["distance_txt"], "duration": r["duration"],
                        "difficulty": r["difficulty"], "exposure": r["exposure"], "tunnels": r["tunnels"],
                        "fee_eur": float(r["fee_eur"]) if r["fee_eur"] is not None else None,
                        **({"km_from_point": round(r["km"], 1)} if r["km"] is not None else {}),
                        "page": _page(r["page_url"], lang)} for r in rows],
            "source": {"facts": _source("visitmadeira"), "status": _source("ifcn_warnings"),
                       "exposure": _source("ifcn_panels")}}


NEAR_KM = 15
NEAR_KM_ALT = 25

FEE_TOPICS = {"fees": ("fees_booking",), "booking": ("fees_booking",), "refunds": ("refunds",),
              "sold_out": ("sold_out",), "one_way": ("one_way", "getting_back"), "fines": ("fees_booking",)}


def fees_and_rules(topic: str | None = None, lang: str = "en") -> dict:
    """Trail fees, multi-day rates, exemptions and fines (exact amounts), plus the rules for booking, refunds,
    one-way PR1, and what to do when a trail is SOLD OUT / fully booked / has no slots left.
    topic: fees | booking | refunds | sold_out | one_way | fines (default: all)."""
    lang = _lang(lang)
    topics = FEE_TOPICS.get((topic or "").lower(), ("fees_booking", "refunds", "sold_out", "one_way", "getting_back"))
    fees = _q("SELECT * FROM kb.fee ORDER BY amount_eur DESC")
    if topic == "fines":
        fees = [f for f in fees if f["item"].startswith("fine")]
    # which trails SIMplifica sells comes first: the bot cuts a result at 12,000 characters, and with ORDER BY id the
    # "PR3/PR4/PR23 are not on SIMplifica" rule sat at character 12,066 (28 Oct: "book PR3?" → "yes, mandatory")
    rules = _q("""SELECT topic, text, source_id FROM kb.fact WHERE topic = ANY(%s) AND confirmed
                  ORDER BY id NOT LIKE 'scope:%%', array_position(%s, topic), id""", (list(topics), list(topics)))
    return {"fees": [{"item": f["item"], "what": _pick(f["label"], lang), "eur": float(f["amount_eur"]),
                      **({"max_eur": f["conditions"]["max_eur"]} if (f["conditions"] or {}).get("max_eur") else {}),
                      "applies_to": f["applies_to"], **({"conditions": f["conditions"]} if f["conditions"] else {}),
                      "source": _source(f["source_id"])} for f in fees] if topic not in ("refunds", "sold_out", "one_way") else [],
            "rules": [{"topic": r["topic"], "text": _pick(r["text"], lang), "source": _source(r["source_id"])} for r in rules],
            "booking_url": _source("simplifica")["url"]}


DAYS_FOR = {"mon_fri": ("daily", "mon_fri"), "sat": ("daily", "sat", "sat_sun", "sat_sun_hol"),
            "sun_hol": ("daily", "sun_hol", "sat_sun", "sat_sun_hol")}
MARKS = {"T": "change bus", "PE": "school term only", "PNE": "school holidays only"}


def _day_type(day):
    if not day:
        return None, None
    d = day.lower()
    if d in DAYS_FOR:
        return d, None
    try:
        date = datetime.date.fromisoformat(day)
    except ValueError:
        wd = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6, "today": None, "tomorrow": None}
        key = d[:3] if d[:3] in wd else d
        if key not in wd:
            raise ValueError("day: YYYY-MM-DD, today, tomorrow, a weekday name, mon_fri, sat or sun_hol") from None
        today = datetime.datetime.now(MADEIRA).date()
        if wd[key] is None:
            date = today + datetime.timedelta(days=1 if key == "tomorrow" else 0)
        else:
            date = today + datetime.timedelta(days=(wd[key] - today.weekday()) % 7)
    return ("mon_fri" if date.weekday() < 5 else "sat" if date.weekday() == 5 else "sun_hol"), date


_WD = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
DAY_NAMES = {"daily": "Every day", "mon_fri": "Monday to Friday", "sat": "Saturdays", "sun_hol": "Sundays and holidays",
             "sat_sun": "Saturdays and Sundays", "sat_sun_hol": "Saturdays, Sundays and holidays"}


# operators' phone numbers as SIGA prints them ("Em caso de inconveniência com os horários e carreiras, contatar",
# siga.madeira.gov.pt, checked 24 Nov 2026); keys are matched inside kb.bus_trip.operator, lower case
OPERATOR_PHONE = {"cam": "+351 291 201 151", "rodoeste": "+351 291 220 148", "horários do funchal": "+351 291 705 555"}


_STOPS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bot", "bus_stops.json")
_STOPS = None


def _boarding_known(r):
    """True when bot/bus_stops.json has a located boarding point for this trip's first stop and line (as brain._boarding)."""
    global _STOPS
    if _STOPS is None:
        try:
            _STOPS = [s for s in json.load(open(_STOPS_FILE, encoding="utf-8"))
                      if s.get("board", True) and s.get("lat") is not None]
        except (OSError, ValueError):
            _STOPS = []
    return any(s["operator"] == r["operator"] and s["kb_stop"] == r["from_stop"] and r["line"] in s.get("lines", [r["line"]])
               for s in _STOPS)


def _timetable(rows):
    """One line per leg, route and day type with EVERY departure, e.g. 'there · CAM 113 (new no. 702) Funchal → Baía
    d'Abra · Monday to Friday: 07:30→08:50, 11:00→12:30 (change bus at Machico), …'. Copy these lines as they are."""
    groups = {}
    for r in rows:
        line = r["line"] + (f" (new no. {r['new_line']})" if r["new_line"] else "")
        key = (r["leg"] or "line", r["operator"], line, r["from_stop"], r["to_stop"], r["days"])
        marks = [MARKS.get(m, m) + (f" at {r['change_at']}" if m == "T" and r["change_at"] else "") for m in r["marks"]]
        groups.setdefault(key, []).append(r["dep"].strftime("%H:%M") + (f"→{r['arr'].strftime('%H:%M')}" if r["arr"] else "")
                                          + (f" ({', '.join(marks)})" if marks else ""))
    order = list(DAY_NAMES)
    return [f"{leg} · {op} {line} {a} → {b} · {DAY_NAMES[d]}: " + ", ".join(sorted(deps))
            for (leg, op, line, a, b, d), deps in sorted(groups.items(), key=lambda kv: (kv[0][0] != "there", kv[0][3], order.index(kv[0][5])))]


def bus(trail: str | None = None, from_stop: str | None = None, to_stop: str | None = None, day: str | None = None,
        lang: str = "en") -> dict:
    """Printed bus trips — call this for EVERY public-transport question, not only trails: it also holds the
    island's town-to-town lines (Rodoeste west, CAM east/north, Horários do Funchal interurban: Funchal, Machico,
    Faial, Porto da Cruz, Santana, Porto Moniz, Calheta, Paul do Mar, Ponta do Pargo, São Vicente, Monte, Curral
    das Freiras…). Use trail='PR8', or from_stop/to_stop (partial names are fine).
    day: YYYY-MM-DD, today, tomorrow, a weekday, mon_fri, sat or sun_hol (public holidays run the sun_hol timetable).
    Lists every printed trip; also the notes our pages give (no bus at the start, take a taxi from Santana…).
    An empty trips list means our sheets show no bus for that pair: say so and suggest a taxi."""
    lang = _lang(lang)
    where, args = ["TRUE"], []
    code = None
    if trail:
        code = _need_trail(trail)
        where.append("trail_code = %s"); args.append(code)
        # the trail's own name is not a stop (1 Nov test: trail=PR10, to_stop="Levada do Furado" → 0 trips → "no bus")
        from_stop = None if from_stop and resolve_trail(from_stop) == code else from_stop
        to_stop = None if to_stop and resolve_trail(to_stop) == code else to_stop
    if from_stop:
        where.append("from_stop ILIKE '%%' || %s || '%%'"); args.append(from_stop)
    if to_stop:
        where.append("to_stop ILIKE '%%' || %s || '%%'"); args.append(to_stop)
    if not (trail or from_stop or to_stop):
        raise ValueError("Give a trail, or from_stop and/or to_stop.")
    dtype, date = _day_type(day)
    if dtype:
        where.append("days = ANY(%s)"); args.append(list(DAYS_FOR[dtype]))
    date = date or datetime.datetime.now(MADEIRA).date()
    where.append("(valid_from IS NULL OR valid_from <= %s) AND (valid_to IS NULL OR valid_to >= %s)")
    args += [date, date]
    rows = _q(f"""SELECT operator, line, new_line, from_stop, to_stop, dep, arr, days, marks, change_at, leg, source_id,
                         array_agg(DISTINCT trail_code ORDER BY trail_code) trails
                  FROM kb.bus_trip WHERE {' AND '.join(where)}
                  GROUP BY operator, line, new_line, from_stop, to_stop, dep, arr, days, marks, change_at, leg, source_id
                  ORDER BY leg, from_stop, days, dep""", args)
    # the same physical trip can be in both a curated sheet ("Santana network") and a transcribed line (801):
    # keep one row per (from, to, dep, days, leg), preferring the one with the printed line number
    seen = {}
    for r in rows:
        k = (r["from_stop"], r["to_stop"], r["dep"], r["days"])
        if k not in seen or (not (seen[k]["line"] or "")[:1].isdigit() and (r["line"] or "")[:1].isdigit()):
            seen[k] = r
    rows = list(seen.values())
    if not rows and code and (from_stop or to_stop):  # a stop filter that matches none of the trail's buses
        res = bus(trail=code, day=day, lang=lang)
        if res.get("trips"):
            return {"note": f"No trip of {code} matches {' → '.join(x for x in (from_stop, to_stop) if x)}; these are all of {code}'s buses:", **res}
    if not rows and not code:
        guess = resolve_trail(to_stop or "") or resolve_trail(from_stop or "")
        if guess:  # "São Lourenço" is PR8, whose stop is Baía d'Abra
            res = bus(trail=guess, day=day, lang=lang)
            if from_stop and to_stop:  # the trail's buses must still go to/from the other end the visitor named
                to_trail = resolve_trail(to_stop or "") == guess
                other, leg = _plain(from_stop if to_trail else to_stop), "there" if to_trail else "back"
                res["trips"] = [t for t in res["trips"] if t["leg"] == leg
                                and (other in _plain(t["from"]) or other in _plain(t["to"]))]
                res["timetable"] = [x for x in res["timetable"] if x.startswith(leg) and other in _plain(x)]
            if res["trips"]:
                named = to_stop if resolve_trail(to_stop or "") == guess else from_stop
                return {"note": f"'{named}' is trail {guess}, not a stop name: these are the buses to and from its "
                                f"start and end. Answer with them; never say there is no (direct) bus.", **res}
            return {"trips": [], "timetable": [], "note": f"No bus between {from_stop} and {to_stop} in our data: say so "
                    "and suggest a taxi (see the transport tool).",
                    "notes": [_pick(n["text"], lang) for n in _q("SELECT text FROM kb.fact WHERE topic = 'bus' AND subject IS NULL ORDER BY id")],
                    "source": [_source("siga")]}
        # a place with no timed column of its own (e.g. Lombo Galego) appears only in the sheets'
        # observations ("Via Lº Galego", "ends at Lombo Galego"): offer those trips, without a time there
        place = to_stop or from_stop
        w2, a2 = ["EXISTS (SELECT 1 FROM unnest(marks) m WHERE m ILIKE '%%' || %s || '%%')"], [place]
        if from_stop and to_stop:
            other = from_stop if place == to_stop else to_stop
            w2.append("(from_stop ILIKE '%%' || %s || '%%' OR to_stop ILIKE '%%' || %s || '%%')")
            a2 += [other, other]
        if dtype:
            w2.append("days = ANY(%s)"); a2.append(list(DAYS_FOR[dtype]))
        obs_rows = _q(f"""SELECT operator, line, new_line, from_stop, to_stop, dep, arr, days, marks, change_at, leg, source_id
                          FROM kb.bus_trip WHERE {' AND '.join(w2)}
                          ORDER BY from_stop, days, dep""", a2)
        if obs_rows:
            seen, uniq = set(), []
            for r in obs_rows:
                k = (r["line"], r["from_stop"], r["dep"], r["days"])
                if k not in seen:
                    seen.add(k); uniq.append(r)
            return {"note": f"No stop named '{place}' has printed times, but these trips serve it per the "
                            f"timetable's observations (no exact time there; book serviço-a-pedido trips by "
                            f"16:00 the previous working day):",
                    "trips": [{"operator": r["operator"], "line": r["line"], "from": r["from_stop"],
                               "to": r["to_stop"], "dep": r["dep"].strftime("%H:%M"),
                               "arr": r["arr"].strftime("%H:%M") if r["arr"] else None, "days": r["days"],
                               "obs": [m for m in r["marks"]][:3]} for r in uniq[:12]],
                    "caveat": "Times as printed on the operators' timetables; intermediate stops are approximate.",
                    "source": [_source(s) for s in sorted({r["source_id"] for r in obs_rows})]}

        # a place in a town ("Funchal market", 2026-10-26: the bot then said "no direct buses"): retry with the word
        # of it that is a stop, and have the answer give those buses plus the walk from the stop
        def is_stop(name, exact=False):
            if exact:  # the word IS a stop's whole name ("Funchal"), not part of one ("Achada" in "Eira Achada")
                return bool(_q("SELECT 1 FROM kb.bus_trip WHERE kb.unaccent_i(from_stop) ILIKE kb.unaccent_i(%s) "
                               "OR kb.unaccent_i(to_stop) ILIKE kb.unaccent_i(%s) LIMIT 1", (name, name)))
            return bool(_q("SELECT 1 FROM kb.bus_trip WHERE from_stop ILIKE '%%' || %s || '%%' "
                           "OR to_stop ILIKE '%%' || %s || '%%' LIMIT 1", (name, name)))

        def is_place(name):  # a trailhead or a taxi town is a place of its own ("Achada do Teixeira"), not a town + spot
            return bool(_q("SELECT 1 FROM kb.trail WHERE kb.unaccent_i(start_name) ILIKE '%%' || kb.unaccent_i(%s) || '%%' "
                           "OR kb.unaccent_i(end_name) ILIKE '%%' || kb.unaccent_i(%s) || '%%' UNION ALL "
                           "SELECT 1 FROM kb.transport WHERE kb.unaccent_i(town) ILIKE kb.unaccent_i(%s) LIMIT 1", (name, name, name)))

        def town_of(name):
            if not name or is_stop(name) or is_place(name):
                return None
            return next((w for w in sorted(re.findall(r"[^\W\d_][\w'-]{3,}", name), key=len, reverse=True)
                         if is_stop(w, exact=True)), None)
        nf, nt = town_of(from_stop), town_of(to_stop)
        if nf or nt:
            res = bus(from_stop=nf or from_stop, to_stop=nt or to_stop, day=day, lang=lang)
            if res.get("trips"):
                said = " and ".join(f"'{o}' is served by the stop '{n}'" for o, n in ((from_stop, nf), (to_stop, nt)) if n)
                return {"note": f"No stop has that exact name: {said}. Answer with these buses and say the visitor "
                                "walks (or takes a taxi) between that stop and the place; for the place itself call "
                                "place / places. Never say there is no bus.", **res}
    # in day-type then time order (8 Nov test: an unsorted list came out as "08:10 → 09:35 and 17:28 → 19:20")
    DORDER = {"daily": 0, "mon_fri": 1, "sat": 2, "sat_sun": 3, "sat_sun_hol": 3, "sun_hol": 4}
    rows = sorted(rows, key=lambda r: (str(r["leg"] or ""), DORDER.get(r["days"], 9), r["dep"]))
    out = {"trips": [{"leg": r["leg"], "operator": r["operator"],
                      "line": r["line"] + (f" (new no. {r['new_line']})" if r["new_line"] else ""),
                      "from": r["from_stop"], "to": r["to_stop"], "dep": r["dep"].strftime("%H:%M"),
                      "arr": r["arr"].strftime("%H:%M") if r["arr"] else None, "days": r["days"],
                      **({"marks": [MARKS.get(m, m) + (f" at {r['change_at']}" if m == "T" and r["change_at"] else "")
                                    for m in r["marks"]]} if r["marks"] else {}),
                      **({"for_trails": r["trails"]} if not code else {})} for r in rows],
           "timetable": _timetable(rows),
           "days_key": {"daily": "every day", "mon_fri": "Monday to Friday", "sat": "Saturdays", "sun_hol": "Sundays and holidays",
                        "sat_sun": "Saturdays and Sundays", "sat_sun_hol": "Saturdays, Sundays and holidays"},
           **({"for_day": f"{_WD[date.weekday()]} {date.isoformat()}: the {DAY_NAMES[dtype]} timetable applies, so EVERY "
                          "trip listed here runs that day"} if rows and dtype and day and day.lower() not in DAYS_FOR else {}),
           "caveat": "Times as printed on the operators' timetables (SIGA / Horários do Funchal); times at intermediate "
                     "stops are approximate. No buses on 25 December.",
           "source": [_source(s) for s in sorted({r["source_id"] for r in rows})] or [_source("siga")]}
    fares = _q("""SELECT DISTINCT f.label, f.amount_eur, f.conditions, f.source_id FROM kb.fee f
                  WHERE f.item LIKE 'bus%%' AND EXISTS (SELECT 1 FROM unnest(%s::text[]) l WHERE f.applies_to ILIKE '%%' || l || '%%')""",
               (sorted({r["line"] for r in rows}),))
    if fares:
        out["fares"] = [{"what": _pick(f["label"], lang), "eur": float(f["amount_eur"]),
                         **({"note": f["conditions"].get("note")} if f["conditions"] else {}), "source": _source(f["source_id"])}
                        for f in fares]
    if not rows and not code:  # no trip: the general bus notes (no bus in our data → taxi; before the first buses…)
        out["notes"] = [_pick(n["text"], lang) for n in _q("SELECT text FROM kb.fact WHERE topic = 'bus' AND subject IS NULL ORDER BY id")]
    if code:
        t = _q("SELECT name, start_name, end_name, route_type FROM kb.trail WHERE code = %s", (code,))[0]
        out["trail"] = {"code": code, "name": t["name"], "starts_at": t["start_name"], "ends_at": t["end_name"],
                        "route_type": t["route_type"]}
        notes = _q("SELECT text FROM kb.fact WHERE topic = 'bus' AND subject = %s ORDER BY id", (code,))
        out["notes"] = [_pick(n["text"], lang) for n in notes]
        if not rows and not notes:
            out["notes"] = ["We have no bus times for this trail. Say exactly that (not that no bus exists: 1 Nov test, 'there is "
                            "no bus to Levada do Rei') and suggest a taxi (see the transport tool)."]
    if code in ("PR1", "PR1.2") or "achada" in _plain(f"{from_stop or ''} {to_stop or ''}"):
        out["notes"] = _achada_notes(lang) + out.get("notes", [])
    # 24 Nov real chat: "where do I catch it in Funchal? the address?" → invented "the bus station", then a dead end.
    # Stops located in bot/bus_stops.json get a map link from the bot; for the others, say where to find the stop.
    unknown = [r for r in rows if not _boarding_known(r)]
    if unknown:
        where = sorted({f"{r['operator']} {r['line']} at {r['from_stop']}" for r in unknown})[:4]
        ops = sorted({r["operator"] for r in unknown if r["operator"]})
        contacts = " or ".join(f"call {o} on {OPERATOR_PHONE[o.lower()]}" for o in ops if o.lower() in OPERATOR_PHONE)
        out["boarding_stop"] = ("The exact stop where you board is not on the printed timetable (" + "; ".join(where) +
                                "): check the official timetable site, siga.madeira.gov.pt/horarios (it has a journey "
                                "planner)" + (f", or {contacts}" if contacts else "") + ".")
        # 24 Nov regression (bus-after-hike-thursday-en): "where is the nearest bus station?" got ONLY this line, no
        # buses, and the next turn lost the thread: the trips stay the answer, this line is added to them
        out["boarding_stop_rule"] = ("Answer with the trips as usual. If the visitor asks where exactly to board (a stop, "
                                     "terminal, station or address), ADD boarding_stop in one line after the trips. "
                                     "Never name a stop, terminal, station or street yourself.")
    if rows and "for_day" not in out:  # 1 Nov (live chat + test): "Monday to Friday" was read as "no bus on Monday"
        now = datetime.datetime.now(MADEIRA).date()
        today = "mon_fri" if now.weekday() < 5 else "sat" if now.weekday() == 5 else "sun_hol"
        out["today"] = f"Today is {_WD[now.weekday()]}: the trips marked {', '.join(DAY_NAMES[d] for d in DAYS_FOR[today] if any(r['days'] == d for r in rows)) or 'for other days only'} run today"
    return out


def _achada_notes(lang):
    """28 Oct (morning test): "back from Achada do Teixeira to Funchal?" got the Pico do Areeiro bus from the Radar
    roundabout, a stop the walker isn't at. No bus serves Achada; the Santana taxis do the pick-ups there."""
    fact = _q("SELECT text FROM kb.fact WHERE id = 'pr1:transport:3'")
    taxi = _q("SELECT name, phone FROM kb.transport WHERE kind = 'taxi' AND town = 'Santana' ORDER BY id LIMIT 1")
    notes = [_pick(fact[0]["text"], lang)] if fact else []
    if taxi:
        notes.append(f"Getting back from Achada do Teixeira (where the full PR1 ends, and where PR1.2 starts) is by taxi: "
                     f"pick-ups there are done by {taxi[0]['name']} ({', '.join(taxi[0]['phone'])}). The Pico do Areeiro "
                     "bus leaves from the Radar roundabout at Pico do Areeiro: it only helps after the short Areeiro ↔ "
                     "Pedra Rija walk, never from Achada do Teixeira.")
        # 3 Nov real chat / 8 Nov test: "other places the taxi can take us for a bus to Funchal?" → "no other"
        notes.append("Taxi from Achada do Teixeira to a bus to Funchal: Santana (the nearest, few buses) or Machico "
                     "(buses to Funchal about every hour until the evening, every day): for times call "
                     "bus(from_stop='Machico', to_stop='Funchal'). Never say there is no other place.")
    return notes


def _ranks_for(place):
    """Taxi ranks for a place: ranks in that town, or printed on the panels of trails starting/ending there."""
    ends = [r["code"] for r in _q("""SELECT code FROM kb.trail WHERE kb.unaccent_i(start_name) ILIKE '%%' || kb.unaccent_i(%s) || '%%'
                                      OR kb.unaccent_i(end_name) ILIKE '%%' || kb.unaccent_i(%s) || '%%'""", (place, place))]
    code = resolve_trail(place)
    if code and code not in ends and not _q("SELECT 1 FROM kb.transport WHERE kb.unaccent_i(town) ILIKE '%%' || kb.unaccent_i(%s) || '%%'", (place,)):
        ends.append(code)
    return _q("""SELECT * FROM kb.transport WHERE kind = 'taxi' AND (kb.unaccent_i(town) ILIKE '%%' || kb.unaccent_i(%s) || '%%'
                 OR trails && %s) ORDER BY id""", (place, ends))


def transport(pickup: str | None = None, destination: str | None = None, trail: str | None = None) -> dict:
    """Taxis for a trip: the ranks serving the PICK-UP place (a town, or a trailhead such as Achada do Teixeira or
    Rabaçal: the ranks printed on IFCN's panels there) and the DESTINATION town, plus the island-wide contacts Visit
    Madeira lists, the rules for taxis and transfers (metered fares, no quoted prices) and, for a trailhead, how to get
    back from there. trail = the ranks on that trail's panels. PR1 is one-way and ends at Achada do Teixeira: after
    PR1, "back to the car (park) at Areeiro" is pickup='Achada do Teixeira', destination='Pico do Areeiro'. A car parked
    at one end of a linear trail and a taxi back to the other end: pickup = where they finish (the trail), destination
    = the trail's other end; never put a town the visitor didn't name."""
    out, seen = [], set()

    def add(rows, role):
        for r in rows:
            # one rank, one row: Táxis Funchal and the island-wide "Táxis Madeira" share +351 291 764 476
            if r["id"] not in seen and tuple(r["phone"] or ()) not in seen:
                seen.add(r["id"]); seen.add(tuple(r["phone"] or ()))
                out.append({"name": r["name"], "town": r["town"], "phone": r["phone"], "role": role,
                            **({"booking_url": r["url"]} if r["url"] else {}),
                            **({"printed_on_panels_of": r["trails"]} if r["trails"] else {}), "source": _source(r["source_id"])})
    if pickup:
        add(_ranks_for(pickup), f"serves the pick-up place ({pickup})")
    if trail:
        add(_q("SELECT * FROM kb.transport WHERE kind = 'taxi' AND %s = ANY(trails)", (_need_trail(trail),)), f"printed on the {trail} panels")
    # a trailhead pick-up (a trailhead name, or a trail named as the place: "Vereda do Fanal") is served only by its own
    # ranks; the destination's ranks don't pick up there (8 Nov test: Fanal pick-up got Táxis Funchal and AITRAM)
    at_trail = bool(pickup) and (bool(resolve_trail(pickup)) or bool(_q(
        "SELECT 1 FROM kb.trail WHERE kb.unaccent_i(start_name) ILIKE '%%' || kb.unaccent_i(%s) || '%%' "
        "OR kb.unaccent_i(end_name) ILIKE '%%' || kb.unaccent_i(%s) || '%%'", (pickup, pickup)))) and not _q(
        "SELECT 1 FROM kb.transport WHERE kb.unaccent_i(town) ILIKE kb.unaccent_i(%s)", (pickup,))   # a town is no trailhead
    if destination and not (at_trail and out):
        add(_ranks_for(destination), f"serves the destination ({destination})")
    if not (pickup or destination or trail):
        add(_q("SELECT * FROM kb.transport WHERE kind = 'taxi' ORDER BY id"), "taxi rank")
    if not (at_trail and out):   # island-wide contacts don't do trailhead pick-ups either
        add(_q("SELECT * FROM kb.transport WHERE kind = 'taxi_island' ORDER BY id"), "island-wide")
    facts = _q("SELECT text, source_id FROM kb.fact WHERE topic IN ('taxi', 'transfer') ORDER BY id")
    res = {"taxis": out, "rules": [{"text": _pick(f["text"], "en"), "source": _source(f["source_id"])} for f in facts]}
    # a trail starting or ending at the pick-up/destination place (PR1 starts at Areeiro, ends at Achada do Teixeira):
    # how to get back from its end
    places = [p for p in (pickup, destination) if p]
    codes = sorted({r["code"] for p in places for r in _q(
        """SELECT code FROM kb.trail WHERE kb.unaccent_i(start_name) ILIKE '%%' || kb.unaccent_i(%s) || '%%'
           OR kb.unaccent_i(end_name) ILIKE '%%' || kb.unaccent_i(%s) || '%%'""", (p, p))} | ({_need_trail(trail)} if trail else set()))
    back = _q("""SELECT DISTINCT ON (id) id, subject, text, source_id FROM kb.fact WHERE topic = 'getting_back' AND confirmed
                 AND (subject = ANY(%s) OR """ + " OR ".join(["kb.unaccent_i(text->>'en') ILIKE '%%' || kb.unaccent_i(%s) || '%%'"] * len(places) or ["FALSE"])
              + ") ORDER BY id", [codes] + places)
    car = _q("SELECT text, source_id FROM kb.fact WHERE topic = 'car' AND subject = ANY(%s) ORDER BY id", (codes,)) \
        if any("areeiro" in _plain(p) or "arieiro" in _plain(p) for p in places) else []
    if car:
        res["driving_up"] = [{"text": _pick(c["text"], "en"), "source": _source(c["source_id"])} for c in car]
        res["driving_up"].append(_pr1_car_extra())
    if back:
        res["getting_back"] = [{"trail": b["subject"], "text": _pick(b["text"], "en"), "source": _source(b["source_id"])} for b in back]
    if pickup and destination:
        # 8 Nov test: "PR1 on Sunday from Funchal?" → transport only → "there is no public bus to Pico do Areeiro" (false)
        try:
            b = bus(from_stop=pickup, to_stop=destination)
            trips = [t for t in b.get("trips") or [] if t.get("dep")]
        except Exception:  # noqa: BLE001
            trips = []
        if trips:
            days = {}
            for t in trips:
                days.setdefault(t["days"], []).append(f"{t['dep']}→{t['arr'] or '?'} ({t['operator']} {t['line']})")
            res["bus_for_this_trip"] = {"trips": {b["days_key"].get(k, k): v for k, v in days.items()},
                                        "rule": "There IS a bus for this trip: give it first, then taxis. Never say there is no bus."}
    if any("achada" in _plain(p) for p in places):
        res["bus_after_taxi"] = ("A taxi from Achada do Teixeira can take you to a bus to Funchal: Santana (the nearest, few "
                                 "buses) or Machico (buses to Funchal about every hour until the evening, every day; times: "
                                 "bus(from_stop='Machico', to_stop='Funchal')). Never say Santana is the only option.")
    trailhead = at_trail
    res["note"] = (("A pick-up at a trailhead is done only by the ranks that serve the pick-up place: give only those, not "
                    "the destination's. " if trailhead else
                    "Give the ranks serving the pick-up place first (call them and the destination's, compare quotes). ")
                   + "For what the ride costs call taxi_prices; never quote a fare it didn't return.")
    # pick-up = destination (2026-10-26: "back to the car park at Arieiro" after PR1 became Areeiro → Areeiro)
    if pickup and destination and (_plain(pickup) in _plain(destination) or _plain(destination) in _plain(pickup)):
        res["note"] = (f"Pick-up and destination are both '{destination}': the visitor is going BACK there from where "
                       "the walk ends. After PR1 (one-way) that is Achada do Teixeira: call again with "
                       "pickup='Achada do Teixeira'. For another walk, use the place where it ends. " + res["note"])
    return res


TAXI_ROUTES = os.environ.get("TAXI_ROUTES") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                            "bot", "taxi_routes.json")


def _plain(s):
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFKD", (s or "").lower()) if not unicodedata.combining(ch))


def _share(r, people):
    people = int(people)
    if people > 10:
        return f"{people} people need more than one vehicle: ask when booking"
    eur = r["car_eur"] if people <= 4 or not r.get("van_eur") else r["van_eur"]
    if people > 4 and not r.get("van_eur"):
        return f"{people} people need a van or two cars: ask the price when booking"
    return f"{'car' if people <= 4 else 'van'} €{eur} ÷ {people} = about €{eur / people:.2f} each".replace(".00 each", " each")


def _santana_rule():
    """The number in the result itself (11 Nov real chat: "for the numbers call transport" reached the visitor as
    "call the transport tool")."""
    taxi = _q("SELECT name, phone FROM kb.transport WHERE kind = 'taxi' AND town = 'Santana' ORDER BY id LIMIT 1")
    if taxi:
        return (f"Pick-ups at Achada do Teixeira are done by {taxi[0]['name']} ({', '.join(taxi[0]['phone'])}): give "
                "this number whenever the visitor wants to book or arrange that taxi.")
    return "Pick-ups at Achada do Teixeira are done by the Santana taxis."


def taxi_prices(pickup: str | None = None, destination: str | None = None, people: int | None = None) -> dict:
    """What a taxi costs on the routes a local driver has priced (owner, 2026-10-24): Funchal ↔ Pico do Areeiro,
    Funchal ↔ Ribeiro Frio, the PR1 package (hotel → Pico do Areeiro, collected at Achada do Teixeira at a set time)
    and the Ribeiro Frio → Pico do Areeiro → Achada do Teixeira → Funchal day (Balcões + PR1). Call it whenever the
    visitor asks what a taxi, a ride or a taxi plan costs. PR1 is one-way and ends at Achada do Teixeira, so after
    PR1 "back to the car (park) at Areeiro" is pickup='Achada do Teixeira', destination='Pico do Areeiro' (keep the
    pick-up the conversation already gave). Prices are per vehicle and INDICATIVE: car up to 4 people,
    van 5–10 (+20%); the fare is agreed when booking. people = the group size if the visitor gave it (adds the share
    per person). A route without a price → the metered-fare wording."""
    import json
    try:
        cfg = json.load(open(TAXI_ROUTES, encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {"routes": []}
    p, d = _plain(pickup), _plain(destination)

    def hit(keys, text):
        return any(_plain(k) in text for k in keys)
    rows = [r for r in cfg["routes"] if (not p or hit(r["from"], p)) and (not d or hit(r["to"], d))]
    exact = bool(rows) and bool(p or d)
    known_p = not p or any(hit(r["from"], p) for r in cfg["routes"])
    known_d = not d or any(hit(r["to"], d) for r in cfg["routes"])
    if not exact and known_p and known_d:  # places we price, other combination: show the priced routes to pick from
        rows = [r for r in cfg["routes"] if r.get("car_eur") or r.get("shared_pp_eur")]
    elif not exact:
        # a place no route covers (8 Nov test: "Fanal → Funchal" got the Funchal → Areeiro price as "para o Funchal")
        rows = []
    # a route with a usual shared-ride price (Achada → Areeiro, 2026-10-26: the bot said "metered" and left it out)
    routes = [{"route": r["label"], "car_up_to_4_eur": r.get("car_eur"),
               **({"van_5_to_10_eur": r["van_eur"]} if r.get("van_eur") else {}),
               **({"note": r["note"]} if r.get("note") else {}),
               **({"shared_ride_per_person_eur": r["shared_pp_eur"], "shared_ride": r.get("shared_note", "")}
                  if r.get("shared_pp_eur") else {}),
               "price": ("indicative" if r.get("car_eur") else
                         "a shared ride usually costs about €" + r["shared_pp_eur"] + " per person (give this figure); "
                         "a whole taxi is metered, ask for a quote" if r.get("shared_pp_eur") else
                         "no price yet: metered, ask for a quote"),
               **({"for_your_group": _share(r, people)} if people and r.get("car_eur") else {})} for r in rows]
    res = {"routes": routes, "matched_the_trip": exact,
           "rules": ["Prices are per vehicle, not per person; when the visitor gave the group size, give for_your_group.",
                     "Always say the price is indicative and that the fare is agreed when booking (most are a local driver's prices; a route's note says when it is a hiker's report instead).",
                     _santana_rule(),
                     "Achada do Teixeira → Pico do Areeiro: a shared ride with other hikers usually costs about €15–20 per person."],
           "source": {"name": "Indicative prices: a local taxi driver, and hikers' reports where noted", "url": None}}
    if not exact and rows:
        res["note"] = "No priced route matches this trip exactly: use one of these only if it IS the visitor's trip; otherwise taxis are metered, ask for a quote."
    elif not exact:
        res["note"] = ("We have no price for this trip: say only that taxis are metered at the official tariff and to ask "
                       "for a quote when booking. Never give another route's price.")
    return res


# Live readings (owner, 2026-10-25): the weather and the cloud forecast are fetched when a visitor asks, kept for an
# hour, and everyone who asks within that hour gets the same copy; past the hour the next question fetches a new one.
# With nobody asking, the scheduled pulls (the updater's morning reading, the forecasts at 06:07 / 12:07 / 20:07) stay
# what the tools fall back on. One copy per process: the bot's webhook is one process, so all visitors share it.
LIVE_TTL_S = 3600
LIVE_RETRY_S = 300   # after a failed fetch, the stored data answers for 5 min before the next try
_live_cache, _live_lock = {}, threading.Lock()


def _live(key, fetch):
    """fetch()'s value, at most an hour old; None when the source can't be reached (the caller falls back)."""
    with _live_lock:
        at, val = _live_cache.get(key, (0, None))
        if time.time() - at < (LIVE_TTL_S if val is not None else LIVE_RETRY_S):
            return val
        try:
            val = fetch()
        except Exception:  # any network / parse failure: fall back to the stored data, never fail the answer
            val = None
        _live_cache[key] = (time.time(), val)
        return val


def _get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Levadinho/1.0 (+https://levadinho-madeira.com)"})
    return json.load(urllib.request.urlopen(req, timeout=10))


# The updater's stations (scripts/update_status.py REGIONS): (region, station, fallback stations, place)
IPMA_OBS = "https://api.ipma.pt/open-data/observation/meteorology/stations/observations.json"
IPMA_STATIONS = [("summit", 1210974, (), "Pico do Areeiro (IPMA summit station)"),
                 ("north", 1210965, (), "Santana"),
                 ("west", 1210970, (1210987,), "Rabaçal"),   # Bica da Cana, then Prazeres
                 ("east", 1210978, (), "São Lourenço"),
                 ("south", 1200522, (), "Funchal")]
IPMA_WIND_FALLBACK = 1210973   # Areeiro: the summit wind sensor is often out
CLOUD_REGIONS = {"summit", "west"}   # high stations: humidity ≥ 90 % there means most likely in cloud


def _ipma_now():
    """{region: reading} from IPMA's hourly observations (keyed by UTC hour, about an hour behind)."""
    obs = _get_json(IPMA_OBS)
    hours = sorted(obs, reverse=True)

    def latest(sid, need="temperatura"):
        for h in hours:
            r = obs[h].get(str(sid))
            if r and (r.get(need) is not None and r.get(need) > -99):
                return h, r
        return None, None

    out = {}
    for region, sid, alts, place in IPMA_STATIONS:
        h, r = latest(sid)
        for alt in alts:
            if r:
                break
            h, r = latest(alt)
        if not r or not -10 <= r["temperatura"] <= 30:
            continue
        val = lambda k: r.get(k) if r.get(k) is not None and r.get(k) > -99 else None
        wind = val("intensidadeVentoKM")
        if wind is None and sid == 1210974:
            wind = (latest(IPMA_WIND_FALLBACK, "intensidadeVentoKM")[1] or {}).get("intensidadeVentoKM")
        hum = val("humidade")
        t = datetime.datetime.fromisoformat(h).replace(tzinfo=datetime.UTC).astimezone(MADEIRA)
        out[region] = {"region": region, "place": place, "observed_time": t.strftime("%H:%M"),
                       "temp_c": round(r["temperatura"], 1), "wind_kmh": round(wind) if wind is not None else None,
                       "rain_mm": val("precAcumulada"), **({"humidity_pct": round(hum)} if hum is not None else {}),
                       "likely_in_cloud": bool(region in CLOUD_REGIONS and hum is not None and hum >= 90)}
    if not out:
        raise ValueError("no IPMA reading")
    return out


def weather_now(trail: str | None = None, region: str | None = None) -> dict:
    """The latest measured IPMA reading for a trail's area (or a region: summit|north|west|east|south; all regions
    when neither is given). The summit station also says whether Pico do Areeiro is most likely in cloud."""
    regions = list(REGIONS)
    if trail:
        r = _q("SELECT region FROM kb.trail WHERE code = %s", (_need_trail(trail),))
        regions = [r[0]["region"]]
    elif region:
        regions = [region.lower()]
    live = _live("ipma", _ipma_now) or {}
    old = [g for g in regions if g not in live]   # IPMA dark for this station: the updater's morning reading
    if "summit" in old:
        old.append("summit_station")
    rows = _q("""SELECT DISTINCT ON (region) * FROM kb.weather_obs WHERE region = ANY(%s)
                 ORDER BY region, observed_at DESC""", (old,)) if old else []
    readings = [live[g] for g in regions if g in live] + [
        {"region": r["region"], "place": r["place"], "observed_time": r["observed_at"].astimezone(MADEIRA).strftime("%H:%M"),
         "temp_c": float(r["temp_c"]) if r["temp_c"] is not None else None,
         "wind_kmh": float(r["wind_kmh"]) if r["wind_kmh"] is not None else None,
         "rain_mm": float(r["rain_mm"]) if r["rain_mm"] is not None else None,
         **({"humidity_pct": r["humidity"]} if r["humidity"] is not None else {}),
         "likely_in_cloud": r["in_cloud"]} for r in rows]
    return {"readings": readings,
            "note": "Measured IPMA station readings (not a forecast); observed_time = when it was measured (IPMA's "
                    "latest hour, or the site's morning reading when the station sent nothing since). null = sensor "
                    "gave no value.",
            "source": _source("ipma")}


# the fog test's request (reports/camtest/forecast.py), for one spot
FORECAST_SPOTS = {"pico-do-arieiro": (32.7355, -16.9288, 1818), "achada-do-teixeira": (32.7648, -16.9211, 1592),
                  "rabacal-madeira": (32.7550, -17.1340, 1290)}
FORECAST_URL = ("https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&elevation={ele}"
                "&hourly=cloud_cover,cloud_cover_low&models=ecmwf_ifs025,icon_global,gfs_seamless,meteofrance_seamless,"
                "ukmo_seamless&forecast_days=3&timezone=Europe/Lisbon")


def _forecast_live(spot):
    lat, lon, ele = FORECAST_SPOTS[spot]
    d = _get_json(FORECAST_URL.format(lat=lat, lon=lon, ele=ele))
    return {"hourly": d["hourly"], "made": datetime.datetime.now(MADEIRA).strftime("%H:%M")}


FC_WORDS = {  # forecast_tomorrow's text, per language (owner, 2026-10-24: the tool says it, the model quotes it)
    "en": {"made": "Forecast made at {t}.", "head": "Cloud forecast for {spot}, next {h} hours", "days": ["today", "tomorrow", "the day after"],
           "parts": {"morning": "morning (06–10)", "day": "daytime (10–17)"}, "sky": ["clear", "partly cloudy", "cloudy"], "votes": "{n} of {m} models, middle value {p}% cloud", "next": "Next forecast at {t} {when}.",
           "when": ["today", "tomorrow"], "none": "No cloud forecast for {spot} for the next hours."},
    "pt": {"made": "Previsão feita às {t}.", "head": "Previsão de nuvens para {spot}, próximas {h} horas", "days": ["hoje", "amanhã", "depois de amanhã"],
           "parts": {"morning": "manhã (06–10)", "day": "dia (10–17)"}, "sky": ["limpo", "parcialmente nublado", "nublado"], "votes": "{n} de {m} modelos, valor central {p}% de nuvens", "next": "Próxima previsão às {t} de {when}.",
           "when": ["hoje", "amanhã"], "none": "Sem previsão de nuvens para {spot} nas próximas horas."},
    "fr": {"made": "Prévision faite à {t}.", "head": "Prévision de nuages pour {spot}, {h} prochaines heures", "days": ["aujourd'hui", "demain", "après-demain"],
           "parts": {"morning": "matin (06–10)", "day": "journée (10–17)"}, "sky": ["dégagé", "partiellement nuageux", "nuageux"], "votes": "{n} modèles sur {m}, valeur médiane {p} % de nuages", "next": "Prochaine prévision à {t} {when}.",
           "when": ["aujourd'hui", "demain"], "none": "Pas de prévision de nuages pour {spot} pour les prochaines heures."},
    "de": {"made": "Prognose von {t} Uhr.", "head": "Wolkenprognose für {spot}, nächste {h} Stunden", "days": ["heute", "morgen", "übermorgen"],
           "parts": {"morning": "früh (06–10)", "day": "tagsüber (10–17)"}, "sky": ["klar", "teils bewölkt", "bewölkt"], "votes": "{n} von {m} Modellen, Median {p} % Wolken", "next": "Nächste Prognose {when} um {t}.",
           "when": ["heute", "morgen"], "none": "Keine Wolkenprognose für {spot} für die nächsten Stunden."},
    "pl": {"made": "Prognoza z godz. {t}.", "head": "Prognoza zachmurzenia dla {spot}, najbliższe {h} godz.", "days": ["dziś", "jutro", "pojutrze"],
           "parts": {"morning": "rano (06–10)", "day": "w dzień (10–17)"}, "sky": ["bezchmurnie", "częściowe zachmurzenie", "pochmurno"], "votes": "{n} z {m} modeli, wartość środkowa {p}% chmur", "next": "Następna prognoza {when} o {t}.",
           "when": ["dziś", "jutro"], "none": "Brak prognozy zachmurzenia dla {spot} na najbliższe godziny."},
}


def forecast_tomorrow(trail: str | None = None, spot: str | None = None, day: str = "tomorrow", lang: str = "en") -> dict:
    """Cloud forecast for a summit spot (Pico do Areeiro, Achada do Teixeira, Rabaçal) for the next hours, from five
    weather models, as ready text: morning (06–10) and daytime (10–17), the sky most models give (clear / partly cloudy / cloudy), how many back it and the middle value,
    plus when it was made (fetched when asked, kept an hour; else the 06:07 / 12:07 / 20:07 run). Quote the text as it is. Uncalibrated."""
    if trail:
        c = _need_trail(trail)
        reg = _q("SELECT region FROM kb.trail WHERE code = %s", (c,))[0]["region"]
        spot = FORECAST_SPOT.get(c) or FORECAST_SPOT.get(reg)
        if not spot:
            return {"forecast": None, "note": f"No summit forecast for {c}'s area in our data."}
    if spot and spot not in FORECAST_NAMES:  # the model passes names ("Pico do Areeiro", "Rabaçal"), not slugs
        s = _plain(spot)
        spot = ("achada-do-teixeira" if "achada" in s or "ruivo" in s else "rabacal-madeira" if "rabacal" in s
                else "pico-do-arieiro" if "are" in s or "arie" in s else None)
        if not spot:
            return {"forecast": None, "note": "Levadinho's cloud forecast covers only Pico do Areeiro, Achada do Teixeira and Rabaçal."}
    spot = spot or "pico-do-arieiro"
    w = FC_WORDS[_lang(lang)]
    name = FORECAST_NAMES.get(spot, spot)
    now = datetime.datetime.now(MADEIRA).replace(tzinfo=None)
    live = _live("forecast:" + spot, lambda: _forecast_live(spot))
    rows = [] if live else _q("SELECT * FROM kb.forecast WHERE spot = %s ORDER BY run_date DESC LIMIT 1", (spot,))
    if live:  # made when a visitor asked, kept an hour (see _live)
        nxt = w["made"].format(t=live["made"])
    else:     # Open-Meteo unreachable: the last scheduled run (06:07, 12:07, 20:07)
        t = next((f"{hh:02d}:07" for hh in (6, 12, 20) if (now.hour, now.minute) < (hh, 7)), None)
        nxt = w["next"].format(t=t or "06:07", when=w["when"][0 if t else 1])
    if not live and not rows:
        return {"forecast": w["none"].format(spot=name), "next_forecast": nxt, "note": "Quote both lines as they are."}
    h = live["hourly"] if live else rows[0]["hourly"]["hourly"]
    times = [datetime.datetime.fromisoformat(t) for t in h["time"]]
    models = sorted({k[len("cloud_cover_"):] for k in h if k.startswith("cloud_cover_") and not k.startswith("cloud_cover_low_")})
    lines, last = [], None
    for d in range(3):
        date = now.date() + datetime.timedelta(days=d)
        for part, (h0, h1) in (("morning", (6, 10)), ("day", (10, 17))):
            # the next 24 hours only (owner, 2026-10-26: beyond that Areeiro is too hard to forecast)
            ix = [i for i, t in enumerate(times) if t.date() == date and h0 <= t.hour < h1 and t >= now.replace(minute=0)
                  and t <= now + datetime.timedelta(hours=24)]
            if not ix:
                continue
            means = [round(sum(v[i] for i in ix if v[i] is not None) / n) for m in models
                     for v in [h[f"cloud_cover_{m}"]] for n in [sum(v[i] is not None for i in ix)] if n]
            if not means:
                continue
            # the reading the models agree on most: clear < 30 %, partly cloudy 30–69 %, cloudy ≥ 70 % (owner, 2026-10-24:
            # a 0–92 % range "makes no sense"); then how many of the five back it and the middle (median) value
            cat = [0 if v < 30 else 1 if v < 70 else 2 for v in means]
            best = max(range(3), key=lambda c: (cat.count(c), -abs(c - 1)))
            mid = sorted(means)[len(means) // 2]
            lines.append(f"{w['days'][d]}, {w['parts'][part]}: {w['sky'][best]} "
                         f"({w['votes'].format(n=cat.count(best), m=len(means), p=mid)})")
            last = times[ix[-1]]
    if not lines:
        return {"forecast": w["none"].format(spot=name), "next_forecast": nxt,
                "note": "There is NO forecast for the coming hours: quote both lines as they are and say nothing about "
                        "cloud, sun or clear sky later on (a weather_now reading is about now only). The official Madeira "
                        "forecast is IPMA's (https://www.ipma.pt)."}
    hours = max(1, round((last - now).total_seconds() / 3600) + 1)
    return {"forecast": w["head"].format(spot=name, h=hours) + ": " + "; ".join(lines) + ".", "next_forecast": nxt,
            "note": "Quote forecast and next_forecast as they are, in this order; add nothing. Five weather models, not yet "
                    "calibrated against our webcams: a rough guide, never a promise.",
            "beyond_24h": "Levadinho forecasts only the next 24 hours: because of the altitude and the terrain, Pico do Areeiro's "
                          "weather is particularly hard to forecast further ahead (Levadinho's guide). Say this when asked "
                          "about a later day.",
            "source": _source("open_meteo" if live else rows[0]["source_id"])}


def closures(since: str | None = None, lang: str = "en") -> dict:
    """Trails closed or partly open now (with IFCN's note), and every status change in the daily history since a
    date (YYYY-MM-DD; default 30 days ago)."""
    lang = _lang(lang)
    since = since or (datetime.date.today() - datetime.timedelta(days=30)).isoformat()
    now = _q("""SELECT t.code, t.name, s.status, s.note FROM kb.trail_status s JOIN kb.trail t USING (code)
                WHERE s.status <> 'OPEN' ORDER BY s.status, t.code""")
    changes = _q("""SELECT day, code, status, prev FROM (
                      SELECT day, code, status, source, lag(status) OVER (PARTITION BY code ORDER BY day) prev
                      FROM kb.status_day) x
                    WHERE prev IS NOT NULL AND prev <> status AND day >= %s ORDER BY day, code""", (since,))
    # 15 Nov tests: given only the closed list, the model answered "Are all the trails closed?" with "Yes, all the
    # trails on the IFCN list are closed" while 17 of 37 were open: say how many are open, and which (with names: given
    # bare codes it named them itself, "PR5 (Levada do Furado)")
    opn = [{"code": r["code"], "name": r["name"]} for r in _q(
        "SELECT t.code, t.name FROM kb.trail_status s JOIN kb.trail t USING (code) WHERE s.status = 'OPEN' ORDER BY t.code")]
    return {"counts_now": {"open": len(opn), "not_open": len(now), "total": len(opn) + len(now)},
            "open_now": opn,
            "not_open_now": [{"code": r["code"], "name": r["name"], "status": r["status"], "note": _pick(r["note"], lang)} for r in now],
            "changes": [{"date": r["day"].isoformat(), "code": r["code"], "from": r["prev"], "to": r["status"]} for r in changes],
            "note": "History before 2026-09-30 comes from Visit Madeira's index; from then on from IFCN's warnings list.",
            "source": _source("ifcn_warnings")}


PLACES_NONE = {  # sent as it is (owner, 2026-10-25: a model told "we don't know" makes something up)
    "en": "So far I only list places in Funchal and Monte (museums, the market, gardens, cable cars, lidos). I don't have {area} yet.",
    "pt": "Por agora só tenho locais no Funchal e no Monte (museus, o mercado, jardins, teleféricos, complexos balneares). Ainda não tenho {area}.",
    "fr": "Pour l'instant, je ne liste que des lieux à Funchal et à Monte (musées, marché, jardins, téléphériques, piscines). Je n'ai pas encore {area}.",
    "de": "Bisher habe ich nur Orte in Funchal und Monte (Museen, Markt, Gärten, Seilbahnen, Bäder). {area} habe ich noch nicht.",
    "pl": "Na razie mam tylko miejsca w Funchal i Monte (muzea, targ, ogrody, kolejki linowe, kąpieliska). Nie mam jeszcze {area}.",
}
PLACES_AREA = {"en": "places around {t}", "pt": "locais perto de {t}", "fr": "de lieux près de {t}",
               "de": "Orte bei {t}", "pl": "miejsc w okolicy {t}"}


# Rainy day / rough sea in Funchal (owner, 2026-11-11, after the bot sent a visitor to the sea pools with 100 % rain and
# a rough-sea warning): from the live funchal.json (IPMA Funchal forecast + south-coast warnings, update_funchal.py)
HEAVY_RAIN_TYPES = {8, 11, 14, 20, 23}   # IPMA idWeatherType: heavy showers, heavy rain, intermittent heavy rain, + thunder
OUTDOOR = {"sea_pool", "garden", "toboggan"}
# instructions to the model, in English on purpose: written in the visitor's language they were copied into the reply
RAIN_NOTE = ("For you, not to quote: IPMA forecasts heavy rain in Funchal today. Say it's a rainy day and suggest the "
             "museums first (indoors: e.g. Museu CR7, Museu Quinta das Cruzes, MAMMA – A Star is Born), with their hours "
             "today. Leave out the sea pools, gardens and the toboggan.")
SEA_NOTE = ("For you, not to quote: IPMA has a rough-sea warning for the south coast until {end} today. Leave out the sea "
            "pools; if the visitor asks about them, say the sea is rough today (IPMA warning until {end}).")


def _funchal_weather():
    """(rainy today, rough-sea warning end 'HH:MM' or None) from the live funchal.json; (False, None) when unreachable."""
    f = _live("funchal.json", lambda: _get_json(SITE + "/funchal.json"))
    if not f:
        return False, None
    now = datetime.datetime.now(MADEIRA)
    today = now.date().isoformat()
    w = next((d.get("weather") or {} for d in f.get("days", []) if d.get("date") == today), {})
    sea_end, rain_warn = None, False
    for x in (f.get("sea") or {}).get("warnings", []):
        try:
            st = datetime.datetime.fromisoformat(x["start"]).replace(tzinfo=MADEIRA)
            en = datetime.datetime.fromisoformat(x["end"]).replace(tzinfo=MADEIRA)
        except (KeyError, ValueError):
            continue
        if en < now or st.date() > now.date():
            continue
        if x.get("type") == "Agitação Marítima":
            sea_end = en.strftime("%H:%M")
        elif x.get("type") == "Precipitação":
            rain_warn = True
    rainy = rain_warn or w.get("wtype") in HEAVY_RAIN_TYPES or (w.get("rain") or 0) >= 80
    return rainy, sea_end


# Today's suggestions follow the weather (owner, 2026-11-12: "a sunny day with decent temp could include the Lido
# swimming pools; a rainy day indoor places; the gardens, toboggan, Monte and the Botanical work well on a cloudy day.
# That's what Levadinho is for"). IPMA idWeatherType: 1 clear, 2 few clouds, 3 partly cloudy, 4 cloudy, 5 high
# cloud, 6+ showers / rain / drizzle / fog.
SKY = {1: "clear sky", 2: "mostly sunny, a few clouds", 3: "partly cloudy", 4: "cloudy", 5: "cloudy (high cloud)", 6: "showers",
       7: "light showers", 9: "rain", 10: "light rain", 12: "intermittent rain", 13: "intermittent light rain",
       15: "drizzle", 16: "mist", 17: "fog"}
GROUP_ORDER = {   # group order of a general "what can I do in Funchal today?"
    "sunny": ["sea_pool", "monte", "garden", "market", "museum"],
    "cloudy": ["monte", "garden", "market", "museum", "sea_pool"],   # sea pools only when warm (see places())
    "rainy": ["museum", "market"],
}
# Monte is one outing: cable car up, Monte Palace, the toboggan down, the garden cable car to the Botanical Garden
MONTE = ["cablecar", "montepalace", "toboggan", "gardencable", "botanical"]
# best known first; at most PER_GROUP per group so the reply stays a recommendation, not the whole list
PICK = {"garden": ["orchids", "quintadopoco", "santacatarina"],
        "museum": ["cr7", "imom", "quintadascruzes", "mamma", "acucar", "winecompany", "fredericodefreitas", "designcenter",
                   "historianatural", "artesacra", "santaclara", "fotografia", "casadaluz", "fortalezapico"],
        "sea_pool": ["lido-lido", "lido-ponta-gorda", "lido-barreirinha", "lido-doca-do-cavacas"]}
WHAT = {"toboggan": "the traditional wicker-sledge toboggan ride down from Monte, pushed by two drivers (Portuguese: "
                    "carrinhos de cesto; never a boat)",
        "cablecar": "the way up to Monte, from the Old Town", "gardencable": "Monte to the Botanical Garden",
        "montepalace": "tropical garden in Monte", "botanical": "botanical garden above the city",
        "market": "farmers' market: fruit, flowers, fish",
        "imom": "immersive art museum: a 360° projection hall with two films on Madeira, VR",
        "orchids": "orchid collection run by the Garton family since the 1960s",
        "quintadopoco": "quiet municipal garden with a viewpoint over the city and the bay",
        "santacatarina": "park above the harbour, with the chapel of Santa Catarina (1425); open until 22:00 "
                         "from 22 March to 22 September"}
GARDENS_TRAIL = {"en": "/funchal-gardens-trail/", "pt": "/pt/funchal-gardens-trail/", "fr": "/fr/funchal-gardens-trail/",
                 "de": "/de/funchal-gardens-trail/", "pl": "/pl/funchal-gardens-trail/"}
PER_GROUP = {"museum": 4, "sea_pool": 3, "monte": 5, "market": 1, "garden": 3}
DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _funchal_today():
    """(mode 'sunny'|'cloudy'|'rainy', one-line IPMA summary for the model, holiday today?) from funchal.json."""
    f = _live("funchal.json", lambda: _get_json(SITE + "/funchal.json")) or {}
    today = datetime.datetime.now(MADEIRA).date().isoformat()
    day = next((d for d in f.get("days", []) if d.get("date") == today), {})
    w = day.get("weather") or {}
    rainy, sea_end = _funchal_weather()
    if not w:
        return ("rainy" if rainy else "cloudy"), "", bool(day.get("holiday"))
    t, rain, wt = w.get("tmax"), w.get("rain") or 0, w.get("wtype")
    sst = ((f.get("sea") or {}).get("sst") if (f.get("sea") or {}).get("date") == today else None)
    mode = ("rainy" if rainy else
            "sunny" if wt in (1, 2, 3) and (t or 0) >= 22 and rain < 30 and not sea_end else "cloudy")
    line = (f"IPMA forecast for Funchal today: {SKY.get(wt, 'mixed')}, {w.get('tmin')}–{t} °C, chance of rain {rain}%"
            + (f", sea {sst} °C" if sst else "") + ".")
    return mode, line, bool(day.get("holiday"))


def _tmax(line):
    m = re.search(r"–(\d+) °C", line)
    return int(m.group(1)) if m else 0


def _open_today(hours, holiday):
    """Today's opening hours 'HH:MM–HH:MM[, …]' from kb.place.hours, or None when closed today."""
    if not hours:
        return None
    now = datetime.datetime.now(MADEIRA)
    if "window" in hours:   # lidos: one daily span inside a season window
        lo, hi = hours["window"]
        return "–".join(hours["hours"]) if lo <= now.date().isoformat() <= hi else None
    spans = hours.get("hol") if holiday else hours.get(DAY_KEYS[now.weekday()])
    return ", ".join("–".join(x) for x in spans) if spans else None


def places(category: str | None = None, neighbourhood: str | None = None, near_place: str | None = None,
           near_lat: float | None = None, near_lon: float | None = None, limit: int = 10, lang: str = "en") -> dict:
    """Places in Funchal and Monte (museum, sea_pool, cable_car, garden, market, toboggan…), by category,
    neighbourhood, or near a town the visitor names (near_place, e.g. "Machico"), within 15 km."""
    lang = _lang(lang)
    town = _town(near_place) if near_place else None
    if town:
        near_lat, near_lon = TOWNS[town]
    if near_lat is not None and near_lon is not None:
        # kb.place has no coordinates yet and every place is in Funchal / Monte: a point within NEAR_KM of Funchal is
        # covered (all places, by category), anything farther gets the fixed sentence
        import math
        flat, flon = TOWNS["Funchal"]
        km = 6371 * math.hypot(math.radians(near_lat - flat), math.radians(near_lon - flon) * math.cos(math.radians(flat)))
        if km > NEAR_KM:
            area = PLACES_AREA[lang].format(t=town) if town else {"en": "places there", "pt": "locais aí",
                                                                  "fr": "de lieux là-bas", "de": "Orte dort",
                                                                  "pl": "miejsc tam"}[lang]
            return {"places": [], "reply_exactly": PLACES_NONE[lang].format(area=area)}
        near_lat = near_lon = None
    where, args = ["TRUE"], []
    if category:
        where.append("%s = ANY(category)"); args.append(category.lower())
    if neighbourhood:
        where.append("(neighbourhood ILIKE '%%' || %s || '%%' OR municipality ILIKE '%%' || %s || '%%')")
        args += [neighbourhood, neighbourhood]
    dist, order = "NULL::float", "name"
    if near_lat is not None and near_lon is not None:
        dist = "ST_Distance(geom, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography) / 1000"
        args = [near_lon, near_lat] + args
        order = "km"
    rows = _q(f"""SELECT id, name, category, neighbourhood, municipality, description, source_id, {dist} AS km
                  FROM kb.place WHERE {' AND '.join(where)} ORDER BY {order} LIMIT %s""", args + [max(1, min(limit, 40))])
    res = {"places": [{"id": r["id"], "name": r["name"], "category": r["category"], "neighbourhood": r["neighbourhood"],
                       "municipality": r["municipality"], "description": _pick(r["description"], lang),
                       **({"km_from_point": round(r["km"], 1)} if r["km"] is not None else {}),
                       "source": _source(r["source_id"])} for r in rows]}
    rainy, sea_end = _funchal_weather()
    if not category and not neighbourhood:   # "what can I do in Funchal today?": everything open today, by weather
        mode, line, holiday = _funchal_today()
        allrows = _q("SELECT id, name, category, neighbourhood, municipality, description, source_id, hours FROM kb.place "
                     "ORDER BY name")
        order = list(GROUP_ORDER[mode])
        warm = mode == "sunny" or _tmax(line) >= 22
        if mode == "cloudy" and not warm:
            order.remove("sea_pool")
        groups = {}
        for r in allrows:
            today = _open_today(r["hours"], holiday)
            cat = "monte" if r["id"] in MONTE else next((c for c in r["category"] if c in order), None)
            if not today or cat not in order or (cat == "sea_pool" and sea_end):
                continue
            # today's hours only: the weekly description ("closed Mon, Sun") made the model call a place closed today
            d = _pick(r["description"], "en") or ""
            extra = {k: v for k, v in (("what", WHAT.get(r["id"])),
                                       ("entry", "free" if "Free entry" in d else
                                        (re.search(r"Entry ([^.]+)", d).group(1) if "Entry " in d else None))) if v}
            groups.setdefault(cat, []).append({"id": r["id"], "name": r["name"], "open_today": today, **extra})
        for c, ps in groups.items():
            rank = MONTE if c == "monte" else PICK.get(c, [])
            ps.sort(key=lambda x: rank.index(x["id"]) if x["id"] in rank else 99)
            n = 2 if (mode == "cloudy" and c == "sea_pool") else 5 if (mode == "rainy" and c == "museum") else PER_GROUP.get(c, 4)
            groups[c] = ps[:n]
        res = {"weather_today": line, "suits_today": mode,
               "open_today_by_group": [{"group": c, "places": groups[c]} for c in order if c in groups],
               "how_to_answer": [
                   "Start with one short line on today's weather in Funchal from weather_today (in the visitor's "
                   "language). Then recommend what suits it, group by group in the order given (it is already ordered "
                   "for today's weather), every place listed with its open_today hours, all groups, a few words on why "
                   "each group suits today. Monte is one outing: cable car up from the Old Town, Monte Palace, the "
                   "toboggan down, the garden cable car to the Botanical Garden ("
                   + {"sunny": "sunny and warm: the lidos first, then gardens and Monte",
                      "cloudy": "cloudy but dry: Monte (cable car, Monte Palace, toboggan, Botanical Garden) is "
                                "good; the sea pools last, for a swim if they like",
                      "rainy": "rain: indoor places, the museums first"}[mode]
                   + "). Only places listed here; nothing about trails."
                   + (" After the gardens group, one line: our Funchal gardens trail links these gardens in a walk, "
                      "with its link (gardens_trail)." if "garden" in groups else "")]}
        if "garden" in groups:
            res["gardens_trail"] = SITE + GARDENS_TRAIL[lang]
        if sea_end:
            res["weather_today"] += f" IPMA rough-sea warning for the south coast until {sea_end}: no sea pools."
        return res
    if rainy or sea_end:
        drop = OUTDOOR if rainy else {"sea_pool"}
        res["places"] = [p for p in res["places"] if not set(p["category"]) & drop]
        if rainy and not category:   # a general "what can I do" question: the museums, then the rest (market, cable car…)
            museums = _q("SELECT id, name, category, neighbourhood, municipality, description, source_id FROM kb.place "
                         "WHERE 'museum' = ANY(category) ORDER BY name")
            have = {p["id"] for p in res["places"]}
            res["places"] = [{"id": r["id"], "name": r["name"], "category": r["category"],
                              "neighbourhood": r["neighbourhood"], "municipality": r["municipality"],
                              "description": _pick(r["description"], lang), "source": _source(r["source_id"])}
                             for r in museums if r["id"] not in have] + res["places"]
            res["places"].sort(key=lambda p: "museum" not in p["category"])
            res["places"] = res["places"][:max(limit, 12)]
        res["weather_today"] = " ".join(([RAIN_NOTE] if rainy else []) + ([SEA_NOTE.format(end=sea_end)] if sea_end else []))
    if not res["places"]:
        res["note"] = "No places in our data for this query yet."
    return res


def place(id: str, lang: str = "en") -> dict:
    """Everything stored about one place (hours, price, phone, website, description, location)."""
    lang = _lang(lang)
    rows = _q("""SELECT *, ST_Y(geom::geometry) lat, ST_X(geom::geometry) lon FROM kb.place WHERE id = %s""", (id,))
    if not rows:
        raise ValueError(f"Unknown place id '{id}'.")
    r = rows[0]
    return {"id": r["id"], "name": r["name"], "category": r["category"], "neighbourhood": r["neighbourhood"],
            "municipality": r["municipality"], "location": {"lat": r["lat"], "lon": r["lon"]}, "hours": r["hours"],
            "price": r["price"], "phone": r["phone"], "website": r["website"], "description": _pick(r["description"], lang),
            "source": _source(r["source_id"])}


def notices(subject: str | None = None, lang: str = "en") -> dict:
    """Current and upcoming notices (closures, works, events, cruise days) for a trail code, place id or area.
    Cruise rows are the port's schedule, not the visitor's booking: never assume a listed ship is theirs."""
    lang = _lang(lang)
    where, args = ["(ends IS NULL OR ends >= now())"], []
    if subject:
        code = resolve_trail(subject)
        where.append("(subject = %s OR subject ILIKE '%%' || %s || '%%')"); args += [code or subject, subject]
    rows = _q(f"SELECT * FROM kb.notice WHERE {' AND '.join(where)} ORDER BY starts NULLS FIRST LIMIT 30", args)
    cruise = [r for r in rows if r["kind"] == "cruise" and r["starts"]]
    res = {"notices": [{"subject": r["subject"], "kind": r["kind"],
                        "starts": r["starts"].astimezone(MADEIRA).isoformat() if r["starts"] else None,
                        "ends": r["ends"].astimezone(MADEIRA).isoformat() if r["ends"] else None,
                        "text": _pick(r["text"], lang), "source": _source(r["source_id"])}
                       for r in rows if r not in cruise]}
    if cruise:
        # owner (told 3×, 2 Nov): cruise days = how many ships, never their names; days by name, never dates (8 Nov test)
        today, days = datetime.datetime.now(MADEIRA).date(), {}
        for r in cruise:
            st, en = r["starts"].astimezone(MADEIRA), (r["ends"] or r["starts"]).astimezone(MADEIRA)
            d = days.setdefault(st.date(), {"n": 0, "arr": [], "dep": []})
            d["n"] += 1; d["arr"].append(st.strftime("%H:%M"))
            d["dep"].append(en.strftime("%H:%M") + ("" if en.date() == st.date() else " the next day or later"))
        out = []
        for day, d in sorted(days.items()):
            n = (day - today).days
            name = "today" if n == 0 else "tomorrow" if n == 1 else day.strftime("%A") if n < 7 else None
            if name is None:
                continue
            out.append(f"{name[0].upper() + name[1:]}: {d['n']} cruise ship{'s' if d['n'] > 1 else ''} in Funchal port, "
                       f"arriving {', '.join(sorted(set(d['arr'])))}, leaving {', '.join(sorted(set(d['dep'])))}.")
        res["cruise_days"] = out
        res["cruise_rule"] = ("Give the number of ships and the times only: never name a ship, never give a date (day "
                              "names only). It is the port's schedule, not the visitor's booking.")
        res["cruise_source"] = _source(cruise[0]["source_id"])
    if not rows:
        res["note"] = "No notices in our data for this query. Trail closures are in trail_status / closures."
    return res


WEBCAM_DIR = os.environ.get("WEBCAM_DIR", "/mnt/tank/levadinho_webcams")
CAM_BASE = os.environ.get("CAM_BASE", "https://microscopy-rig-system.tail53cc58.ts.net/levadinho/cam")
WEBCAMS = {  # NetMadeira cameras we grab (seo_research/funchal/webcams/grab.py) and what each one shows (checked 2026-10-03)
    "rabacal": {"folder": "nm_rabacal-madeira", "name": "Rabaçal car park (ER105, Paul da Serra)",
                "shows": "the Rabaçal car park on the ER105 and the road: how full it is, and the cloud",
                "trails": ["PR6", "PR6.1", "PR6.2"], "places": ["rabaçal", "rabacal", "25 fontes", "risco", "paul da serra"],
                "live": "https://www.netmadeira.com/webcams/show/netmadeira/rabacal-madeira"},
    "achada": {"folder": "nm_achada-do-teixeira", "name": "Achada do Teixeira car park",
               "shows": "the Achada do Teixeira car park (start of PR1.2 to Pico Ruivo, where PR1 ends): how full it is, and the cloud",
               "trails": ["PR1.2", "PR1"], "places": ["achada do teixeira", "pico ruivo"],  # PR1 second: it ends here
               "live": "https://www.netmadeira.com/webcams/show/netmadeira/achada-do-teixeira"},
    "areeiro": {"folder": "nm_pico-do-arieiro", "name": "Pico do Areeiro",
                "shows": "the view from Pico do Areeiro over the valley and a corner of the car park: whether the summit is above or in the cloud",
                "advice": "The camera shows only a corner of the car park: assume it is busy. Don't drive up for sunrise: arrange a "
                          "transfer, or a taxi (Funchal → Pico do Areeiro about €35, indicative; Táxis Madeira +351 291 764 476)"
                          " (Levadinho's guide).",
                "advice_through": " For the full PR1 you can also park at Achada do Teixeira, where it ends, and take a taxi "
                                  "up with Táxis Santana (+351 291 572 540).",   # added only while PR1 is OPEN end to end
                "trails": ["PR1"], "places": ["pico do areeiro", "pico do arieiro", "areeiro", "arieiro"],
                "live": "https://www.netmadeira.com/webcams/show/netmadeira/pico-do-arieiro"},
}


PR1_NOT_THROUGH = ("The full PR1 is not open today, so the walk does not reach Achada do Teixeira: leaving a car at "
                   "Achada do Teixeira for PR1 is not an option today.")


PR1_CAR_ACHADA = ("Another option for the full PR1: leave the car at Achada do Teixeira, where PR1 ends, and take a "
                  "taxi up to Pico do Areeiro with Táxis Santana (+351 291 572 540).")


def _pr1_car_extra():
    """The line that follows the driving advice: the Achada option only while the walk gets there (23 Nov real chat:
    PR1 closed beyond Pedra Rija and the bot still said to leave the car at Achada, 'where PR1 ends')."""
    return ({"topic": "car", "text": PR1_CAR_ACHADA, "source": _source("levadinho_guide")} if _pr1_through()
            else {"topic": "car", "text": PR1_NOT_THROUGH, "source": _source("ifcn_warnings")})


def _pr1_through():
    """True only when the live status shows PR1 OPEN end to end (PARTIAL = Pedra Rija only; unknown = not through)."""
    try:
        return next((t.get("status") for t in _fc5_status().get("trails") or [] if t.get("code") == "PR1"), None) == "OPEN"
    except Exception:  # noqa: BLE001
        return False


def latest_frame(cam_id):
    """(path, taken datetime) of the newest REAL frame of one camera, or (None, None). A camera that stops sending
    leaves NetMadeira serving its last picture (or an "image not found" card) in every new slot, and our grabber
    saves it again each time with a fresh file time: Areeiro froze on 10 Nov 10:00 and the bot sent that picture as
    "from 04:50" on 13 Nov. Real frames are never byte-identical, so a frame whose content repeats is not new."""
    import hashlib
    folder = os.path.join(WEBCAM_DIR, WEBCAMS[cam_id]["folder"])
    days = sorted((d for d in os.listdir(folder) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d)), reverse=True) if os.path.isdir(folder) else []
    frames = []
    for d in days[:2]:
        frames += [os.path.join(folder, d, f) for f in os.listdir(os.path.join(folder, d)) if f.endswith(".jpg")]
    frames.sort(key=lambda f: (os.path.basename(os.path.dirname(f)), os.path.basename(f)), reverse=True)
    digest = {f: hashlib.md5(open(f, "rb").read()).hexdigest() for f in frames}
    seen = {}
    for h in digest.values():
        seen[h] = seen.get(h, 0) + 1
    for f in frames:
        if seen[digest[f]] == 1:   # the slot's own time (folder + HHMMSS, camera time = Madeira), not when we grabbed it
            m = re.fullmatch(r"(\d{2})(\d{2})(\d{2})\.jpg", os.path.basename(f))
            day = os.path.basename(os.path.dirname(f))
            if m:
                return f, datetime.datetime.strptime(day + "".join(m.groups()), "%Y-%m-%d%H%M%S").replace(tzinfo=MADEIRA)
            return f, datetime.datetime.fromtimestamp(os.path.getmtime(f), MADEIRA)
    return None, None


# a closed trail behind the camera goes first in the reply (13 Nov: Areeiro picture sent, PR1 CLOSED never said)
CLOSED_LINE = {"en": "{name} ({code}) is CLOSED on IFCN's official trail-warnings list.",
               "pt": "{name} ({code}): ENCERRADO na lista oficial de avisos do IFCN.",
               "fr": "{name} ({code}) : FERMÉ sur la liste officielle des avis de l'IFCN.",
               "de": "{name} ({code}): GESCHLOSSEN laut der offiziellen Hinweisliste des IFCN.",
               "pl": "{name} ({code}): ZAMKNIĘTY według oficjalnej listy komunikatów IFCN."}


def webcam(trail: str | None = None, place: str | None = None, lang: str = "en") -> dict:
    """The latest picture from the webcam at a trailhead or car park (Rabaçal, Achada do Teixeira, Pico do Areeiro):
    use it for 'is the car park full?', 'is there parking now?', 'is it cloudy up there now?'. Returns the picture's
    URL, when it was taken and what the camera shows; no camera for that place → says so."""
    want = []

    def by_place(p):
        p = (p or "").lower()
        return [k for k, c in WEBCAMS.items() if len(p) >= 4 and any(x in p or p in x for x in c["places"])]
    if place:   # the place the visitor named comes first ("Rabaçal car park" asked from another trail's page)
        want = by_place(place)
    if trail and not want:
        code = resolve_trail(trail)
        # the camera at the trail's start first: PR1 → Areeiro, not Achada where it ends (13 Nov)
        want = sorted((k for k, c in WEBCAMS.items() if code and code in c["trails"]), key=lambda k: WEBCAMS[k]["trails"].index(code))
        if not want and code:   # a trail starting or ending at a camera's place
            r = _q("SELECT start_name, end_name FROM kb.trail WHERE code = %s", (code,))
            if r:
                want = by_place(r[0]["start_name"]) or by_place(r[0]["end_name"])
        if not want and not place:
            want = by_place(trail)
    if not want:
        return {"webcams": [], "note": "We have no webcam for that place. Cameras: Rabaçal car park, Achada do Teixeira car park, Pico do Areeiro."}
    lang = _lang(lang)
    now = datetime.datetime.now(MADEIRA)
    out, closed = [], None
    for k in want[:1]:
        c = WEBCAMS[k]
        path, taken = latest_frame(k)
        item = {"camera": c["name"], "shows": c["shows"], "source": _source("netmadeira"),
                **({"advice": c["advice"] + (c.get("advice_through", "") if _pr1_through() else "")} if c.get("advice") else {})}
        age = int((now - taken).total_seconds() // 60) if path else None
        if path and age <= 120:
            item.update(image_url=f"{CAM_BASE}/{k}.jpg", taken=taken.strftime("%H:%M"), minutes_ago=age)
        else:   # frozen or down: no picture at all, never an old one passed off as new
            item["note"] = ("This camera is not sending pictures at the moment: say so in one line, then give the advice."
                            if c.get("advice") else "This camera is not sending pictures at the moment: say so in one line.")
            if c.get("advice", "").startswith("The camera shows only"):   # no picture: the car-park sentence goes
                item["advice"] = item["advice"].split(": assume it is busy. ", 1)[-1]
        code = resolve_trail(trail) if trail else None
        code = code if code in c["trails"] else c["trails"][0]
        r = _q("SELECT t.name, s.status FROM kb.trail t JOIN kb.trail_status s USING (code) WHERE t.code = %s", (code,))
        if r and r[0]["status"] == "CLOSED":
            closed = CLOSED_LINE[lang].format(name=r[0]["name"], code=code)
        out.append(item)
    return {"webcams": out, **({"trail_closed": closed} if closed else {})}


_NUN_W = re.compile(r"\bnun\w{0,3}\W{0,2}s?\s+(path|trail|walk|way|route|hike)|\bnunth\b|"
                    r"\b(caminho|vereda|trilho|percurso) das freiras\b|\bvereda da eira\b|"
                    r"\b(chemin|sentier) des (nonnes|religieuses)\b|\bnonnen(pfad|weg|steig)\b|"
                    r"\b(sciezk\w*|szlak\w*|drog\w*) zakonnic\b")
_NUN_PLACE = re.compile(r"\beira d[oa] serr?ad\w*|\bcurral das freiras\b|\bnun\w{0,3}\W{0,2}s? valley\b|\bnonnental\b|"
                        r"\bvallee des nonnes\b|\bdolin\w* zakonnic\b")
_NUN_WALK = re.compile(r"\b(walk\w*|hik\w*|path|trail|foot|descen\w*|caminh\w*|andar|a pe|vereda|trilho|desc\w+|"
                       r"march\w*|randonn\w*|sentier|chemin|a pied|wander\w*|weg|pfad|zu fuss|laufen|"
                       r"szlak\w*|sciezk\w*|pieszo|spacer\w*|wedrow\w*|zejsc\w*|isc)\b")
_NUN_ROAD = re.compile(r"\b(forest road|estrada florestal|route forestiere|forststrasse|drog\w* lesn\w*)\b")


# Horários do Funchal line 81 (181), departures from Lombo Chão to Funchal (seo_research/facts/bus/hf_181.json)
NUN_BUS_BACK = {"mon_fri": "06:10 06:30 07:15 07:25 07:55 08:45 09:30 10:15 11:15 12:25 13:40 14:30 16:15 17:55 19:45 20:50 22:45".split(),
                "sat": "06:30 07:30 08:45 10:00 12:00 13:15 14:30 17:45 20:45".split(),
                "sun_hol": "06:30 07:45 10:30 13:00 14:30 17:35 20:35".split()}


def nuns_path_q(text):
    """True when the visitor means the Eira do Serrado -> Curral das Freiras footpath (the Nun's Path)."""
    f = _tz_fold(text or "")
    if _NUN_W.search(f):
        return True
    places = {m.group(0)[:5] for m in _NUN_PLACE.finditer(f)}
    return bool(places) and not _NUN_ROAD.search(f) and (len(places) > 1 or bool(_NUN_WALK.search(f)))


def search(text: str, lang: str = "en", limit: int = 5) -> dict:
    """Full-text search over Levadinho's pages (5 languages) and curated fact sheets: returns the best matching
    sections (whole, up to ~1,800 characters each) with their page and source. Use it when no other tool fits the question."""
    lang = _lang(lang)
    limit = max(1, min(limit, 10))
    text = _spell(text)

    def run(cfg_lang):
        return _q("""SELECT id, kind, subject, lang, title, url, source_id,
                            body snippet,
                            ts_rank_cd(tsv, q) rank
                     FROM kb.doc, websearch_to_tsquery(%s::regconfig, kb.unaccent_i(%s)) q
                     WHERE lang = %s AND tsv @@ q ORDER BY rank DESC LIMIT %s""",
                  (TS_CFG[cfg_lang], text, cfg_lang, limit))
    rows = run(lang)
    if not rows and lang != "en":
        rows = run("en")
    if not rows:  # websearch_to_tsquery ANDs every word: retry with any word
        words = [w for w in re.findall(r"\w{3,}", text)][:8]
        if words:
            rows = _q("""SELECT id, kind, subject, lang, title, url, source_id,
                                body snippet,
                                ts_rank_cd(tsv, q) rank
                         FROM kb.doc, to_tsquery(%s::regconfig, kb.unaccent_i(%s)) q
                         WHERE lang = %s AND tsv @@ q ORDER BY rank DESC LIMIT %s""",
                      (TS_CFG[lang], " | ".join(words), lang, limit))
    # the no-rule topics (owner, 2026-10-22): a trail name in the query outranks the unregulated sheet, so pin it
    if re.search(r"\b(dogs?|pets?|bikes?|bicycle|cycling|cycle|rower|v[ée]lo|fahrrad|hund|pies|chien|c[ãa]o|"
                 r"drones?|camp\w*|zelt\w*|biwak\w*|picnic|piquenique|barbecue|grill)\b", text, re.I):
        pinned = _q("SELECT id, kind, subject, lang, title, url, source_id, body snippet, 1 rank "
                    "FROM kb.doc WHERE id = 'facts:en:scope:unregulated'")
        rows = pinned + [r for r in rows if r["id"] != "facts:en:scope:unregulated"][:limit - 1]
    if re.search(r"levada\s+nova", text, re.I):
        # two walks share the name (owner, 2026-11-16): pin the sheet and give PR7's live status for the Ponta do Sol loop
        pinned = _q("SELECT id, kind, subject, lang, title, url, source_id, body snippet, 1 rank "
                    "FROM kb.doc WHERE id = 'facts:en:walk:levada-nova'")
        pr7 = _q("SELECT status FROM kb.trail_status WHERE code = 'PR7' ORDER BY checked_at DESC LIMIT 1")
        if pinned and pr7:
            pinned[0]["snippet"] += (f"\n- LIVE NOW: PR7 Levada do Moinho is {pr7[0]['status']} on IFCN's list. Whenever "
                                     "you mention PR7 or the Ponta do Sol / Lombada loop, say this status.")
        rows = pinned + [r for r in rows if r["id"] != "facts:en:walk:levada-nova"][:limit - 1]
    if nuns_path_q(text):
        # the Nun's Path is not a PR trail (owner, 2026-11-26: a live chat got PR10 for it): pin its sheet
        pinned = _q("SELECT id, kind, subject, lang, title, url, source_id, body snippet, 1 rank "
                    "FROM kb.doc WHERE id = 'facts:en:walk:nuns-path'")
        if pinned:
            now = datetime.datetime.now(MADEIRA)
            dt = "mon_fri" if now.weekday() < 5 else "sat" if now.weekday() == 5 else "sun_hol"
            left = [t for t in NUN_BUS_BACK[dt] if t[:5] > now.strftime("%H:%M")]
            pinned[0]["snippet"] += (f"\n- TODAY is {_WD[now.weekday()]}. Line 81 departures from Lombo Chão to Funchal still "
                                     f"to come today: {', '.join(left) if left else 'none left today'}. (On a public "
                                     "holiday the Sunday times apply.)")
        rows = pinned + [r for r in rows if r["id"] != "facts:en:walk:nuns-path"][:limit - 1]
    res = [{"title": r["title"], "subject": r["subject"], "lang": r["lang"], "url": r["url"],
            "text": re.sub(r"</?b>", "", r["snippet"]), "source": _source(r["source_id"])} for r in rows]
    if re.search(r"sun ?rise|nascer do sol|lever du soleil|sonnenaufgang|wsch[oó]d s[lł]o[nń]ca|amanhecer", text, re.I):
        # 8 Nov test: "sunrise at Areeiro in mid-October?" → search found no time, the bot said "not in my sources"
        res.insert(0, {"title": "Sunrise at Pico do Areeiro (computed, Madeira time) and the first SIMplifica slot after it",
                       "subject": "guide:sunrise", "lang": "en", "url": SITE + "/pr1-sunrise-transport/",
                       "text": "Today and tomorrow: " + "; ".join(
                           f"{k} ({v['weekday']}) sunrise {v['sunrise']} (first slot after sunrise {v['first_slot_after_sunrise']})"
                           for k, v in sunrise_now().items()) + ". By month: "
                           + "; ".join(f"{k}: {v}" for k, v in sunrise_months().items()),
                       "source": {"name": "Computed (NOAA formula) for Pico do Areeiro", "url": None}})
    return {"results": res, **({} if res else {"note": "Nothing found in Levadinho's knowledge for this query."})}


_VOCAB = set()


def _spell(text):
    """A word our texts never use, close to one they do, is taken as that word (25 Oct, live: "levada marokos" found
    nothing, so the model said Levada dos Maroços doesn't exist)."""
    import difflib
    if not _VOCAB:
        _VOCAB.update(r["word"] for r in _q("SELECT word FROM ts_stat($$SELECT to_tsvector('simple', "
                                            "kb.unaccent_i(coalesce(title, '') || ' ' || body)) FROM kb.doc$$) "
                                            "WHERE length(word) >= 5"))

    def fix(m):
        w = _plain(m.group(0))
        if len(w) < 5 or w in _VOCAB:
            return m.group(0)
        near = difflib.get_close_matches(w, _VOCAB, 1, 0.8)
        return near[0] if near else m.group(0)
    return re.sub(r"\w+", fix, text or "")


def page_doc(subject: str, lang: str = "en") -> dict:
    """The whole text of one of our pages (kb.doc, section by section) — not a model tool: brain.py gives it to the
    model when the visitor is chatting on that page (owner, 2026-10-24: the page's own answer first)."""
    lang = _lang(lang)
    rows = _q("SELECT title, url, body FROM kb.doc WHERE kind = 'page' AND subject = %s AND lang = %s "
              "ORDER BY split_part(id, ':', 5)::int", (subject, lang))
    rows = [r for r in rows if not re.match(r"(sources|fontes|sources|quellen|źródła)$", (r["title"] or "").strip(), re.I)]
    sections = [{"title": r["title"], "text": r["body"]} for r in rows]
    if rows and subject in ("guide:sunrise", "guide:weather", "guide:oneway", "guide:pedrarija", "guide:parking"):
        # the page's table gives the 1st of each month; the visitor means today (24 Oct: "sunrise today 07:56")
        sr = sunrise_now()
        sections.insert(0, {"title": "TODAY'S SUNRISE at Pico do Areeiro (computed for today and tomorrow, Madeira time; "
                                     "the page's monthly table further down is only for the 1st of each month)",
                         "text": "; ".join(f"{k} ({v['weekday']}): sunrise {v['sunrise']}, from the summit with a "
                                           f"clear east horizon {v['summit_clear_horizon']}; the first SIMplifica slot "
                                           f"after sunrise is {v['first_slot_after_sunrise']}" for k, v in sr.items())
                                 + ". For another month or part of a month (computed the same way): "
                                 + "; ".join(f"{k}: {v}" for k, v in sunrise_months().items())
                                 + ". "
                                   "To watch the sunrise from the viewpoint before you start, book the first SIMplifica "
                                   "slot after sunrise (above); an earlier slot means walking the ridge in the dark."})
    return {"page": rows[0]["url"] if rows else None, "sections": sections}


TOOLS = [trail_status, trail_facts, find_trails, fees_and_rules, bus, transport, weather_now, forecast_tomorrow,
         closures, places, place, notices, webcam, search]


PLAN_TEXT = {  # day_plan's text, per language (owner, 2026-10-24); {…} filled from the bus timetables
    "portela_back": {
        "en": ["Check the bus times at the Portela stop.",
               "Otherwise call Táxis Machico (+351 291 962 189 / +351 291 962 480): a taxi down to Machico costs about €15, then the bus from Machico to Funchal: {mach}.",
               "A taxi all the way to Funchal is about €50.", "Prices are indicative."],
        "pt": ["Verifique os horários do autocarro na paragem da Portela.",
               "Caso contrário, ligue para os Táxis Machico (+351 291 962 189 / +351 291 962 480): um táxi até Machico custa cerca de 15 €, e depois o autocarro de Machico para o Funchal: {mach}.",
               "Um táxi direto até ao Funchal custa cerca de 50 €.", "Os preços são indicativos."],
        "fr": ["Vérifiez les horaires de bus à l'arrêt de Portela.",
               "Sinon, appelez Táxis Machico (+351 291 962 189 / +351 291 962 480) : un taxi jusqu'à Machico coûte environ 15 €, puis le bus de Machico à Funchal : {mach}.",
               "Un taxi jusqu'à Funchal coûte environ 50 €.", "Les prix sont indicatifs."],
        "de": ["Prüfen Sie die Busfahrzeiten an der Haltestelle Portela.",
               "Sonst rufen Sie Táxis Machico an (+351 291 962 189 / +351 291 962 480): Ein Taxi hinunter nach Machico kostet etwa 15 €, dann der Bus von Machico nach Funchal: {mach}.",
               "Ein Taxi direkt nach Funchal kostet etwa 50 €.", "Die Preise sind Richtwerte."],
        "pl": ["Sprawdź rozkład autobusów na przystanku Portela.",
               "W przeciwnym razie zadzwoń do Táxis Machico (+351 291 962 189 / +351 291 962 480): taksówka w dół do Machico kosztuje około 15 €, potem autobus z Machico do Funchal: {mach}.",
               "Taksówka prosto do Funchal kosztuje około 50 €.", "Ceny są orientacyjne."]},
    "pr11_pr1": {
        "en": ["Take the {dep} bus from Funchal, Almirante Reis bay 7, to Ribeiro Frio (line {line}, arriving {arr}; €2.65 on the bus).",
               "Walk PR11 Balcões there and back (3 km, about 1 h 30).",
               "A taxi booked in advance (there is no taxi rank at Ribeiro Frio) takes you from Ribeiro Frio up to Pico do Areeiro.",
               "Walk PR1 one way to Pico Ruivo (6.1 km, about 3 h), then down PR1.2 to Achada do Teixeira (about 1 h).",
               "The same taxi picks you up at Achada do Teixeira and takes you back to Funchal.",
               "The whole taxi day is about €150 by car (up to 4 people) or €180 by van (5–10). Book both trails on SIMplifica, the PR1 slot late enough to finish PR11 first. Prices are indicative."],
        "pt": ["Apanhe o autocarro das {dep} no Funchal, Almirante Reis, doca 7, para o Ribeiro Frio (linha {line}, chega às {arr}; 2,65 € pagos no autocarro).",
               "Faça a PR11 Vereda dos Balcões, ida e volta (3 km, cerca de 1 h 30).",
               "Um táxi reservado com antecedência (não há praça de táxis no Ribeiro Frio) leva-o do Ribeiro Frio ao Pico do Areeiro.",
               "Faça o PR1 num só sentido até ao Pico Ruivo (6,1 km, cerca de 3 h) e desça pelo PR1.2 até à Achada do Teixeira (cerca de 1 h).",
               "O mesmo táxi vai buscá-lo à Achada do Teixeira e leva-o de volta ao Funchal.",
               "O dia de táxi custa cerca de 150 € de carro (até 4 pessoas) ou 180 € de carrinha (5–10). Reserve os dois percursos no SIMplifica, com o horário do PR1 tarde o suficiente para acabar primeiro a PR11. Os preços são indicativos."],
        "fr": ["Prenez le bus de {dep} à Funchal, Almirante Reis quai 7, pour Ribeiro Frio (ligne {line}, arrivée {arr} ; 2,65 € dans le bus).",
               "Faites le PR11 Balcões aller-retour (3 km, environ 1 h 30).",
               "Un taxi réservé à l'avance (il n'y a pas de station de taxis à Ribeiro Frio) vous monte de Ribeiro Frio au Pico do Areeiro.",
               "Faites le PR1 en sens unique jusqu'au Pico Ruivo (6,1 km, environ 3 h), puis descendez par le PR1.2 jusqu'à Achada do Teixeira (environ 1 h).",
               "Le même taxi vient vous chercher à Achada do Teixeira et vous ramène à Funchal.",
               "La journée de taxi coûte environ 150 € en voiture (jusqu'à 4 personnes) ou 180 € en van (5–10). Réservez les deux sentiers sur SIMplifica, le créneau du PR1 assez tard pour finir d'abord le PR11. Les prix sont indicatifs."],
        "de": ["Nehmen Sie den Bus um {dep} in Funchal, Almirante Reis Bucht 7, nach Ribeiro Frio (Linie {line}, Ankunft {arr}; 2,65 € im Bus).",
               "Gehen Sie PR11 Balcões hin und zurück (3 km, etwa 1 h 30).",
               "Ein vorab gebuchtes Taxi (in Ribeiro Frio gibt es keinen Taxistand) bringt Sie von Ribeiro Frio hinauf zum Pico do Areeiro.",
               "Gehen Sie PR1 in einer Richtung zum Pico Ruivo (6,1 km, etwa 3 h) und dann über PR1.2 hinunter nach Achada do Teixeira (etwa 1 h).",
               "Dasselbe Taxi holt Sie in Achada do Teixeira ab und bringt Sie zurück nach Funchal.",
               "Der ganze Taxitag kostet etwa 150 € mit dem Auto (bis 4 Personen) oder 180 € mit dem Van (5–10). Buchen Sie beide Wege auf SIMplifica, den PR1-Slot so spät, dass Sie PR11 vorher schaffen. Die Preise sind Richtwerte."],
        "pl": ["Jedź autobusem o {dep} z Funchal, Almirante Reis stanowisko 7, do Ribeiro Frio (linia {line}, przyjazd {arr}; 2,65 € w autobusie).",
               "Przejdź PR11 Balcões tam i z powrotem (3 km, ok. 1 h 30).",
               "Taksówka zamówiona wcześniej (w Ribeiro Frio nie ma postoju taksówek) zawiezie cię z Ribeiro Frio na Pico do Areeiro.",
               "Przejdź PR1 w jedną stronę na Pico Ruivo (6,1 km, ok. 3 h), potem zejdź PR1.2 do Achada do Teixeira (ok. 1 h).",
               "Ta sama taksówka odbierze cię z Achada do Teixeira i odwiezie do Funchal.",
               "Cały dzień z taksówką kosztuje ok. 150 € samochodem (do 4 osób) lub 180 € vanem (5–10). Zarezerwuj oba szlaki w SIMplifica, okno na PR1 na tyle późno, żeby najpierw skończyć PR11. Ceny są orientacyjne."]},
    "pr11_pr10": {
        "en": ["Take the {dep} bus from Funchal, Almirante Reis bay 7, to Ribeiro Frio (line {line}, arriving {arr}; €2.65 on the bus).",
               "Walk PR11 Balcões there and back (3 km, about 1 h 30) and have a hot drink in Ribeiro Frio on your way back.",
               "Start PR10 Levada do Furado towards Portela at around 9–10 (11 km, about 4 h).",
               "Before you set off, book Táxis Machico (+351 291 962 189 / +351 291 962 480) to pick you up at the Portela viewpoint and take you down to Machico (about €15).",
               "From Machico, the bus to Funchal: {mach}.", "Book both trails on SIMplifica. Prices are indicative."],
        "pt": ["Apanhe o autocarro das {dep} no Funchal, Almirante Reis, doca 7, para o Ribeiro Frio (linha {line}, chega às {arr}; 2,65 € pagos no autocarro).",
               "Faça a PR11 Vereda dos Balcões, ida e volta (3 km, cerca de 1 h 30), e tome uma bebida quente no Ribeiro Frio no regresso.",
               "Comece a PR10 Levada do Furado em direção à Portela por volta das 9–10 h (11 km, cerca de 4 h).",
               "Antes de sair, reserve os Táxis Machico (+351 291 962 189 / +351 291 962 480) para o irem buscar ao miradouro da Portela e o levarem até Machico (cerca de 15 €).",
               "De Machico, o autocarro para o Funchal: {mach}.", "Reserve os dois percursos no SIMplifica. Os preços são indicativos."],
        "fr": ["Prenez le bus de {dep} à Funchal, Almirante Reis quai 7, pour Ribeiro Frio (ligne {line}, arrivée {arr} ; 2,65 € dans le bus).",
               "Faites le PR11 Balcões aller-retour (3 km, environ 1 h 30) et prenez une boisson chaude à Ribeiro Frio au retour.",
               "Partez sur le PR10 Levada do Furado vers Portela vers 9–10 h (11 km, environ 4 h).",
               "Avant de partir, réservez Táxis Machico (+351 291 962 189 / +351 291 962 480) pour venir vous chercher au belvédère de Portela et vous descendre à Machico (environ 15 €).",
               "De Machico, le bus pour Funchal : {mach}.", "Réservez les deux sentiers sur SIMplifica. Les prix sont indicatifs."],
        "de": ["Nehmen Sie den Bus um {dep} in Funchal, Almirante Reis Bucht 7, nach Ribeiro Frio (Linie {line}, Ankunft {arr}; 2,65 € im Bus).",
               "Gehen Sie PR11 Balcões hin und zurück (3 km, etwa 1 h 30) und trinken Sie auf dem Rückweg in Ribeiro Frio etwas Heißes.",
               "Starten Sie PR10 Levada do Furado gegen 9–10 Uhr Richtung Portela (11 km, etwa 4 h).",
               "Buchen Sie vor dem Start Táxis Machico (+351 291 962 189 / +351 291 962 480), das Sie am Aussichtspunkt Portela abholt und nach Machico bringt (etwa 15 €).",
               "Ab Machico der Bus nach Funchal: {mach}.", "Buchen Sie beide Wege auf SIMplifica. Die Preise sind Richtwerte."],
        "pl": ["Jedź autobusem o {dep} z Funchal, Almirante Reis stanowisko 7, do Ribeiro Frio (linia {line}, przyjazd {arr}; 2,65 € w autobusie).",
               "Przejdź PR11 Balcões tam i z powrotem (3 km, ok. 1 h 30) i w drodze powrotnej napij się czegoś ciepłego w Ribeiro Frio.",
               "Ruszaj na PR10 Levada do Furado w stronę Portela około 9–10 (11 km, ok. 4 h).",
               "Przed wyjściem zarezerwuj Táxis Machico (+351 291 962 189 / +351 291 962 480), żeby odebrali cię z punktu widokowego Portela i zawieźli do Machico (ok. 15 €).",
               "Z Machico autobus do Funchal: {mach}.", "Zarezerwuj oba szlaki w SIMplifica. Ceny są orientacyjne."]},
}


# IPMA's 5-day forecast (owner, 2026-11-08, after a visitor asked "Serra d'Água, forecast for tomorrow, will it be open?"
# and got "no forecast"): the same data as the site's weather card (scripts/ipma_forecast.py, five places), fetched
# when asked and kept an hour, else status.json's copy. Day names, never dates (feedback-no-dates-on-pages).
FC5_PLACES = {   # words in a place name -> the card region whose IPMA place is nearest
    "north": ("santana", "faial", "sao jorge", "boaventura", "sao vicente", "seixal", "porto moniz", "ponta delgada",
              "arco de sao jorge", "queimadas", "caldeirao verde", "ilha"),
    "west": ("rabacal", "paul da serra", "calheta", "encumeada", "serra de agua", "serra d'agua", "prazeres",
             "ponta do pargo", "fanal", "25 fontes", "risco", "bica da cana", "lombada", "jardim do mar", "ponta do sol"),
    "east": ("machico", "canical", "sao lourenco", "santa cruz", "portela", "porto da cruz", "furado", "camacha", "canico"),
    "south": ("funchal", "monte", "camara de lobos", "ribeira brava", "cabo girao", "estreito", "garajau"),
    "summit": ("areeiro", "arieiro", "ruivo", "achada do teixeira", "ribeiro frio", "curral", "balcoes", "poiso",
               "pico grande", "eira do serrado"),
}
FC5_SKY = {   # IPMA idTipoTempo -> coarse sky words
    "en": {"sun": "sunny", "part": "partly cloudy", "cloud": "cloudy", "showers": "showers", "rain": "rain",
           "heavy": "heavy rain", "thunder": "thunderstorms", "fog": "fog", "snow": "snow", "hail": "hail"},
    "pt": {"sun": "sol", "part": "parcialmente nublado", "cloud": "nublado", "showers": "aguaceiros", "rain": "chuva",
           "heavy": "chuva forte", "thunder": "trovoada", "fog": "nevoeiro", "snow": "neve", "hail": "granizo"},
    "fr": {"sun": "ensoleillé", "part": "partiellement nuageux", "cloud": "nuageux", "showers": "averses", "rain": "pluie",
           "heavy": "forte pluie", "thunder": "orages", "fog": "brouillard", "snow": "neige", "hail": "grêle"},
    "de": {"sun": "sonnig", "part": "teils bewölkt", "cloud": "bewölkt", "showers": "Schauer", "rain": "Regen",
           "heavy": "starker Regen", "thunder": "Gewitter", "fog": "Nebel", "snow": "Schnee", "hail": "Hagel"},
    "pl": {"sun": "słonecznie", "part": "częściowe zachmurzenie", "cloud": "pochmurno", "showers": "przelotne opady",
           "rain": "deszcz", "heavy": "silny deszcz", "thunder": "burze", "fog": "mgła", "snow": "śnieg", "hail": "grad"},
}
FC5_WORDS = {
    "en": {"today": "today", "tomorrow": "tomorrow", "rain": "chance of rain", "ri": ["", "light", "moderate", "heavy"],
           "wind": "wind", "days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]},
    "pt": {"today": "hoje", "tomorrow": "amanhã", "rain": "probabilidade de chuva", "ri": ["", "fraca", "moderada", "forte"],
           "wind": "vento", "days": ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]},
    "fr": {"today": "aujourd'hui", "tomorrow": "demain", "rain": "risque de pluie", "ri": ["", "faible", "modérée", "forte"],
           "wind": "vent", "days": ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]},
    "de": {"today": "heute", "tomorrow": "morgen", "rain": "Regenwahrscheinlichkeit", "ri": ["", "leicht", "mäßig", "stark"],
           "wind": "Wind", "days": ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]},
    "pl": {"today": "dziś", "tomorrow": "jutro", "rain": "szansa na deszcz", "ri": ["", "słaby", "umiarkowany", "silny"],
           "wind": "wiatr", "days": ["poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"]},
}
FC5_REGION_NAMES = {"summit": "Pico do Areeiro (summit)", "north": "Santana (north)", "west": "Bica da Cana / Rabaçal (west)",
                    "east": "Caniçal / São Lourenço (east)", "south": "Funchal (south coast)"}


def _sky(t):
    if t == 1: return "sun"
    if t in (2, 3, 25): return "part"
    if t in (19, 20, 23): return "thunder"
    if t in (8, 11, 14): return "heavy"
    if t in (6, 9, 12): return "rain"
    if t in (7, 10, 13, 15): return "showers"
    if t in (16, 17, 26): return "fog"
    if t in (18, 28): return "snow"
    if t == 21: return "hail"
    return "cloud"


def _fc5_live():
    import sys as _sys
    _sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
    import ipma_forecast
    return ipma_forecast.fetch()


_STATUS_URL = os.environ.get("STATUS_URL", "https://levadinho-madeira.com/status.json")
_status_cache = {"at": 0.0, "data": None}


def _fc5_status():
    """The live site's status.json (what visitors see), kept 5 min; the local copy only if the site can't be read.
    15 Nov real chat: the local copy in the main checkout was a week old (8 Nov blanket closure, 37 of 37 closed)
    and the bot told a visitor every classified trail was closed while 17 were open."""
    if _status_cache["data"] and time.time() - _status_cache["at"] < 300:
        return _status_cache["data"]
    try:
        with urllib.request.urlopen(_STATUS_URL, timeout=8) as r:
            data = json.load(r)
    except Exception:
        try:
            data = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "status.json")))
        except (OSError, ValueError):
            return _status_cache["data"] or {}
    _status_cache.update(at=time.time(), data=data)
    return data


def _fc5_warnings(ws, w, today):
    """IPMA warnings for Madeira merged per type (all areas): highest level, earliest start, latest end, day names."""
    rank, by = {"yellow": 1, "orange": 2, "red": 3}, {}
    for x in ws:
        if x.get("type") == "sea" or not x.get("start"):
            continue
        g = by.setdefault(x["type"], {"type": x["type"], "level": x["level"], "start": x["start"], "end": x["end"]})
        if rank.get(x["level"], 0) > rank.get(g["level"], 0):
            g["level"] = x["level"]
        g["start"], g["end"] = min(g["start"], x["start"]), max(g["end"], x["end"])

    def when(iso):
        n = (datetime.date.fromisoformat(iso[:10]) - today).days
        d = w["today"] if n <= 0 else w["tomorrow"] if n == 1 else w["days"][datetime.date.fromisoformat(iso[:10]).weekday()]
        return f"{d} {iso[11:16]}"
    return [{"level": g["level"], "type": g["type"], "from": when(g["start"]), "until": when(g["end"])} for g in by.values()]


def weather_forecast(trail: str | None = None, place: str | None = None, region: str | None = None,
                     lang: str = "en") -> dict:
    """IPMA's official forecast for the next 5 days (today + 4) as ready text per day: sky, min–max temperature,
    chance of rain and its intensity, strongest wind. For a trail's area, a place (town, trailhead) or a region
    (summit|north|west|east|south); all five areas when none matches. Also IPMA's weather warnings for Madeira and the
    trail's status. IPMA forecasts the weather; whether a closed trail reopens is IFCN's decision."""
    w, sky = FC5_WORDS[_lang(lang)], FC5_SKY[_lang(lang)]
    regions, matched = list(REGIONS), None
    if trail:
        try:
            c = _need_trail(trail)
            regions, matched = [_q("SELECT region FROM kb.trail WHERE code = %s", (c,))[0]["region"]], c
        except (ValueError, IndexError):
            place = place or trail
    if not matched and (place or region):
        if region and region.lower() in REGIONS:
            regions = [region.lower()]
        else:
            s = _plain(place or region).replace("’", "'")
            hit = [g for g, words in FC5_PLACES.items() if any(x in s for x in words)]
            if hit:
                regions = hit[:1]
    st = _fc5_status()
    fc = _live("fc5", _fc5_live) or st.get("forecast") or {}
    today = datetime.datetime.now(MADEIRA).date()
    out = {}
    for g in regions:
        lines = []
        for x in fc.get(g) or []:
            d = datetime.date.fromisoformat(x["date"])
            if not 0 <= (d - today).days <= 4:
                continue
            n = (d - today).days
            day = w["today"] if n == 0 else f"{w['tomorrow']} ({w['days'][d.weekday()]})" if n == 1 else w["days"][d.weekday()]
            bits = [sky[_sky(x.get("type"))]]
            if x.get("tmin") is not None and x.get("tmax") is not None:
                bits.append(f"{x['tmin']}–{x['tmax']}°C")
            if x.get("rain_prob") is not None:
                bits.append(f"{w['rain']} {x['rain_prob']}%" + (f" ({w['ri'][x['rain_int']]})" if (x.get("rain_int") or 0) >= 1 else ""))
            if x.get("wind_kmh") is not None:
                bits.append(f"{w['wind']} {x['wind_kmh']} km/h")
            lines.append(day + ": " + ", ".join(bits))
        if lines:
            out[FC5_REGION_NAMES[g]] = lines
    head = {"en": "IPMA forecast for", "pt": "Previsão do IPMA para", "fr": "Prévision de l'IPMA pour",
            "de": "IPMA-Vorhersage für", "pl": "Prognoza IPMA dla"}[_lang(lang)]
    res = {"forecast": out or None,
           "text": "\n\n".join(f"{head} {area}:\n" + "\n".join("• " + x for x in lines) for area, lines in out.items()) or None,
           "warnings_now": _fc5_warnings(st.get("ipma_warnings") or [], w, today),
           "bad_weather_days_coming": [{"day": w["days"][datetime.date.fromisoformat(x["date"]).weekday()],
                                        "why": x.get("reasons")} for x in ((st.get("outlook") or {}).get("days") or [])
                                       if datetime.date.fromisoformat(x["date"]) > today],
           "note": "IPMA's official forecast (Portuguese weather service). Copy the lines of text for the day(s) asked, "
                   "with its heading (the area it is for); no weather emoji. Days by name, never "
                   "dates. Whether a closed trail reopens is IFCN's decision, announced by IFCN in a communiqué on its homepage and social media; we can't "
                   "predict it." + (
                       # only during an island-wide closure: on 13 Nov (20 of 37 closed) the model read "past warnings
                       # closed all trails" as today's news and told a visitor every trail was closed
                       " During past IPMA warnings IFCN closed all classified trails, so a wet or windy day ahead "
                       "means: book flexibly." if (st.get("alert") or {}).get("blanket") == "closed" else ""),
           "source": {"name": "IPMA", "url": "https://www.ipma.pt/pt/otempo/prev.localidade.hora/#Madeira"}}
    if matched:
        tr = next((x for x in st.get("trails") or [] if x.get("code") == matched), None)
        if tr:
            note = tr.get("note")
            res["trail_status_now"] = {"trail": matched, "status": tr.get("status"),
                                       "note": note.get(_lang(lang)) or note.get("en") if isinstance(note, dict) else note}
    return res


# ---- local_time: Madeira's clock against the visitor's (owner, 25 Nov 2026) ------------------------------------
# 25 Nov real chat (PL, booking page): "jaki to będzie czas w Warszawie" got the contact centre's details again. The
# answer comes from the system's time-zone database (zoneinfo), never from the model. An unknown place gets a fixed
# "I don't know" sentence.
_TZ_ALIAS = [  # (zone, name, words in the 5 languages, matched on the folded text)
    ("Europe/Warsaw", "Poland (Warsaw)", r"poland|polen|pologne|polonia|polsk\w*|polsc\w*|warsaw|warschau|varsovi\w*|"
                                         r"warszaw\w*|krakow\w*|cracow|krakau|gdansk\w*|wroclaw\w*|poznan\w*|katowic\w*|lodz\w*"),
    ("Europe/Berlin", "Germany (Berlin)", r"germany|deutschland|allemagne|alemanha|niemc\w*|niemiec\w*|niemcz\w*|berlin\w*|"
                                          r"munich|munchen|muenchen|monachium|hamburg\w*|frankfurt\w*|koln|cologne|dusseldorf|stuttgart"),
    ("Europe/Paris", "France (Paris)", r"france|frankreich|franca|francj\w*|paris|paryz\w*|lyon|marseille|toulouse|nantes|bordeaux"),
    ("Europe/London", "United Kingdom (London)", r"uk|u\.k\.?|united kingdom|great britain|britain|england|scotland|wales|"
                                                 r"royaume[- ]uni|angleterre|reino unido|inglaterra|grossbritannien|"
                                                 r"anglia|anglii|wielk\w* brytani\w*|london\w*|londres|londyn\w*|"
                                                 r"manchester|edinburgh|glasgow|birmingham|bristol|leeds|liverpool"),
    ("Europe/Dublin", "Ireland (Dublin)", r"ireland|irland\w*|irlanda|dublin\w*"),
    ("Europe/Lisbon", "mainland Portugal (Lisbon)", r"lisbon|lisboa|lisbonne|lissabon|lizbon\w*|porto(?! (moniz|santo|da cruz|novo))|"
                                                    r"mainland portugal|portugal continental|continente|faro"),
    ("Europe/Madrid", "Spain (Madrid)", r"spain|espanha|espagne|spanien|hiszpani\w*|madrid|madryt\w*|barcelon\w*"),
    ("Europe/Amsterdam", "the Netherlands (Amsterdam)", r"netherlands|holland\w*|holandi\w*|niederlande|pays[- ]bas|paises baixos|amsterdam\w*|rotterdam"),
    ("Europe/Brussels", "Belgium (Brussels)", r"belgium|belgique|belgien|belgica|belgi[ai]|bruxel\w*|brussel\w*|bruksel\w*"),
    ("Europe/Zurich", "Switzerland (Zurich)", r"switzerland|schweiz|suisse|suica|szwajcari\w*|zurich|zurych\w*|geneva|geneve|genf|genebra|basel"),
    ("Europe/Vienna", "Austria (Vienna)", r"austria|austrii|osterreich|oesterreich|autriche|wien|vienna|vienne|viena|wieden\w*|wiedni\w*"),
    ("Europe/Rome", "Italy (Rome)", r"italy|italien|italie|italia|wloch\w*|wlosz\w*|rome|roma|rom|rzym\w*|milan\w*|mediolan\w*"),
    ("Europe/Copenhagen", "Denmark (Copenhagen)", r"denmark|danemark|dinamarca|danii|copenhagen|kopenhag\w*|copenhague"),
    ("Europe/Stockholm", "Sweden (Stockholm)", r"sweden|schweden|suede|suecia|szwecj\w*|stockholm\w*|sztokholm\w*|estocolmo"),
    ("Europe/Oslo", "Norway (Oslo)", r"norway|norwegen|norvege|noruega|norwegi\w*|oslo"),
    ("Europe/Helsinki", "Finland (Helsinki)", r"finland|finnland|finlande|finlandi\w*|helsinki\w*"),
    ("Europe/Prague", "Czechia (Prague)", r"czechia|czech republic|tschechien|tchequie|chequia|czech\w*|prague|prag|praha|pradze|praga"),
]
_TZ_ALIAS = [(z, n, re.compile(rf"\b(?:{w})\b")) for z, n, w in _TZ_ALIAS]
_TZ_MANY = re.compile(r"\b(usa|u\.s\.a?\.?|united states|america|ameryk\w*|stany|stanach|etats[- ]unis|estados unidos|"
                      r"vereinigte staaten|canada|kanad\w*|brazil|brasil\w*|bresil|brazyli\w*|australi\w*|russia|"
                      r"russland|russie|rosj\w*|mexico|mexiko|meksyk\w*|indonesia|kazakhstan)\b")
_TZ_MADEIRA = re.compile(r"\b(madeir\w*|mader\w*|madere|funchal\w*)\b")
_TZ_SKIP = ("Antarctica/", "Etc/", "America/Indiana/", "America/Kentucky/", "America/North_Dakota/", "Atlantic/Madeira")
_TZ_CITIES = None
_CLOCK = re.compile(r"\b([01]?\d|2[0-3])\s?[:hH.]\s?([0-5]\d)\b")
# also a bare hour inside a range or before "h" / "Uhr": "9–12:30", "9 h–12 h 30", "14 Uhr"
_CLOCK_ANY = re.compile(r"\b([01]?\d|2[0-3])(?:\s?[:hH.]\s?([0-5]\d)\b|\s?[hH]\b|(?=\s?[–—-]\s?\d)|(?=\s?[Uu]hr\b))")
TZ_UNKNOWN = {
    "en": "I don't know the time zone of that place. In Madeira it is {t} now.",
    "pt": "Não sei qual é o fuso horário desse lugar. Na Madeira são agora {t}.",
    "fr": "Je ne connais pas le fuseau horaire de cet endroit. À Madère, il est {t} en ce moment.",
    "de": "Die Zeitzone dieses Ortes kenne ich nicht. Auf Madeira ist es jetzt {t} Uhr.",
    "pl": "Nie znam strefy czasowej tego miejsca. Na Maderze jest teraz {t}.",
}
TZ_WHICH_CITY = {
    "en": "That country has several time zones. Which city do you mean?",
    "pt": "Esse país tem vários fusos horários. A que cidade se refere?",
    "fr": "Ce pays a plusieurs fuseaux horaires. De quelle ville parlez-vous ?",
    "de": "Dieses Land hat mehrere Zeitzonen. Welche Stadt meinen Sie?",
    "pl": "Ten kraj ma kilka stref czasowych. O które miasto chodzi?",
}


def _tz_fold(t):
    import unicodedata
    t = (t or "").lower().replace("ł", "l").replace("ß", "ss")
    return "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))


def tz_place(text):
    """('zone', 'Europe/Warsaw', 'Poland (Warsaw)') | ('many', None, word) | ('madeira', …) | None, from free text."""
    global _TZ_CITIES
    f = _tz_fold(text)
    for zone, name, rx in _TZ_ALIAS:
        if rx.search(f):
            return "zone", zone, name
    m = _TZ_MANY.search(f)
    if _TZ_CITIES is None:
        _TZ_CITIES = {}
        for z in zoneinfo.available_timezones():
            if "/" in z and not z.startswith(_TZ_SKIP):
                city = _tz_fold(z.rsplit("/", 1)[1].replace("_", " "))
                if len(city) >= 4:
                    _TZ_CITIES.setdefault(city, z)
    hit = max((c for c in _TZ_CITIES if re.search(rf"\b{re.escape(c)}\b", f)), key=len, default=None)
    if hit:
        return "zone", _TZ_CITIES[hit], _TZ_CITIES[hit].rsplit("/", 1)[1].replace("_", " ")
    if m:
        return "many", None, m.group(1)
    if _TZ_MADEIRA.search(f):
        return "madeira", "Atlantic/Madeira", "Madeira"
    return None


def local_time(city_or_country: str, madeira_times: str | None = None, lang: str = "en") -> dict:
    """The time now in Madeira and in another place, and the difference between the two (time-zone database).
    city_or_country: the city or country exactly as the visitor wrote it (Warszawie, Polen, London, New York), or Madeira.
    madeira_times: Madeira clock times to convert to that place's time, as they were written
    (e.g. "9:00–12:30 and 14:00–17:30"); leave out for just the time now and the difference."""
    now = datetime.datetime.now(zoneinfo.ZoneInfo("Atlantic/Madeira"))
    out = {"madeira_now": f"{now:%H:%M}",
           "madeira_rule": "Opening hours, phone-line hours, timetables and SIMplifica slots in Madeira are in Madeira "
                           "local time.",
           "source": {"name": "IANA time-zone database", "url": None}}
    got = tz_place(city_or_country)
    if not got:
        return {"reply_exactly": TZ_UNKNOWN[_lang(lang)].format(t=out["madeira_now"])}
    kind, zone, name = got
    if kind == "many":
        return {"reply_exactly": TZ_WHICH_CITY[_lang(lang)]}
    if kind == "madeira":
        return out
    there = now.astimezone(zoneinfo.ZoneInfo(zone))
    diff = (there.utcoffset() - now.utcoffset()).total_seconds() / 3600
    n = f"{abs(diff):g} hour" + ("" if abs(diff) == 1 else "s")
    out.update(place=name, there_now=f"{there:%H:%M}",
               difference_today=(f"{name} is on the same time as Madeira" if not diff else
                                 f"{name} is {n} {'later than (ahead of)' if diff > 0 else 'earlier than (behind)'} Madeira"))
    zi = zoneinfo.ZoneInfo(zone)

    def conv(m):
        src = now.replace(hour=int(m.group(1)), minute=int(m.group(2) or 0), second=0, microsecond=0)
        dst = src.astimezone(zi)
        day = (dst.date() - src.date()).days
        return f"{dst:%H:%M}" + (" (next day)" if day > 0 else " (day before)" if day < 0 else "")

    span = " ".join((madeira_times or "").split())
    if _CLOCK_ANY.search(span):
        # the visitor's own wording with each time replaced, so ranges stay ranges ("9:00–12:30" → "10:00–13:30")
        out["converted"] = f"{span} in Madeira = {_CLOCK_ANY.sub(conv, span)} in {name}"
        out.update(diff_hours=diff, madeira_span=span, converted_span=_CLOCK_ANY.sub(conv, span))
    return out


def day_plan(plan: str, day: str | None = None, lang: str = "en") -> dict:
    """A ready-made answer to quote word for word, with that day's bus times filled in (owner's plans).
    plan: portela_back = getting back to Funchal from Portela (end of PR10 Levada do Furado, start of PR5);
    pr11_pr10 = Balcões (PR11) and Levada do Furado (PR10) on the same day without a car;
    pr11_pr1 = Balcões (PR11) and PR1 (Areeiro → Pico Ruivo → Achada do Teixeira) on the same day without a car.
    day: the day the visitor means (today, tomorrow, a weekday, sat, sun_hol…); today if not given."""
    if plan not in PLAN_TEXT:
        return {"error": f"plan must be one of {sorted(PLAN_TEXT)}"}
    day = day or "today"
    lines = PLAN_TEXT[plan][_lang(lang)]
    mach = sorted({t["dep"] for t in bus(from_stop="Machico", to_stop="Funchal", day=day)["trips"] if t["dep"] >= "13:00"})
    fill = {"mach": ", ".join(mach) or "—"}
    if plan in ("pr11_pr10", "pr11_pr1"):
        up = sorted(bus(from_stop="Funchal", to_stop="Ribeiro Frio", day=day)["trips"], key=lambda t: t["dep"])
        if not up:
            return {"error": "no bus from Funchal to Ribeiro Frio that day in our data"}
        fill.update(dep=up[0]["dep"], arr=up[0]["arr"] or "?", line=up[0]["line"])
    text = "\n".join((f"{n}) " if n < len(lines) else "") + s.format(**fill) for n, s in enumerate(lines, 1))
    return {"text": text, "note": "Reply with this text exactly as it is, nothing before or after it.",
            "source": {"name": "Bus timetables (SIGA / Horários do Funchal); Táxis Machico from IFCN's PR10 and PR5 panels; "
                               "the taxi prices are a hiker's report", "url": None}}
