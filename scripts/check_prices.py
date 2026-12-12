#!/usr/bin/env python3
"""Daily price watch (owner, 2026-10-21): every tariff, ticket and official transport price the site states is
checked once a day against the operator's own page. Taxis are excluded by the owner's rule (visitors confirm the
fare with the driver; our taxi figures are marked indicative on the pages).

What it does:
  - fetches each registered source and extracts the prices/times with a strict pattern;
  - compares them with the canonical snapshot (data/reports/prices.json, git-ignored; --init writes it);
  - all good -> one OK line in data/reports/price_watch.log;
  - a value CHANGED -> writes data/reports/price_alert.md naming the source, the old and the new value and the
    pages that state it, logs PRICE CHANGE, and exits 2. The alert file is read at the start of the next Claude
    session and the pages are corrected immediately (the generators' literals, then re-run; owner's rule).
  - a pattern STOPPED MATCHING (site redesign, fetch error) -> alert too (exit 2): a price we can't verify is as
    bad as a wrong one. The snapshot is never updated automatically (except a newly registered source's first reading);
    it is updated when the pages are fixed (run with --init again).

IFCN trail fees (owner, 2026-12-12; an increase is announced for 1 Apr 2027): IFCN's fees FAQ (section 2.1, every
amount + year + cited Portarias) and IFCN's list of fee Portarias (a new number = new fees published).

Other legal rates (Portaria 48/2026 parking/Botanical entry, Portaria 591/2025 Cabo
Girão) are not scraped: they change by new Portaria, and the 2027-2029 steps are already printed in the law.
The year rollover is caught by the 'year' check below.

    python3 scripts/check_prices.py          # daily run (job price_watch; by hand: ./lv run price_watch)
    python3 scripts/check_prices.py --init   # (re)write the snapshot from what the sites say now
"""
import html
import json
import os
import re
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = (os.environ.get("LEVADINHO_DATA") or os.path.join(ROOT, "data"))
STATE = os.path.join(DATA, "reports", "prices.json")
LOG = os.path.join(DATA, "reports", "price_watch.log")
ALERT = os.path.join(DATA, "reports", "price_alert.md")
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) levadinho-price-watch (hello@levadinho-madeira.com)"}


def text(url):
    h = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=45).read().decode("utf-8", "replace")
    h = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", h, flags=re.S | re.I)
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h)))


def carreiros(t):
    m = re.search(r"1 Person\D{0,40}?([\d]+),\d\d\s*EUR.*?2 Persons\D{0,40}?([\d]+),\d\d\s*EUR.*?3 Persons\D{0,40}?([\d]+),\d\d\s*EUR", t)
    d = re.search(r"Monday to Saturday\s*From\s*(\d\d:\d\d)\s*to\s*(\d\d:\d\d)", t, re.I)
    if not (m and d):
        return None
    return {"sled_1": m.group(1), "sled_2": m.group(2), "sled_3": m.group(3), "days_hours": f"Mon-Sat {d.group(1)}-{d.group(2)}"}


def cablecar(t):
    m = re.search(r"Round trip\s*(\d+)\s*€\s*One way\s*(\d+)\s*€", t, re.I)
    if not m:
        return None
    return {"return": m.group(1), "one_way": m.group(2)}


def montepalace(t):
    m = re.findall(r"(\d+)\s*€", t)
    return {"adult": m[0]} if m else None


def gardencable(t):
    m = re.search(r"Adult\s*([\d.]+)\s*€\s*([\d.]+)\s*€.*?Child[^€]*?([\d.]+)\s*€\s*([\d.]+)\s*€", t)
    c = re.search(r"CABLE CAR & BOTANICAL GARDEN.*?Adult\s*([\d.]+)\s*€\s*([\d.]+)\s*€", t, re.I | re.S)
    if not (m and c):
        return None
    return {"one_way": m.group(1).rstrip("0").rstrip("."), "round": m.group(2).rstrip("0").rstrip("."),
            "combo_one_way": c.group(1).rstrip("0").rstrip("."), "combo_round": c.group(2).rstrip("0").rstrip(".")}


def hfbus(t):
    # New service from 1 Dec 2026: three runs up and down, fares one way / return per ticket type, shuttle €2.
    # Returns None (alarm) unless every figure the pages state is found on the operator's page.
    t = re.sub(r"[\xa0\s]+", " ", t)
    def two(label):
        m = re.search(label + r"[^€]{0,40}?(\d+,\d\d)\s*€\s*(\d+,\d\d)\s*€", t)
        return m and f"{m.group(1)}/{m.group(2)}"
    adult, child, double, family = two(r"Adulto"), two(r"Criança"), two(r"Duplo"), two(r"Familiar")
    shuttle = re.search(r"Preço do bilhete[^€]{0,40}?(\d+,\d\d)\s*€", t)
    up = re.search(r"(\d\dh\d\d) \| (\d\dh\d\d) \| (\d\dh\d\d) - Pico do Areeiro - rotunda junto ao Radar Descidas:", t)
    down = re.search(r"Descidas: (\d\dh\d\d) \| (\d\dh\d\d) \| (\d\dh\d\d) - Pico do Areeiro", t)
    tel = re.search(r"(\d\dh\d\d) \| (\d\dh\d\d) \| (\d\dh\d\d) - Tel.f.rico-T.rmino", t)
    sh = re.search(r"entre as (\d\dh\d\d) e as (\d\dh\d\d) e entre as (\d\dh\d\d) e as (\d\dh\d\d)", t)
    if not all((adult, child, double, family, shuttle, up, down, tel, sh)):
        return None
    return {"adult": adult, "child": child, "double": double, "family5": family, "shuttle": shuttle.group(1),
            "teleferico_up": ",".join(tel.groups()), "summit_arr": ",".join(up.groups()),
            "summit_dep": ",".join(down.groups()), "shuttle_hours": "-".join(sh.groups())}


def ifcn_fees(t):
    # IFCN's own fees FAQ, section 2.1 "What fees apply in <year>?" (owner, 12 Dec 2026: new trail fees expected
    # from 1 Apr 2027). Every figure the pages state, plus the year and the Portarias it cites; any change -> alert.
    i = t.find("2.1. What fees apply in")
    if i < 0:
        return None
    s = t[i:i + 1600]
    def eur(label):
        m = re.search(label + r"[^€]{0,260}?€\s*(\d+[.,]\d\d)", s)
        return m and m.group(1)
    year = re.search(r"What fees apply in (\d{4})", s)
    out = {"year": year and year.group(1),
           "single": eur(r"Individual trail \(except PR1\)"),
           "pr1_pedra_rija": eur(r"Pedra Rija Viewpoint:?"),
           "pr1_full": eur(r"full trail after reopening"),
           "day_1": eur(r"1-Day fee"), "day_3": eur(r"3-day fee"), "day_7": eur(r"7-day fee")}
    law = re.search(r"set out in (Portaria.{0,160}?)\.\s", s)
    out["portarias"] = law and re.sub(r"\s+", " ", law.group(1))
    return out if all(out.values()) else None


def ifcn_portarias(t):
    # IFCN's "Taxas e Preços" list of fee Portarias: a new number here = new fees published (the April 2027 one).
    i = t.find("Detalhes Categoria: Portarias")
    if i < 0:
        return None
    nums = sorted(set(re.findall(r"Portaria (?:n\.?\s*º\s*)?(\d+/\d{4})", t[i:i + 6000])))
    return {"numbers": ",".join(nums)} if "801/2025" in nums else None


CHECKS = [
    # key, url, parser, pages that state these values
    ("carreiros_toboggan", "https://www.carreirosdomonte.com/v3/en/prices.php", carreiros,
     ["/monte/", "/two-days-in-madeira/"]),
    ("monte_cable_car", "https://madeiracablecar.com/en/", cablecar,
     ["/monte/", "/one-day-in-madeira/", "/two-days-in-madeira/", "/madeira-cruise-port/", "/funchal/"]),
    ("monte_palace", "https://montepalacemadeira.com/visita/", montepalace,
     ["/monte/", "/one-day-in-madeira/", "/two-days-in-madeira/"]),
    ("garden_cable_car", "https://telefericojardimbotanico.com/en/prices.html", gardencable,
     ["/monte/", "/two-days-in-madeira/"]),
    ("hf_areeiro_bus", "https://www.horariosdofunchal.pt/index.php/viajar/pico-do-areeiro", hfbus,
     ["/areeiro-pedra-rija/", "/pr1-sunrise-transport/", "/pico-do-areeiro-parking/"]),
    ("ifcn_trail_fees", "https://ifcn.madeira.gov.pt/en/atividades-de-natureza/percursos-pedestres-recomendados/"
     "faq-s-taxas-percursos-pedestres-classificados/frequently-asked-questions-fees-classified-walking-routes.html",
     ifcn_fees, ["/hiking-fees.html", "/pr1/", "/simplifica-booking/", "/do-i-need-a-permit/", "/areeiro-pedra-rija/", "/free-walks/", "/", "bot: kb fees"]),
    ("ifcn_fee_portarias", "https://ifcn.madeira.gov.pt/pt/ifcn/legislacao/portarias/taxas-e-precos.html",
     ifcn_portarias, ["/hiking-fees.html", "/pr1/", "/simplifica-booking/", "/do-i-need-a-permit/", "/areeiro-pedra-rija/", "/free-walks/", "/", "bot: kb fees"]),
]


def year_check():
    """Portaria 48/2026 and 801/2025 rates are printed per year; on 1 Jan the pages must move to the next step."""
    y = time.gmtime().tm_year
    return {"site_prices_year": "2026"} if y == 2026 else None


def run(init):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    old = json.load(open(STATE)) if os.path.exists(STATE) else {}
    now, problems = {}, []
    for key, url, parse, pages in CHECKS:
        try:
            got = parse(text(url))
        except Exception as e:  # noqa: BLE001  fetch errors are a verification failure, reported not raised
            got = None
            problems.append((key, url, pages, f"fetch failed: {e}", old.get(key)))
        if got is None:
            if not any(p[0] == key for p in problems):
                problems.append((key, url, pages, "pattern stopped matching (page changed?)", old.get(key)))
            continue
        now[key] = got
        if not init and key not in old:  # a newly registered source: its first reading becomes its snapshot
            old[key] = got
            json.dump(old, open(STATE, "w"), indent=1, ensure_ascii=False)
        if not init and key in old and old[key] != got:
            problems.append((key, url, pages, f"PRICE CHANGE: {old[key]} -> {got}", old[key]))
    yc = year_check()
    if yc is None:
        problems.append(("year_rollover", "-", ["hiking-fees", "parking", "botanical entry", "Cabo Girão"],
                         "new year: apply the Portarias' next-year rates (48/2026 annex II; 801/2025)", None))
    else:
        now.update(yc)

    stamp = time.strftime("%F %T")
    if init:
        json.dump(now, open(STATE, "w"), indent=1, ensure_ascii=False)
        line = f"{stamp} snapshot written: {len(now)} sources"
    elif problems:
        with open(ALERT, "w") as f:
            f.write(f"# PRICE ALERT {stamp}\n\nFix the pages NOW (owner's rule, 2026-10-21), then re-run "
                    f"`python3 scripts/check_prices.py --init`.\n\n")
            for key, url, pages, msg, _was in problems:
                f.write(f"- **{key}** ({url}): {msg}\n  pages: {', '.join(pages)}\n")
        line = f"{stamp} PRICE CHANGE / verify failure: {[p[0] for p in problems]} -> {ALERT}"
    else:
        if os.path.exists(ALERT):
            os.remove(ALERT)
        line = f"{stamp} OK: {len(now)} sources match the site"
    print(line)
    with open(LOG, "a") as f:
        f.write(line + "\n")
    return 2 if (problems and not init) else 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if any(a != "--init" for a in args):
        sys.exit(__doc__)
    sys.exit(run("--init" in args))
