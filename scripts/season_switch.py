#!/usr/bin/env python3
"""Seasonal timetable switch (owner, 2026-10-24: "make sure there are no old timetables as soon as we change time").

Horários do Funchal's "Pico do Areeiro" bus and its summit shuttle run a summer timetable (last trip 19:00) and a
winter one (last trip 18:00, 25 Oct 2026 - 27 Mar 2027; seo_research/facts/pr1_transport.md, operator page). The
other 60 Horários do Funchal lines don't change on that date (their GTFS feed, checked 2026-10-24), and the
Rodoeste / SAM / CAM sheets we transcribed have school-term variants only.

The bot's bus data switches by itself (kb.bus_trip valid_from / valid_to, seed.AREEIRO_BUS). The website is static,
so on the switch date this script replaces the "19:00 (18:00 from 25 Oct)" wording with the winter wording, in the
four pages that carry it (getting-back, pr1-sunrise-transport, areeiro-pedra-rija, pico-do-areeiro-parking; 5
languages, visible text and FAQ schema alike), in the two generators behind the last two, in the bot's
pr1_facts.md and the local facts file. Then it re-runs the generators, bumps dateModified / lastmod, rebuilds
bot/kb.json, reloads the knowledge store's page docs, commits and pushes.

    python3 scripts/season_switch.py            # apply every switch whose date has come (idempotent)
    python3 scripts/season_switch.py --check    # list what would change, change nothing
    --date YYYY-MM-DD (pretend it is that day) and --no-commit (apply and rebuild, no commit/push) are for rehearsals.

Cron runs it at 00:01 on the switch dates. Add the next season (summer from 28 Mar 2027) to SWITCHES before then.
"""
import datetime
import os
import subprocess
import sys
import zoneinfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TZ = zoneinfo.ZoneInfo("Atlantic/Madeira")
PY = sys.executable

P = {  # page families: path for each language
    "back": {"en": "getting-back.html", **{l: f"{l}/getting-back.html" for l in ("pt", "fr", "de", "pl")}},
    "sunrise": {"en": "pr1-sunrise-transport/index.html",
                **{l: f"{l}/pr1-sunrise-transport/index.html" for l in ("pt", "fr", "de", "pl")}},
}
GEN_PEDRA, GEN_PARK = "scripts/gen_pedrarija_page.py", "scripts/gen_parking_page.py"
FACTS_BOT, FACTS_LOCAL = "bot/pr1_facts.md", "seo_research/facts/pr1_transport.md"

# date -> [(file, old, new)]; every old string must be found (else the run fails loud, nothing is committed)
# The 25 Oct 2026 winter entries were retired on 30 Nov 2026: Horários do Funchal replaced the service from 1 Dec 2026
# (three runs, last down 14:15, €12 / €20; price_watch caught it). The operator says summer and winter differ but has
# published only the current timetable: add the summer entries here once it does (price_watch alarms on any change).
SWITCHES = {}


def sh(*cmd, check=True):
    print("$", " ".join(cmd), flush=True)
    return subprocess.run(cmd, cwd=ROOT, check=check, capture_output=True, text=True)


def main():
    check_only, no_commit = "--check" in sys.argv, "--no-commit" in sys.argv
    today = (sys.argv[sys.argv.index("--date") + 1] if "--date" in sys.argv
             else datetime.datetime.now(TZ).date().isoformat())
    due = [(d, r) for d, rs in sorted(SWITCHES.items()) if d <= today for r in rs]
    todo, missing = [], []
    for d, (path, old, new) in due:
        text = open(os.path.join(ROOT, path), encoding="utf-8").read()
        if old in text:
            todo.append((d, path, old, new, text.count(old)))
        elif new not in text:
            missing.append((d, path, old))
    print(f"{today}: {len(due)} replacements due, {len(todo)} to apply, {len(due) - len(todo) - len(missing)} already done")
    for d, path, old, _new, n in todo:
        print(f"  {d} {path} ×{n}: {old[:70]!r}")
    if missing:
        for d, path, old in missing:
            print(f"  MISSING {d} {path}: {old[:90]!r}")
        sys.exit("season switch: some texts were not found (pages changed?); nothing applied")
    if check_only or not todo:
        return
    dirty = [l for l in sh("git", "status", "--porcelain", "--untracked-files=no").stdout.splitlines() if l.strip()]
    if dirty:
        sys.exit(f"season switch: the working tree has uncommitted changes, not touching it: {dirty[:5]}")
    if not no_commit:
        sh("git", "pull", "-q", "--rebase", "origin", "main")
    for _d, path, old, new, _n in todo:
        p = os.path.join(ROOT, path)
        text = open(p, encoding="utf-8").read()
        open(p, "w", encoding="utf-8").write(text.replace(old, new))
    gens = {path for _d, path, *_ in todo if path in (GEN_PEDRA, GEN_PARK)}
    for g in sorted(gens):
        sh(PY, g)
    sh(PY, "scripts/bump_dates.py")
    sh(PY, "scripts/check_site.py")
    sh(PY, "bot/build_kb.py")
    if no_commit:
        print(sh("git", "status", "--short").stdout)
        return
    sh(PY, "backend/load.py", "docs", check=False)
    sh("git", "add", "-u")
    msg = ("Season switch " + today + " (scripts/season_switch.py): Pico do Areeiro bus and summit shuttle on the winter "
           "timetable, last trip 18:00 (getting back, sunrise transport, Pedra Rija, parking; 5 languages; bot PR1 facts).")
    sh("git", "commit", "-q", "-m", msg)
    sh("git", "push", "-q", "origin", "main")
    print("pushed:", sh("git", "log", "--oneline", "-1").stdout.strip())


if __name__ == "__main__":
    main()
