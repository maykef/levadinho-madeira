#!/usr/bin/env bash
# Levadinho: install on a fresh machine (or re-run safely on an existing one).
#   git clone https://github.com/maykef/levadinho-madeira.git && cd levadinho-madeira && ./install.sh
#
# What it does, in order (each step says what it found; nothing is deleted):
#   0. host tools (ops/host_setup.sh): installs or upgrades Docker + compose, the NVIDIA Container Toolkit, gh,
#      Tailscale (login as microscopy-rig-system) and the ZFS tools, and imports tank. Needs sudo. The NVIDIA
#      driver comes with Ubuntu and is only checked. Skip with LV_SKIP_HOST_SETUP=1.
#   1. checks the host: Docker usable, GPU, nvidia runtime
#   2. restores the backup bundle from /mnt/tank/levadinho_restore/latest (tank survives an OS reinstall):
#      bot/.env, bot/.visitor_key, bot/levadinho.db, secrets → ~/.config/levadinho, notices/storm/stats data, the database dump
#   3. makes sure the model is in the Hugging Face cache: copied from tank's nightly disk mirror, downloaded only
#      if tank doesn't have it either
#   4. writes ./.env (compose settings) if missing, builds and starts the one container
#   5. publishes the webhook with Tailscale Funnel (/levadinho → 127.0.0.1:5020) and runs the smoke tests
# The model stays OFF (GPU rule): start it with  docker exec levadinho levadinho bot up
set -euo pipefail
cd "$(dirname "$0")"
REPO=$(pwd)
[ -f .env ] && { set -a; . ./.env; set +a; }     # an existing .env's settings win (ports, paths, container name)
CT=${LV_CONTAINER:-levadinho}; PORT=${LV_WEBHOOK_PORT:-5020}
RESTORE=${LV_RESTORE:-/mnt/tank/levadinho_restore/latest}
MIRROR_HF=${LV_HF_MIRROR:-/mnt/tank/nvme8tb-backup/huggingface_cache}
HF_CACHE=${LV_HF_CACHE:-/mnt/nvme8tb/huggingface_cache}
MODEL_DIR=models--Qwen--Qwen3.6-35B-A3B-FP8
SECRETS=${LV_SECRETS:-$HOME/.config/levadinho}
ok() { echo "  ok    $*"; }; warn() { echo "  WARN  $*"; }; die() { echo "  STOP  $*"; exit 1; }

if [ -z "${LV_SKIP_HOST_SETUP:-}" ] && [ -z "${LV_HOST_SETUP_DONE:-}" ]; then
  ops/host_setup.sh
  export LV_HOST_SETUP_DONE=1
  # just added to the docker group: this login doesn't have it yet, so carry on inside a shell that does
  if ! docker info >/dev/null 2>&1 && getent group docker | grep -qw "$(id -un)"; then
    exec sg docker -c "LV_HOST_SETUP_DONE=1 $(printf '%q' "$REPO/install.sh")"
  fi
fi

echo "1. Host"
docker info >/dev/null 2>&1 || die "Docker not usable by $USER (run ops/host_setup.sh, then log out and in again)"
ok "docker $(docker version -f '{{.Server.Version}}'), compose $(docker compose version --short)"
command -v nvidia-smi >/dev/null && nvidia-smi >/dev/null || die "NVIDIA driver not working (Ubuntu installs it: sudo ubuntu-drivers install, reboot)"
ok "GPU $(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader | head -1)"
docker info 2>/dev/null | grep -qi nvidia || die "docker's nvidia runtime missing (run ops/host_setup.sh)"
ok "nvidia container runtime"

echo "2. Restore bundle ($RESTORE)"
mkdir -p data/restore "$SECRETS"
if [ -f "$RESTORE/MANIFEST" ]; then
  sed 's/^/        /' "$RESTORE/MANIFEST"
  (cd "$RESTORE" && sha256sum -c --quiet SHA256SUMS) || die "bundle checksums don't match"
  ok "checksums"
  for f in .env .visitor_key levadinho.db; do
    if [ -f "bot/$f" ]; then ok "bot/$f already here (kept)"
    elif [ -f "$RESTORE/bot/$f" ]; then install -m 600 "$RESTORE/bot/$f" "bot/$f"; ok "bot/$f restored"
    else warn "bot/$f not in the bundle"; fi
  done
  for d in routes_private tracklog geoip; do [ -d "$RESTORE/bot/$d" ] && [ ! -e "bot/$d" ] && cp -a "$RESTORE/bot/$d" bot/ && ok "bot/$d restored"; done
  for f in "$RESTORE"/secrets/*; do
    [ -e "$f" ] || continue; b=$(basename "$f")
    [ -e "$SECRETS/$b" ] || { install -m 600 "$f" "$SECRETS/$b"; ok "secret $b restored"; }
  done
  chmod 700 "$SECRETS"
  for d in notices storm reports stats; do [ -d "$RESTORE/$d" ] && [ ! -e "data/$d" ] && cp -a "$RESTORE/$d" data/ && ok "data/$d restored"; done
  cp "$RESTORE/levadinho.dump" data/restore/levadinho.dump
  ok "database dump ready (used only if the container has no database yet)"
else
  [ -f bot/.env ] || die "no bundle at $RESTORE and no bot/.env: restore the bundle or write bot/.env (bot/README.md)"
  warn "no bundle at $RESTORE: starting with what is here (a fresh database if none exists)"
fi
[ -s bot/.visitor_key ] || die "bot/.visitor_key missing: without it every visitor gets a new pseudonym (restore it from the bundle)"
if [ ! -s "$SECRETS/gh-token" ] && command -v gh >/dev/null && gh auth token >/dev/null 2>&1; then
  (umask 077; gh auth token > "$SECRETS/gh-token"); ok "secrets/gh-token from gh"
fi

echo "3. Model ($HF_CACHE)"
if [ -d "$HF_CACHE/hub/$MODEL_DIR/snapshots" ]; then ok "already in the cache"
elif [ -d "$MIRROR_HF/hub/$MODEL_DIR/snapshots" ]; then
  echo "        copying from tank's mirror ($MIRROR_HF), ~35 GB"
  mkdir -p "$HF_CACHE/hub"; rsync -a --info=progress2 "$MIRROR_HF/hub/$MODEL_DIR" "$HF_CACHE/hub/"; ok "copied"
else
  warn "not on tank either: downloading from Hugging Face (~35 GB)"
  mkdir -p "$HF_CACHE"
  docker run --rm -v "$HF_CACHE:/root/.cache/huggingface" --entrypoint hf \
    vllm/vllm-openai@sha256:c718e2d7402c7e0c3449e76b6c43a3c595406fbcba8da87de0fa17742b00aad5 download Qwen/Qwen3.6-35B-A3B-FP8
fi

echo "4. Container"
if [ ! -f .env ]; then
  sed -e "s|^LV_UID=.*|LV_UID=$(id -u)|" -e "s|^LV_GID=.*|LV_GID=$(id -g)|" \
      -e "s|^LV_GIT_NAME=.*|LV_GIT_NAME=$(git config user.name || true)|" -e "s|^LV_GIT_EMAIL=.*|LV_GIT_EMAIL=$(git config user.email || true)|" \
      -e "s|^LV_HF_CACHE=.*|LV_HF_CACHE=$HF_CACHE|" -e "s|^LV_SECRETS=.*|LV_SECRETS=$SECRETS|" .env.example | sed 's/ *#.*$//' > .env
  ok ".env written"
fi
mkdir -p "${LV_BACKUP_DIR:-/mnt/tank/levadinho_restore}" 2>/dev/null || warn "can't create the backup folder on tank"
docker compose up -d --build
for _ in $(seq 1 60); do curl -sf "localhost:$PORT/health" >/dev/null && break; sleep 2; done
curl -sf "localhost:$PORT/health" >/dev/null && ok "webhook $(curl -s "localhost:$PORT/health")" || die "webhook not answering: docker logs $CT"

echo "5. Public URL + checks"
if [ -z "${LV_SKIP_FUNNEL:-}" ] && command -v tailscale >/dev/null; then
  tailscale funnel status 2>/dev/null | grep -q '/levadinho proxy http://127.0.0.1:5020' \
    || tailscale funnel --bg --yes --set-path /levadinho http://127.0.0.1:5020 >/dev/null || warn "Funnel not set (sudo tailscale set --operator=$USER, then re-run)"
  url=$(grep '^PUBLIC_URL=' .env | cut -d= -f2-)
  curl -sf "$url/health" >/dev/null && ok "public $url" || warn "public URL not answering yet: $url (Twilio's webhook points at $url/twilio)"
fi
docker exec "$CT" bash -c 'cd /app && setpriv --reuid=app --regid=app --init-groups env HOME=/home/app python scripts/storm_watch.py --dry-run' >/dev/null \
  && ok "storm watch (dry run)" || warn "storm watch dry run failed"
docker exec "$CT" levadinho status | head -30
echo
echo "Done. The model is off: check the GPU, then  ./lv bot up"
