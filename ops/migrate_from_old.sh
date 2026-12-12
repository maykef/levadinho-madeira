#!/usr/bin/env bash
# One-off (switchover, Dec 2026): copy the live state from the old layout into data/ of this checkout.
# Nothing in the old places is changed or deleted. Run from the repo root:  bash ops/migrate_from_old.sh [OLD_REPO]
set -euo pipefail
OLD=${1:-/mnt/nvme8tb/levadinho_madeira/Levadinho}
TANK=/mnt/tank/levadinho
cd "$(dirname "$0")/.."
mkdir -p data/{reports,stats,cruise,forecasts,webcams,notices,storm}
c() { [ -e "$1" ] && { cp -a "$1" "$2"; echo "  $1 -> $2"; } || echo "  (none) $1"; }
echo "bot state"
for f in .env .visitor_key levadinho.db; do [ -e "bot/$f" ] || c "$OLD/bot/$f" "bot/$f"; done
for d in routes_private tracklog geoip; do [ -e "bot/$d" ] || c "$OLD/bot/$d" "bot/"; done
echo "storm watch + notices"
c "$TANK/notices/." data/notices/
c "$TANK/storm/." data/storm/
echo "alerts, price snapshot, bot tests"
for f in prices.json price_watch.log official_alert.md price_alert.md; do c "$OLD/reports/data/$f" data/reports/; done
c "$OLD/reports/data/bot_tests" data/reports/
echo "stats"
c "$OLD/reports/data/goatcounter" data/stats/
c "$OLD/reports/data/twilio" data/stats/
echo "cruise, forecasts, PR1 cam (last 2 days)"
for f in cruise_calls.json; do c "$OLD/seo_research/funchal/mobility/data/$f" data/cruise/; done
for f in "$OLD"/seo_research/funchal/mobility/data/cruise_day*.json; do c "$f" data/cruise/; done
c "$OLD/reports/camtest/forecasts/." data/forecasts/
mkdir -p data/webcams/nm_pico-do-arieiro
for d in $(ls -1 /mnt/tank/levadinho_webcams/nm_pico-do-arieiro 2>/dev/null | tail -2); do
  c "/mnt/tank/levadinho_webcams/nm_pico-do-arieiro/$d" data/webcams/nm_pico-do-arieiro/; done
echo "done; database: dump the old levadinho-db into data/restore/levadinho.dump before the first start"
