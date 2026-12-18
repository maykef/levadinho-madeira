#!/usr/bin/env python3
"""Storm-ready status (owner, 2026-10-10): blanket trail closures and IPMA warnings.

IFCN closes ALL classified trails when IPMA issues weather warnings (Jan, Mar, May 2026). It announces that as a
separate notice ("todos os percursos pedestres classificados da RAM estarão encerrados no dia 03 de março de 2026")
in its AVISOS category, then a reopening notice ("a partir de amanhã, dia 05 de março de 2026, os percursos pedestres
classificados da RAM ... já se encontram transitáveis"). The trail list we scrape (article 627) is not necessarily
updated, so on exactly those days the board would still say OPEN.

Two signals, both official:
1. blanket():  the newest closure / reopening notice on IFCN's AVISOS category page (newest first). A closure that
   is in force (its day has come and no newer reopening is in force) closes every trail on the board. A closure
   announced for a later day is reported as "announced" (the board keeps today's statuses). FAILS LOUD when the page
   can't be read or parsed, like the main status scrape: a wrong "all open" is worse than yesterday's board.
2. ipma_alert(): orange/red IPMA warnings for Madeira (north coast, south coast, mountains; not Porto Santo), in force
   now or starting within 24 h. Degrades gracefully ({"ok": False}): it only drives the banner, never a status.

3. trail_closures() (2026-10-11, owner: "show closure dates"): IFCN's dated closures of ONE trail or a section of it
   ("nos dias 14 a 17 e 21 a 22 de setembro de 2026, estará encerrado o troço do PR1 ..."), found in any notice on
   the same page, also inside the long standing article. Each becomes "announced" (before its first day), "closed"
   (on one of its days: the updater closes that trail, or marks it PARTIAL when only a section closes) or is dropped
   once all its days are past. FAILS LOUD when a notice closes a trail but its dates can't be read.

Dry test: STORM_FIXTURE_IFCN=<html file> and STORM_FIXTURE_IPMA=<json file> replace the live fetches; STORM_TODAY
(YYYY-MM-DD) and STORM_NOW (ISO) fix the clock. `python3 scripts/storm.py` prints what the updater would see.
"""
import datetime
import html
import json
import os
import re
import sys
import zoneinfo

TZ = zoneinfo.ZoneInfo("Atlantic/Madeira")
IFCN_AVISOS_CAT = "https://ifcn.madeira.gov.pt/pt/?view=category&id=146"
IPMA_WARNINGS = "https://api.ipma.pt/open-data/forecast/warnings/warnings_www.json"
IPMA_PAGE = "https://www.ipma.pt/pt/otempo/prev-sam/?p=MAD"
UA = {"User-Agent": "Mozilla/5.0 (compatible; LevadinhoStatusBot/5.0; +https://levadinho-madeira.com)"}
MADEIRA_AREAS = {"MCN": "north", "MCS": "south", "MRM": "mountains"}   # MPS = Porto Santo, no trails on our board
LEVELS = {"yellow": 1, "orange": 2, "red": 3}   # storm mode counts yellow too (owner, 2026-11-08: IFCN closed every trail on a yellow)
ALL_LEVELS = {"yellow": 1, "orange": 2, "red": 3}   # the weather card shows every level (owner, 2026-11-08)
TYPE_KEY = {"Vento": "wind", "Precipitação": "rain", "Trovoada": "thunder", "Nevoeiro": "fog", "Neve": "snow",
            "Agitação Marítima": "sea", "Tempo Quente": "heat", "Tempo Frio": "cold"}

MONTHS = {"janeiro": 1, "fevereiro": 2, "março": 3, "marco": 3, "abril": 4, "maio": 5, "junho": 6, "julho": 7,
          "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12}
DATE_RE = re.compile(r"(\d{1,2})\s+de\s+(" + "|".join(MONTHS) + r")(?:\s+de\s+(\d{4}))?", re.I)
RAM = r"(?:RAM|Regi[aã]o\s+Aut[oó]noma\s+da\s+Madeira)"
CLOSURE_RE = re.compile(r"todos\s+os\s+percursos\s+pedestres\s+classificados.{0,160}?encerr"
                        r"|encerr\w*\s+(?:de\s+)?todos\s+os\s+percursos\s+pedestres\s+classificados", re.I | re.S)
REOPEN_RE = re.compile(r"(?:os|todos\s+os)\s+percursos\s+pedestres\s+classificados\s+da\s+" + RAM +
                       r".{0,200}?(?:transit[aá]veis|reabert|reabr)", re.I | re.S)
# IFCN's standing trail list (article 627, the source of the normal board) sits in the same category.
STANDING_LIST_RE = re.compile(r"seguintes\s+percursos\s+pedestres\s+classificados\s+se\s+encontram|ENCERRADOS\s*/\s*CONDICIONADOS")
UNTIL_WARNING_RE = re.compile(r"enquanto\s+se\s+mantiver|at[eé]\s+(?:nova\s+)?(?:indica|aviso|informa)", re.I)


def _today():
    return datetime.date.fromisoformat(os.environ["STORM_TODAY"]) if os.environ.get("STORM_TODAY") else datetime.datetime.now(TZ).date()


def _now():
    return datetime.datetime.fromisoformat(os.environ["STORM_NOW"]).replace(tzinfo=TZ) if os.environ.get("STORM_NOW") else datetime.datetime.now(TZ)


_PAGES = {}


def _get(url, fixture_env):
    fx = os.environ.get(fixture_env)
    if fx:
        return open(fx, encoding="utf-8").read()
    if url in _PAGES:                      # one fetch per run: blanket() and trail_closures() read the same page
        return _PAGES[url]
    r = patient_get(url)
    r.encoding = r.encoding or "utf-8"
    _PAGES[url] = r.text
    return r.text


PATIENT_WAITS = (20, 60, 120)   # seconds between attempts (owner, 2026-11-08: "IFCN is very slow, but not down")


def patient_get(url, headers=None):
    """GET with a long timeout and 4 attempts over ~3.5 min: IFCN's server is slow and sometimes answers 404/5xx for a
    moment. Raises the last error when every attempt failed (the callers fail loud or fall back, as before)."""
    import time
    import requests
    last = None
    for wait in (0,) + PATIENT_WAITS:
        if wait:
            print(f"slow source, retrying in {wait} s: {url} ({last})", file=sys.stderr)
            time.sleep(wait)
        try:
            r = requests.get(url, headers=headers or UA, timeout=(30, 120))
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            last = e
            code = getattr(getattr(e, "response", None), "status_code", None)
            if code is not None and 400 <= code < 500 and code not in (404, 408, 429):
                break                       # a real client error: waiting won't help
    raise last


def _text(fragment):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", fragment, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t))).strip()


def _dates(text, today):
    out = []
    for d, m, y in DATE_RE.findall(text):
        try:
            out.append(datetime.date(int(y) if y else today.year, MONTHS[m.lower()], int(d)))
        except ValueError:
            pass
    return out


def _notice_dates(text, today, rx):
    """Dates that belong to the closure/reopening sentence itself. 10 Nov 2026: IFCN's closure notice shared a
    category item with the PR16 notice ("modelo de taxas ... em vigor desde o dia 01 de janeiro de 2026"); min() of
    every date in the item gave 1 Jan, and the site showed all 37 trails CLOSED today instead of announced for the
    11th, for 20 minutes. Only dates from the match to 200 characters after it count, and never one over 30 days old."""
    m = rx.search(text)
    ds = _dates(text[m.start():m.end() + 200], today) if m else []
    return [d for d in (ds or _dates(text, today)) if d >= today - datetime.timedelta(days=30)]


def notices(page_html):
    """IFCN AVISOS category page -> [notice text], newest first. Fatal if the page structure changed."""
    parts = page_html.split("com-content-category-blog__item")[1:]
    if not parts:
        sys.exit("FATAL: IFCN AVISOS category page has no notice items — page changed?")
    return [_text(p.split("com-content-category-blog__item")[0]) for p in parts]


def classify(text):
    # 9 Nov 2026: IFCN put its reopening at the TOP of the standing list (article 627), not in a notice of its own:
    # a closure or reopening in the article's first sentences counts; the list further down doesn't.
    head = text[:600]
    if STANDING_LIST_RE.search(text) and not CLOSURE_RE.search(head) and not REOPEN_RE.search(head):
        return None
    if STANDING_LIST_RE.search(text):
        text = head
    if REOPEN_RE.search(text) and not re.search(r"estar[aã]o\s+encerrad|ser[aã]o\s+encerrad", text, re.I):
        return "reopen"
    if CLOSURE_RE.search(text):
        return "closure"
    return None


# Owner's hold (2026-11-09): IFCN took its 8 Nov closure notice down and put back its pre-storm list (dated 2 Nov)
# without announcing a reopening, with IPMA warnings for Tue-Wed; the owner: "change everything back to closed".
# While scripts/blanket_hold.json exists ({"from": "YYYY-MM-DD"}) the blanket closure stays in force whatever IFCN's
# pages say; only deleting the file lifts it. Not used by the --fixture tests (page_html given).
HOLD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "blanket_hold.json")


def blanket(page_html=None):
    """Owner's hold first (optionally timed: {"from": day, "at": "YYYY-MM-DDTHH:MM"} Madeira time = closed from then;
    before then IFCN's pages decide and the result carries "closing_at"), else IFCN's notices (_blanket_ifcn)."""
    if page_html is None and os.path.exists(HOLD):
        try:
            h = json.load(open(HOLD))
        except (OSError, ValueError):
            h = {}
        at = h.get("at")
        if at and _now() < datetime.datetime.fromisoformat(at).replace(tzinfo=TZ):
            out = _blanket_ifcn(None, use_hold=False)
            out["closing_at"] = at
        else:
            out = _blanket_ifcn(page_html)
        if h.get("storm") and _today().isoformat() == h.get("from"):   # the owner's storm notice, on the hold's day only
            out["storm"] = h["storm"]
        return out
    return _blanket_ifcn(page_html)


def _blanket_ifcn(page_html=None, use_hold=True):
    """{"state": None|"closed"|"announced", "from": date|None, "reopen": date|None, "text": pt notice, "source": url}
    (+ "last": the last day a dated closure notice names; update_status uses it with IFCN's restored list)."""
    if use_hold and page_html is None and os.path.exists(HOLD):
        try:
            h = json.load(open(HOLD))
        except (OSError, ValueError):
            h = {}
        return {"state": "closed", "from": h.get("from"), "reopen": None, "text": "", "source": IFCN_AVISOS_CAT,
                "hold": True}
    today = _today()
    items = notices(page_html if page_html is not None else _get(IFCN_AVISOS_CAT, "STORM_FIXTURE_IFCN"))
    out = {"state": None, "from": None, "reopen": None, "text": "", "source": IFCN_AVISOS_CAT}
    for text in items:                       # newest first: the first closure/reopening notice decides
        kind = classify(text)
        if kind == "reopen":
            ds = _notice_dates(text, today, REOPEN_RE)
            reopen = max(ds) if ds else None
            if reopen and reopen > today:    # announced for a later day: still closed until then
                out.update(state="closed", reopen=reopen.isoformat(), text=text)
            return out
        if kind == "closure":
            ds = _notice_dates(text, today, CLOSURE_RE)
            start = min(ds) if ds else None
            if ds:   # last day the notice names. It does NOT end the closure: in March 2026 "encerrados no dia 03"
                out["last"] = max(ds).isoformat()   # stayed closed on the 4th, reopened by a notice on the 5th
            if start and start > today:
                out.update(state="announced", **{"from": start.isoformat()}, text=text)
            else:
                out.update(state="closed", **{"from": start.isoformat() if start else None}, text=text)
            return out
    return out


# ---- dated closures of one trail (2026-10-11) -------------------------------------------------------------------
MON = "|".join(MONTHS)
ANNOUNCE_SPLIT = re.compile(r"(?=O\s+Instituto\s+das\s+Florestas|O\s+IFCN\s+(?:informa|vem|comunica))")
TRAIL_CODE_RE = re.compile(r"\bPR\s?(\d{1,2}(?:\.\d{1,2})?)\b")
TRAIL_CLOSE_RE = re.compile(r"(?:estar[aáã]o?|ser[aáã]o?|ficar[aáã]o?|permanecer[aáã]o?|encontra-se|encontram-se)\s+"
                            r"(?:temporariamente\s+)?encerrad|\bencerramento\b", re.I)
FUTURE_CLOSE_RE = re.compile(r"(?:estar[aá]|ser[aá]|estar[aã]o|ser[aã]o|ficar[aá]|ficar[aã]o)\s+"
                             r"(?:temporariamente\s+)?encerrad|encerramento\s+(?:ter[aá]|vai)", re.I)
NOT_CLOSURE_RE = re.compile(r"mantendo-se\s+o\s+percurso\s+aberto|percurso\s+mant[eé]m-se\s+aberto", re.I)
CROSS_RE = re.compile(rf"(\d{{1,2}})\s+de\s+({MON})(?:\s+de\s+(\d{{4}}))?\s*(?:a|até(?:\s+ao?)?(?:\s+dia)?|-|–)\s*"
                      rf"(\d{{1,2}})\s+de\s+({MON})(?:\s+de\s+(\d{{4}}))?", re.I)
LIST_RE = re.compile(rf"(\d{{1,2}}(?:\s*(?:a|-|–|e|,)\s*\d{{1,2}})*)\s+de\s+({MON})(?:\s+de\s+(\d{{4}}))?", re.I)
PERIOD_RE = re.compile(rf"in[ií]cio\s+(?:no\s+dia\s+)?(\d{{1,2}})\s+de\s+({MON})(?:\s+de\s+(\d{{4}}))?.{{0,120}}?"
                       rf"per[ií]odo\s+(?:m[ií]nimo\s+)?(?:de\s+|previsto\s+de\s+)?(\d{{1,3}})\s+dias", re.I | re.S)
FROM_RE = re.compile(rf"a\s+partir\s+d[eo]\s+(?:dia\s+)?(\d{{1,2}})\s+de\s+({MON})(?:\s+de\s+(\d{{4}}))?", re.I)
# The reopening day is not a closure day (18 Dec 2026: "encerrado amanhã, sábado, dia 19 de dezembro, sendo reaberto no
# domingo, dia 20 de dezembro" was read as closed on 19 and 20). The reopening word up to its own date is left out
# (never across a closure word).
REOPEN_DAY_RE = re.compile(rf"\b(?:reabert[oa]s?|reabertura|reabr\w+|reabre(?:m)?)\b(?:(?!encerr)[^.;]){{0,60}}?\d{{1,2}}\s+de\s+(?:{MON})"
                           rf"(?:\s+de\s+\d{{4}})?", re.I)


def _day(d, m, y, today):
    return datetime.date(int(y) if y else today.year, MONTHS[m.lower()], int(d))


def closure_ranges(text, today):
    """Portuguese closure dates -> [(first, last)] (last None = until IFCN says otherwise). Empty when none."""
    text = REOPEN_DAY_RE.sub(" ", text)
    m = PERIOD_RE.search(text)
    if m:
        first = _day(m[1], m[2], m[3], today)
        return [(first, first + datetime.timedelta(days=int(m[4]) - 1))]
    out, rest = [], text
    for m in CROSS_RE.finditer(text):
        out.append((_day(m[1], m[2], m[3] or m[6], today), _day(m[4], m[5], m[6], today)))
    rest = CROSS_RE.sub(" ", text)
    for m in LIST_RE.finditer(rest):
        for a, b in re.findall(r"(\d{1,2})(?:\s*(?:a|-|–)\s*(\d{1,2}))?", m[1]):
            out.append((_day(a, m[2], m[3], today), _day(b or a, m[2], m[3], today)))
    if not out:
        m = FROM_RE.search(text)
        if m:
            out.append((_day(m[1], m[2], m[3], today), None))
    return sorted(set(out), key=lambda r: r[0])


def _sentence(chunk, code):
    """The notice's own words about the closure (from its closure sentence on), without the 'IFCN informs that' opening."""
    parts = re.split(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÂÊÔÃÕÇ])", chunk)
    i = next((n for n, s in enumerate(parts) if re.search(rf"\bPR\s?{re.escape(code[2:])}\b", s) and TRAIL_CLOSE_RE.search(s)),
             next((n for n, s in enumerate(parts) if TRAIL_CLOSE_RE.search(s)), 0))
    # the closure sentence and what follows it (what stays open), without the closing thanks; at most 4 sentences
    pick = " ".join(s for s in parts[i:i + 4] if not re.search(r"agradece|compreens[aã]o|colabora[cç][aã]o", s, re.I))
    pick = re.sub(r"^O\s+(?:Instituto\s+das\s+Florestas\s+e\s+Conserva[cç][aã]o\s+da\s+Natureza(?:,\s*IP-RAM)?|IFCN)"
                  r"(?:\s+vem,?\s+por\s+este\s+meio(?:\s+e\s+para\s+os\s+devidos\s+efeitos)?,?)?\s+informa(?:r)?\s+que,?\s*",
                  "", pick.strip(), flags=re.I)
    return pick[:1].upper() + pick[1:]


def trail_closures(page_html=None):
    """[{"codes", "ranges": [[first, last|None]], "state": "announced"|"closed", "section": bool, "text": pt sentence,
    "source"}], dated closures of single trails that are in force today or still to come (past ones dropped)."""
    today = _today()
    items = notices(page_html if page_html is not None else _get(IFCN_AVISOS_CAT, "STORM_FIXTURE_IFCN"))
    out, seen = [], set()
    for item in items:
        for chunk in ANNOUNCE_SPLIT.split(item):
            if STANDING_LIST_RE.search(chunk) or CLOSURE_RE.search(chunk) or NOT_CLOSURE_RE.search(chunk):
                continue                  # the standing list, island-wide closures (blanket()), open-with-detours
            codes = sorted({"PR" + c for c in TRAIL_CODE_RE.findall(chunk)})
            if not codes or not TRAIL_CLOSE_RE.search(chunk):
                continue
            sentence = _sentence(chunk, codes[0])
            ranges = closure_ranges(sentence, today) or closure_ranges(chunk, today)
            if not ranges and not FUTURE_CLOSE_RE.search(chunk):
                continue                  # "encontra-se encerrado", no dates: today's state, the standing list has it
            if not ranges:
                sys.exit(f"FATAL: IFCN notice closes {', '.join(codes)} but its dates can't be read: {chunk[:300]!r}")
            ranges = [(f, l) for f, l in ranges if l is None or l >= today]   # the days still to come (or today)
            if not ranges:
                continue                  # all its days are past
            key = (tuple(codes), tuple(ranges))
            if key in seen:
                continue
            seen.add(key)
            closed = any(first <= today and (last is None or today <= last) for first, last in ranges)
            out.append({"codes": codes, "ranges": [[f.isoformat(), l.isoformat() if l else None] for f, l in ranges],
                        "state": "closed" if closed else "announced",
                        "section": bool(re.search(r"\btro[cç]o\b|\bsec[cç][aã]o\b|\bentre\s+o", sentence, re.I)),
                        "text": sentence, "source": IFCN_AVISOS_CAT})
    return out


# Closure dates in each site language (owner, 2026-10-11: closure dates are shown; no other dates on the site).
MONTH_NAMES = {
    "en": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"],
    "pt": ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"],
    "fr": ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"],
    "de": ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"],
    "pl": ["stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca", "sierpnia", "września", "października", "listopada", "grudnia"],
}
AND = {"en": " and ", "pt": " e ", "fr": " et ", "de": " und ", "pl": " i "}
FROM = {"en": "from {d}", "pt": "a partir de {d}", "fr": "à partir du {d}", "de": "ab {d}", "pl": "od {d}"}


def fmt_ranges(ranges, lang):
    """[[first, last]] -> '14–17 and 21–22 September' / '14 a 17 e 21 a 22 de setembro' / ... (no year)."""
    lang = lang if lang in MONTH_NAMES else "en"
    M = MONTH_NAMES[lang]
    rs = [(datetime.date.fromisoformat(f), datetime.date.fromisoformat(l) if l else None) for f, l in ranges]

    def day(d):
        return f"{d.day}." if lang == "de" else str(d.day)

    def full(d):
        return {"pt": f"{d.day} de {M[d.month - 1]}", "de": f"{d.day}. {M[d.month - 1]}"}.get(lang, f"{d.day} {M[d.month - 1]}")

    def span(f, l, month=True):
        if l is None:
            return FROM[lang].format(d=full(f))
        if f == l:
            return full(f) if month else day(f)
        if f.month != l.month:
            sep = " a " if lang == "pt" else "–"
            return full(f) + sep + full(l)
        sep = " a " if lang == "pt" else "–"
        if lang == "fr":
            return f"du {f.day} au {l.day}" + (f" {M[l.month - 1]}" if month else "")
        return day(f) + sep + (full(l) if month else day(l))

    same = len({(f.month, (l or f).month) for f, l in rs}) == 1 and all(l and f.month == l.month for f, l in rs)
    if same and len(rs) > 1:          # one month: '14–17 and 21–22 September'
        parts = [span(f, l, month=False) for f, l in rs]
        tail = {"pt": f" de {M[rs[0][0].month - 1]}"}.get(lang, f" {M[rs[0][0].month - 1]}")
        return ", ".join(parts[:-1]) + AND[lang] + parts[-1] + tail
    parts = [span(f, l) for f, l in rs]
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + AND[lang] + parts[-1]


CLOSURE_HEAD = {
    "announced": {"en": "IFCN has announced a closure: {d}.", "pt": "O IFCN anunciou um encerramento: {d}.",
                  "fr": "L'IFCN a annoncé une fermeture : {d}.", "de": "Das IFCN hat eine Sperrung angekündigt: {d}.",
                  "pl": "IFCN zapowiedział zamknięcie: {d}."},
    "closed": {"en": "Closed today by an IFCN notice ({d}).", "pt": "Encerrado hoje por aviso do IFCN ({d}).",
               "fr": "Fermé aujourd'hui par un avis de l'IFCN ({d}).", "de": "Heute laut IFCN-Hinweis gesperrt ({d}).",
               "pl": "Dziś zamknięty zgodnie z komunikatem IFCN ({d})."},
    "section": {"en": "Section closed today by an IFCN notice ({d}).", "pt": "Troço encerrado hoje por aviso do IFCN ({d}).",
                "fr": "Tronçon fermé aujourd'hui par un avis de l'IFCN ({d}).", "de": "Abschnitt heute laut IFCN-Hinweis gesperrt ({d}).",
                "pl": "Odcinek dziś zamknięty zgodnie z komunikatem IFCN ({d})."},
}


def closure_text(c, detail):
    """{lang: head + IFCN's sentence}: the head carries our formatted dates, `detail` is IFCN's sentence per language."""
    kind = c["state"] if c["state"] == "announced" else ("section" if c["section"] else "closed")
    return {l: (CLOSURE_HEAD[kind][l].format(d=fmt_ranges(c["ranges"], l)) + " " + (detail.get(l) or detail.get("pt") or "")).strip()
            for l in CLOSURE_HEAD[kind]}


def ipma_alert(raw=None):
    """"all": every IPMA warning for Madeira not yet over (the whole feed, ~3 days: weather card + outlook).
    "level"/"warnings": yellow/orange/red IPMA warnings for Madeira in force now or within 24 h -> {"ok", "level", "warnings": [...]}."""
    try:
        data = json.loads(raw if raw is not None else _get(IPMA_WARNINGS, "STORM_FIXTURE_IPMA"))
        now = _now()
        horizon = now + datetime.timedelta(hours=24)
        found, every = [], []
        for w in data:
            area, level = w.get("idAreaAviso"), w.get("awarenessLevelID")
            if area not in MADEIRA_AREAS or level not in ALL_LEVELS:
                continue
            start = datetime.datetime.fromisoformat(w["startTime"]).replace(tzinfo=TZ)
            end = datetime.datetime.fromisoformat(w["endTime"]).replace(tzinfo=TZ)
            if end <= now:
                continue
            gust = re.search(r"Rajadas\s+at[ée]\s+(\d+)\s*km/h", w.get("text") or "", re.I)
            every.append({"area": MADEIRA_AREAS[area], "type": TYPE_KEY.get(w.get("awarenessTypeName", ""), "other"),
                          "level": level, "start": w["startTime"][:16], "end": w["endTime"][:16],
                          "now": start <= now, "gust": int(gust.group(1)) if gust else None})
            if start > horizon or level not in LEVELS or w.get("awarenessTypeName") == "Agitação Marítima":
                continue    # storm mode: within 24 h only, and sea alone never closes trails; "all" keeps the whole feed
            found.append({"area": MADEIRA_AREAS[area], "type": w.get("awarenessTypeName", ""), "level": level,
                          "start": w["startTime"], "end": w["endTime"], "now": start <= now})
        top = max((LEVELS[f["level"]] for f in found), default=0)
        return {"ok": True, "level": {1: "yellow", 2: "orange", 3: "red"}.get(top), "warnings": found, "all": every,
                "source": IPMA_PAGE}
    except Exception as e:
        print("ipma warnings failed (banner skipped):", e, file=sys.stderr)
        return {"ok": False}


# Fixed wording (no machine translation): the note every trail gets during a blanket closure, and its reopening day.
BLANKET_NOTE = {
    "pt": "O IFCN encerrou todos os percursos pedestres classificados (comunicado na página inicial do IFCN).",
    "en": "IFCN has closed all classified trails (communiqué on IFCN's homepage).",
    "fr": "L'IFCN a fermé tous les sentiers classés (communiqué sur la page d'accueil de l'IFCN).",
    "de": "Das IFCN hat alle klassifizierten Wege gesperrt (Mitteilung auf der Startseite des IFCN).",
    "pl": "IFCN zamknął wszystkie sklasyfikowane szlaki (komunikat na stronie głównej IFCN).",
}
REOPEN_TOMORROW = {
    "pt": " Reabrem amanhã, segundo o IFCN.", "en": " IFCN says they reopen tomorrow.",
    "fr": " Selon l'IFCN, ils rouvrent demain.", "de": " Laut IFCN öffnen sie morgen wieder.",
    "pl": " Według IFCN zostaną otwarte jutro.",
}


def blanket_note(b):
    tomorrow = (_today() + datetime.timedelta(days=1)).isoformat()
    extra = REOPEN_TOMORROW if b.get("reopen") == tomorrow else {}
    return {l: BLANKET_NOTE[l] + extra.get(l, "") for l in BLANKET_NOTE}


def apply(trails, b):
    """During a blanket closure every trail is CLOSED with the fixed note (IFCN's own per-trail status is kept
    as ifcn_status, so the board can return to it when the reopening notice is in force)."""
    if b.get("state") != "closed":
        return False
    note = blanket_note(b)
    for t in trails:
        t["ifcn_status"] = t["status"]
        t["status"] = "CLOSED"
        t["note"] = dict(note)
    return True


# IPMA's warnings ahead, as advice (owner, 2026-11-09: "if it's going to get worse, people shouldn't be doing levadas;
# Wednesday is a no, and we'll wait for IPMA's forecasts for Thursday"). Built from every IPMA rain / wind / thunder /
# snow warning for Madeira not yet over (sea alone doesn't count): what, gusts, from when (if not yet in force), until
# when. The last warning's day is "a no" (the day before when it ends before 06:00); the next day = "wait for IPMA's
# forecast". Day names and times, never dates. Fixed wording, no machine translation at run time.
AHEAD_TYPES = ("rain", "wind", "thunder", "snow")
AHEAD = {
    "en": {"head": "Exercise caution on the trails and check the latest announcements from IFCN and IPMA.", "span_f": "IPMA warnings from {s} to {e}", "span_n": "IPMA warnings until {e}",
           "body": "{span}: {what_l}. Report fallen trees, rocks or other obstacles on the trails to IFCN: ifcn@madeira.gov.pt.",
           "from": " from {d}", "and": "and", "rain": "heavy, persistent rain", "thunder": "thunderstorms", "snow": "snow",
           "wind": "strong wind", "gust_m": "gusts up to {g} km/h in the mountains", "gust": "gusts up to {g} km/h",
           "days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"], "at": "{day} {t}",
           "fc": "IPMA's forecast for {next} so far, chance of rain: {list}."},
    "pt": {"head": "Tenha sempre cuidado e consulte os últimos avisos do IFCN e do IPMA.", "span_f": "Avisos do IPMA de {s} a {e}", "span_n": "Avisos do IPMA até {e}",
           "body": "{span}: {what_l}. Comunique árvores caídas, pedras ou outros obstáculos nos percursos ao IFCN: ifcn@madeira.gov.pt.",
           "from": " a partir de {d}", "and": "e", "rain": "chuva por vezes forte e persistente", "thunder": "trovoada", "snow": "neve",
           "wind": "vento forte", "gust_m": "rajadas até {g} km/h nas regiões montanhosas", "gust": "rajadas até {g} km/h",
           "days": ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"], "at": "{day} às {t}",
           "fc": "Previsão do IPMA para {next}, por agora, probabilidade de chuva: {list}."},
    "fr": {"head": "Soyez prudent en tout temps et consultez les derniers avis de l'IFCN et de l'IPMA.", "span_f": "Avis de l'IPMA de {s} à {e}", "span_n": "Avis de l'IPMA jusqu'à {e}",
           "body": "{span} : {what_l}. Signalez les arbres tombés, les pierres ou tout autre obstacle sur les sentiers à l'IFCN : ifcn@madeira.gov.pt.",
           "from": " à partir de {d}", "and": "et", "rain": "pluie parfois forte et persistante", "thunder": "orages", "snow": "neige",
           "wind": "vent fort", "gust_m": "rafales jusqu'à {g} km/h en montagne", "gust": "rafales jusqu'à {g} km/h",
           "days": ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"], "at": "{day} {t}",
           "fc": "Prévision de l'IPMA pour {next}, pour l'instant, probabilité de pluie : {list}."},
    "de": {"head": "Seien Sie jederzeit vorsichtig und prüfen Sie die neuesten Hinweise von IFCN und IPMA.", "span_f": "IPMA-Warnungen von {s} bis {e}", "span_n": "IPMA-Warnungen bis {e}",
           "body": "{span}: {what_l}. Melden Sie umgestürzte Bäume, Steine oder andere Hindernisse auf den Wegen dem IFCN: ifcn@madeira.gov.pt.",
           "from": " ab {d}", "and": "und", "rain": "zeitweise starker, anhaltender Regen", "thunder": "Gewitter", "snow": "Schnee",
           "wind": "starker Wind", "gust_m": "Böen bis {g} km/h in den Bergen", "gust": "Böen bis {g} km/h",
           "days": ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"], "at": "{day} {t} Uhr",
           "fc": "IPMA-Vorhersage für {next}, Stand jetzt, Regenwahrscheinlichkeit: {list}."},
    "pl": {"head": "Zachowaj ostrożność przez cały czas i sprawdzaj najnowsze komunikaty IFCN i IPMA.", "span_f": "Ostrzeżenia IPMA od {s} do {e}", "span_n": "Ostrzeżenia IPMA do {e}",
           "body": "{span}: {what_l}. Zgłaszaj powalone drzewa, kamienie i inne przeszkody na szlakach do IFCN: ifcn@madeira.gov.pt.",
           "from": " od {d}", "and": "i", "rain": "okresami silny, uporczywy deszcz", "thunder": "burze", "snow": "śnieg",
           "wind": "silny wiatr", "gust_m": "porywy do {g} km/h w górach", "gust": "porywy do {g} km/h",
           "days": ["poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"], "at": "{day} {t}",
           "fc": "Prognoza IPMA na {next} na razie, szansa opadów: {list}.",
           # "od wtorku 18:00", "do środy 12:00", "na czwartek": genitive / accusative forms
           "gen": ["poniedziałku", "wtorku", "środy", "czwartku", "piątku", "soboty", "niedzieli"],
           "acc": ["poniedziałek", "wtorek", "środę", "czwartek", "piątek", "sobotę", "niedzielę"]},
}


def ahead(ipma, now=None):
    """IPMA rain/wind/thunder/snow warnings for Madeira not yet over -> {"types", "gust_mountains", "gust", "start"
    (None when already in force), "end", "no_day", "next_day"} (ISO strings), or None."""
    if not ipma.get("ok"):
        return None
    ws = [w for w in ipma.get("all", []) if w["type"] in AHEAD_TYPES]
    if not ws:
        return None
    now = now or _now()
    starts = [datetime.datetime.fromisoformat(w["start"]).replace(tzinfo=TZ) for w in ws]
    end = max(datetime.datetime.fromisoformat(w["end"]).replace(tzinfo=TZ) for w in ws)
    start = min(starts)
    no_day = (end - datetime.timedelta(days=1)).date() if end.hour < 6 else end.date()
    gm = [w["gust"] for w in ws if w["type"] == "wind" and w["gust"] and w["area"] == "mountains"]
    gc = [w["gust"] for w in ws if w["type"] == "wind" and w["gust"] and w["area"] != "mountains"]
    return {"level": max((w["level"] for w in ws), key=lambda l: ALL_LEVELS.get(l, 0)),
            "types": [t for t in AHEAD_TYPES if any(w["type"] == t for w in ws)],
            "gust_mountains": max(gm) if gm else None, "gust": max(gc) if gc else None,
            "start": start.isoformat(timespec="minutes") if start > now else None,
            "end": end.isoformat(timespec="minutes"), "no_day": no_day.isoformat(),
            "next_day": (no_day + datetime.timedelta(days=1)).isoformat()}


# The day after the warnings, from our IPMA forecast collection (status.json "forecast", scripts/ipma_forecast.py):
# rain chance per weather-card place, mountains first (owner, 2026-11-09: "check the IPMA data we collect").
AHEAD_PLACES = (("summit", "Pico do Areeiro"), ("north", "Santana"), ("west", "Paul da Serra"),
                ("east", "Caniçal"), ("south", "Funchal"))


REOPENED_LEAD = {   # owner, 2026-11-09: after a reopening, say so first, then the warning and the caution line
    "en": "IFCN has reopened the trails, but IPMA still has {a} {lvl} warning.",
    "pt": "O IFCN reabriu os percursos, mas o IPMA mantém um aviso {lvl}.",
    "fr": "L'IFCN a rouvert les sentiers, mais l'IPMA maintient une vigilance {lvl}.",
    "de": "Das IFCN hat die Wege wieder geöffnet, aber das IPMA hat weiterhin eine Warnung der Stufe {lvl}.",
    "pl": "IFCN ponownie otworzył szlaki, ale IPMA nadal utrzymuje {lvl} ostrzeżenie.",
}
REOPENED_RE = re.compile(r"percursos\s+pedestres\s+classificados\s+da\s+RAM[^.]{0,120}?j[aá]\s+se\s+encontram\s+transit[aá]veis", re.I)


def reopened_notice(page_html=None):
    """True while IFCN's notices page carries a reopening of all classified trails ("... já se encontram transitáveis")."""
    try:
        items = notices(page_html if page_html is not None else _get(IFCN_AVISOS_CAT, "STORM_FIXTURE_IFCN"))
    except (Exception, SystemExit) as e:  # noqa: BLE001
        print("reopening notice: IFCN notices unreadable:", e, file=sys.stderr)
        return False
    return any(REOPENED_RE.search(html.unescape(re.sub(r"<[^>]+>", " ", t))) for t in items)


# Owner, 2026-11-10: IFCN closed every trail for Wed 11 Nov; the owner closed them on the site from 18:00 the day
# before (timed hold). Before the hold time the notice leads with it; during any blanket closure "Exercise caution on
# the trails" would contradict the closure, so the head says they stay closed.
CLOSING_HEAD = {
    "en": "Levadinho shows all trails as closed from {t} today. Don't start a walk this evening.",
    "pt": "O Levadinho mostra todos os percursos encerrados a partir das {t} de hoje. Não comece uma caminhada esta noite.",
    "fr": "Levadinho affiche tous les sentiers fermés à partir de {t} aujourd'hui. Ne commencez pas de randonnée ce soir.",
    "de": "Levadinho zeigt alle Wege ab heute {t} Uhr als gesperrt. Beginnen Sie heute Abend keine Wanderung.",
    "pl": "Levadinho pokazuje wszystkie szlaki jako zamknięte od dziś od {t}. Nie zaczynaj dziś wieczorem wędrówki.",
}
STORM_NOTICE = {   # owner, 2026-11-10 (Depressão Charles), shown on the hold's day; "tomorrow" = the IFCN closure day
    "en": "Storm {n} is hitting Madeira tonight. Tomorrow all trails are closed. Check the official IPMA and IFCN pages for updates.",
    "pt": "A depressão {n} atinge a Madeira esta noite. Amanhã todos os percursos estão encerrados. Consulte as páginas oficiais do IPMA e do IFCN para atualizações.",
    "fr": "La tempête {n} frappe Madère cette nuit. Demain, tous les sentiers sont fermés. Consultez les pages officielles de l'IPMA et de l'IFCN pour les mises à jour.",
    "de": "Sturm {n} trifft Madeira heute Nacht. Morgen sind alle Wege gesperrt. Aktuelle Hinweise finden Sie auf den offiziellen Seiten von IPMA und IFCN.",
    "pl": "Sztorm {n} uderza dziś w nocy w Maderę. Jutro wszystkie szlaki są zamknięte. Sprawdzaj aktualizacje na oficjalnych stronach IPMA i IFCN.",
}
CLOSED_HEAD = {
    "en": "The trails stay closed until IFCN reopens them. Check the latest announcements from IFCN and IPMA.",
    "pt": "Os percursos mantêm-se encerrados até o IFCN os reabrir. Consulte os últimos avisos do IFCN e do IPMA.",
    "fr": "Les sentiers restent fermés jusqu'à leur réouverture par l'IFCN. Consultez les derniers avis de l'IFCN et de l'IPMA.",
    "de": "Die Wege bleiben gesperrt, bis das IFCN sie wieder öffnet. Prüfen Sie die neuesten Hinweise von IFCN und IPMA.",
    "pl": "Szlaki pozostają zamknięte, dopóki IFCN ich nie otworzy. Sprawdzaj najnowsze komunikaty IFCN i IPMA.",
}


def ahead_text(ah, forecast=None, reopened=False, closing_at=None, closed=False, storm=None):
    """{lang: {"head", "body"}} for the banner, the closures page and the bot, or None. With `forecast` (status.json
    "forecast") the body ends with IPMA's rain chance per place for the day after."""
    if not ah:
        return None
    out = {}
    for lang, A in AHEAD.items():
        def at(iso, case="gen"):
            d = datetime.datetime.fromisoformat(iso)
            day = A[case][d.weekday()] if lang == "pl" else A["days"][d.weekday()]
            return A["at"].format(day=day, t=d.strftime("%H:%M"))
        what = [A[t] for t in ah["types"] if t != "wind" or not (ah["gust_mountains"] or ah["gust"])]
        if ah["gust_mountains"]:
            what.append(A["gust_m"].format(g=ah["gust_mountains"]))
        elif ah["gust"]:
            what.append(A["gust"].format(g=ah["gust"]))
        what_s = what[0] if len(what) == 1 else ", ".join(what[:-1]) + f" {A['and']} " + what[-1]
        what_s = what_s[:1].upper() + what_s[1:]
        nd = datetime.date.fromisoformat(ah["no_day"]).weekday()
        nx = datetime.date.fromisoformat(ah["next_day"]).weekday()
        noday = A["days"][nd]
        span = (A["span_f"].format(s=at(ah["start"]), e=at(ah["end"])) if ah["start"]
                else A["span_n"].format(e=at(ah["end"])))
        head = A["head"]
        if storm:
            head = STORM_NOTICE[lang].format(n=storm) + (" " + CLOSING_HEAD[lang].format(t=closing_at[11:16]) if closing_at else "")
        elif closing_at:
            head = CLOSING_HEAD[lang].format(t=closing_at[11:16])
        elif closed:
            head = CLOSED_HEAD[lang]
        elif reopened:
            lvl = LEVEL_NAME.get(ah.get("level"), {}).get(lang, ah.get("level"))
            head = REOPENED_LEAD[lang].format(lvl=lvl, a="an" if str(lvl)[:1].lower() in "aeiou" else "a") + " " + head
        out[lang] = {"head": head, "body": A["body"].format(span=span, what_l=what_s[:1].lower() + what_s[1:] if lang != "de" else what_s,
            what=what_s, start=A["from"].format(d=at(ah["start"])) if ah["start"] else "", end=at(ah["end"]),
            noday=noday[:1].upper() + noday[1:], next=A["acc"][nx] if lang == "pl" else A["days"][nx])}
        rows = [(name, next((x for x in (forecast or {}).get(key) or [] if x["date"] == ah["next_day"]), None))
                for key, name in AHEAD_PLACES]
        rows = [f"{name} {int(x['rain_prob'])}%" for name, x in rows if x and x.get("rain_prob") is not None]
        if rows:
            out[lang]["body"] += " " + A["fc"].format(next=A["acc"][nx] if lang == "pl" else A["days"][nx],
                                                      list=", ".join(rows))
    return out


# Many trails closed without an island-wide closure (owner, 2026-11-12, IFCN's partial reopening after Charles: 20 of
# 37 still closed, PR1 among them): one notice on every page (alert.js) and in the bot's first WhatsApp reply
# (brain.py storm_lead). Shown when at least PARTIAL_SHARE of the trails are CLOSED or PR1 is. No cause, no date.
PARTIAL_SHARE = 0.25
PARTIAL_HEAD = {"en": "Many trails are closed.", "pt": "Muitos percursos estão encerrados.",
                "fr": "De nombreux sentiers sont fermés.", "de": "Viele Wege sind gesperrt.",
                "pl": "Wiele szlaków jest zamkniętych."}
PARTIAL_BODY = {
    "en": "{n} of {total} classified trails are closed on IFCN's list{pr1}. Check each trail's status before you go.",
    "pt": "{n} dos {total} percursos classificados estão encerrados na lista do IFCN{pr1}. Confirme o estado de cada percurso antes de ir.",
    "fr": "{n} des {total} sentiers classés sont fermés sur la liste de l'IFCN{pr1}. Vérifiez l'état de chaque sentier avant de partir.",
    "de": "{n} von {total} klassifizierten Wegen sind laut IFCN-Liste gesperrt{pr1}. Prüfen Sie vor dem Losgehen den Status jedes Weges.",
    "pl": "{n} z {total} sklasyfikowanych szlaków jest zamkniętych według listy IFCN{pr1}. Sprawdź stan szlaku przed wyjściem.",
}
PARTIAL_PR1 = {"en": ", including PR1 Vereda do Areeiro (Pico do Areeiro)",
               "pt": ", incluindo o PR1 Vereda do Areeiro (Pico do Areeiro)",
               "fr": ", dont le PR1 Vereda do Areeiro (Pico do Areeiro)",
               "de": ", darunter PR1 Vereda do Areeiro (Pico do Areeiro)",
               "pl": ", w tym PR1 Vereda do Areeiro (Pico do Areeiro)"}
IFCN_LIST = "https://ifcn.madeira.gov.pt/pt/?view=article&id=627:percursos-pedestres-avisos&catid=146:avisos"


def partial(trails, b, counts=None):
    """The "many trails closed" notice for status.json alert.partial, or None (also during a blanket closure).
    counts = status.json counts (IFCN's list as it reads, owner 2026-12-09); without them, the board's trails."""
    if not trails or b.get("state") == "closed":
        return None
    closed = [t["code"] for t in trails if t.get("status") == "CLOSED"]
    pr1 = "PR1" in closed
    n, total = (counts.get("CLOSED", 0), sum(counts.values())) if counts else (len(closed), len(trails))
    if not (pr1 or n >= PARTIAL_SHARE * total):
        return None
    return {"closed": n, "total": total, "pr1": pr1, "source": IFCN_LIST,
            "text": {lang: {"head": PARTIAL_HEAD[lang],
                            "body": PARTIAL_BODY[lang].format(n=n, total=total,
                                                              pr1=PARTIAL_PR1[lang] if pr1 else "")}
                     for lang in PARTIAL_HEAD}}


def alert(b, ipma, forecast=None, trails=None, counts=None):
    """The status.json "alert" block that status.js / dashboard.js show as a banner (None = no banner)."""
    ah = ahead(ipma)
    a = {"blanket": b.get("state"), "blanket_from": b.get("from"), "blanket_reopen": b.get("reopen"),
         "ifcn_source": b.get("source"), "ipma_level": ipma.get("level") if ipma.get("ok") else None,
         "ipma_types": sorted({w["type"] for w in ipma.get("warnings", [])}) if ipma.get("ok") else [],
         "ipma_now": any(w["now"] for w in ipma.get("warnings", [])) if ipma.get("ok") else False,
         "ipma_source": IPMA_PAGE, "ahead": ah,
         "closing_at": b.get("closing_at"),
         "storm": b.get("storm"),
         "ahead_text": ahead_text(ah, forecast, reopened=bool(ah) and not b.get("state") and reopened_notice(),
                                  closing_at=b.get("closing_at"), closed=b.get("state") == "closed",
                                  storm=b.get("storm")),
         "partial": partial(trails, b, counts)}
    return a if (a["blanket"] or a["ipma_level"] or ah or a["partial"]) else None   # warnings ahead alone keep the notice (owner, 2026-11-09)


if __name__ == "__main__":
    b = blanket()
    i = ipma_alert()
    print(json.dumps({"blanket": b, "ipma": i, "alert": alert(b, i)}, ensure_ascii=False, indent=1, default=str))


# Crawlable wording for the updater's static lines (status.js / dashboard.js carry the same sentences live).
ANNOUNCED = {
    "pt": "O IFCN anunciou o encerramento de todos os percursos pedestres classificados{w}.",
    "en": "IFCN has announced that all classified trails will close{w}.",
    "fr": "L'IFCN a annoncé la fermeture de tous les sentiers classés{w}.",
    "de": "Das IFCN hat angekündigt, alle klassifizierten Wege{w} zu sperren.",
    "pl": "IFCN zapowiedział zamknięcie wszystkich sklasyfikowanych szlaków{w}.",
}
WHEN_TOMORROW = {"pt": " amanhã", "en": " tomorrow", "fr": " demain", "de": " morgen", "pl": " jutro"}
IPMA_LINE = {
    "pt": "Aviso {lvl} do IPMA para a Madeira{w}. Em avisos anteriores o IFCN encerrou todos os percursos classificados: confirme antes de ir.",
    "en": "IPMA {lvl} warning for Madeira{w}. During past warnings IFCN closed all classified trails: check before you go.",
    "fr": "Avis {lvl} de l'IPMA pour Madère{w}. Lors d'avis précédents, l'IFCN a fermé tous les sentiers classés : vérifiez avant de partir.",
    "de": "IPMA-Warnstufe {lvl} für Madeira{w}. Bei früheren Warnungen hat das IFCN alle klassifizierten Wege gesperrt: Prüfen Sie vor dem Losgehen.",
    "pl": "Ostrzeżenie IPMA ({lvl}) dla Madery{w}. Podczas wcześniejszych ostrzeżeń IFCN zamykał wszystkie sklasyfikowane szlaki: sprawdź przed wyjściem.",
}
LEVEL_NAME = {"yellow": {"pt": "amarelo", "en": "yellow", "fr": "jaune", "de": "Gelb", "pl": "żółte"},
              "orange": {"pt": "laranja", "en": "orange", "fr": "orange", "de": "Orange", "pl": "pomarańczowe"},
              "red": {"pt": "vermelho", "en": "red", "fr": "rouge", "de": "Rot", "pl": "czerwone"}}
IPMA_WHEN = {True: {"pt": " em vigor", "en": " in force", "fr": " en vigueur", "de": " in Kraft", "pl": " obowiązuje"},
             False: {"pt": " nas próximas 24 horas", "en": " in the next 24 hours", "fr": " dans les prochaines 24 heures",
                     "de": " in den nächsten 24 Stunden", "pl": " w ciągu najbliższych 24 godzin"}}


def static_alert(a, lang):
    """One sentence for the crawlable board line, or "" (the blanket-closed case replaces the board line instead)."""
    if not a:
        return ""
    lang = lang if lang in BLANKET_NOTE else "en"
    if a.get("blanket") == "announced":
        tomorrow = (_today() + datetime.timedelta(days=1)).isoformat()
        line = ANNOUNCED[lang].format(w=WHEN_TOMORROW[lang] if a.get("blanket_from") == tomorrow else "")
        ah = (a.get("ahead_text") or {}).get(lang)
        return line + " " + ah["head"] if a.get("closing_at") and ah else line
    if a.get("blanket") == "closed":
        return ""
    ah = (a.get("ahead_text") or {}).get(lang)
    if ah:   # IPMA's warnings ahead as advice + the day after's forecast (owner, 2026-11-09: keep it after the reopening)
        return ah["head"] + " " + ah["body"]
    if a.get("ipma_level"):
        w = IPMA_WHEN[bool(a.get("ipma_now"))][lang]
        return IPMA_LINE[lang].format(lvl=LEVEL_NAME[a["ipma_level"]][lang], w=w)
    return ""


# The forest road Eira do Serrado - Pico do Areeiro (owner, 2026-11-09): IFCN closes it with the trails in storms and
# may keep it closed after the trails reopen ("... mantém-se encerrada", 9 Nov 2026). Not a trail. "closed" while any
# IFCN notice says it stays closed, else None (also when the page can't be read: the line just disappears).
ROAD_CLOSED_RE = re.compile(r"Estrada\s+Florestal\s+que\s+liga\s+a\s+Eira\s+do\s+Serrado\s+ao\s+Pico\s+do\s+Areeiro\s+"
                            r"mant[ée]m-se\s+encerrada", re.I)


def forest_road(page_html=None):
    try:
        items = notices(page_html if page_html is not None else _get(IFCN_AVISOS_CAT, "STORM_FIXTURE_IFCN"))
    except (Exception, SystemExit) as e:  # noqa: BLE001
        print("forest road: IFCN notices unreadable:", e, file=sys.stderr)
        return None
    return "closed" if any(ROAD_CLOSED_RE.search(html.unescape(re.sub(r"<[^>]+>", " ", t))) for t in items) else None

