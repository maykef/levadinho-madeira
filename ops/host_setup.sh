#!/usr/bin/env bash
# Levadinho host setup (owner, 2026-12-12: "the repo must be self-contained"). Run by install.sh as its first step,
# or alone:
#   ops/host_setup.sh           install what is missing, upgrade what is older than the vendor's current release
#   ops/host_setup.sh --check   only report: installed version, available version, what would change (no changes)
#
# What the host needs (everything else is inside the container):
#   Docker Engine + compose plugin   (Docker's apt repo)
#   NVIDIA Container Toolkit         (NVIDIA's apt repo) + Docker's nvidia runtime
#   GitHub CLI gh                    (GitHub's apt repo)
#   Tailscale                        (Tailscale's apt repo), logged in as microscopy-rig-system, operator = you
#   ZFS tools                        (Ubuntu) + the tank pool imported at /mnt/tank (the backup and the model mirror)
# The NVIDIA driver comes with Ubuntu: it is only checked here, never installed.
set -euo pipefail
CHECK=0; [ "${1:-}" = "--check" ] && CHECK=1
TS_HOST=${LV_TS_HOSTNAME:-microscopy-rig-system}
POOL=${LV_POOL:-tank}; POOL_MNT=${LV_POOL_MNT:-/mnt/tank}
ME=${SUDO_USER:-$(id -un)}
ok() { echo "  ok    $*"; }; warn() { echo "  WARN  $*"; }; die() { echo "  STOP  $*"; exit 1; }
SUDO=""; [ "$(id -u)" -eq 0 ] || SUDO="sudo"
HAVE_SYSTEMD=0; [ -d /run/systemd/system ] && HAVE_SYSTEMD=1

. /etc/os-release
[ "${ID:-}" = ubuntu ] || die "this installer is written for Ubuntu (found ${PRETTY_NAME:-unknown})"
ARCH=$(dpkg --print-architecture)
KEYS=/etc/apt/keyrings

# A vendor repo for this Ubuntu release, or for 24.04 (noble) when the vendor doesn't publish this release yet.
codename_for() {  # $1 = URL prefix; prints the codename that has a Release file
  local c
  for c in "$VERSION_CODENAME" noble; do
    curl -fsI "$1/dists/$c/Release" >/dev/null 2>&1 && { echo "$c"; return; }
  done
  die "no package repo found at $1 for $VERSION_CODENAME or noble"
}

add_repo() {  # $1 name, $2 key URL, $3 "deb ..." line (keyring path is $KEYS/$1.gpg)
  local list=/etc/apt/sources.list.d/$1.list key=$KEYS/$1.gpg host f
  host=$(echo "$3" | grep -o 'https://[^/ ]*' | head -1)
  for f in /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources; do  # set up before (by hand or by us): keep it
    [ -f "$f" ] && grep -v '^ *#' "$f" | grep -qF "$host" && { ok "$1 package repo ($(basename "$f"))"; return; }
  done
  [ $CHECK = 1 ] && { echo "        would add the $1 package repo"; return; }
  $SUDO install -d -m 0755 "$KEYS"
  curl -fsSL "$2" | $SUDO gpg --dearmor --yes -o "$key"
  $SUDO chmod a+r "$key"
  echo "$3" | $SUDO tee "$list" >/dev/null
  ok "$1 package repo added"
}

echo "0. Host tools ($PRETTY_NAME, $ARCH)"
if [ $CHECK = 0 ]; then
  $SUDO apt-get update -qq
  $SUDO apt-get install -y -qq ca-certificates curl gnupg >/dev/null
fi

# Docker's repo (and the Ubuntu-packaged docker that conflicts with it)
DC=$(codename_for https://download.docker.com/linux/ubuntu)
add_repo docker https://download.docker.com/linux/ubuntu/gpg \
  "deb [arch=$ARCH signed-by=$KEYS/docker.gpg] https://download.docker.com/linux/ubuntu $DC stable"
# NVIDIA Container Toolkit (one repo for every distro)
add_repo nvidia-container-toolkit https://nvidia.github.io/libnvidia-container/gpgkey \
  "deb [signed-by=$KEYS/nvidia-container-toolkit.gpg] https://nvidia.github.io/libnvidia-container/stable/deb/\$(ARCH) /"
# GitHub CLI
add_repo github-cli https://cli.github.com/packages/githubcli-archive-keyring.gpg \
  "deb [arch=$ARCH signed-by=$KEYS/github-cli.gpg] https://cli.github.com/packages stable main"
# Tailscale
TC=$(codename_for https://pkgs.tailscale.com/stable/ubuntu)
add_repo tailscale "https://pkgs.tailscale.com/stable/ubuntu/$TC.noarmor.gpg" \
  "deb [signed-by=$KEYS/tailscale.gpg] https://pkgs.tailscale.com/stable/ubuntu $TC main"

[ $CHECK = 1 ] || $SUDO apt-get update -qq || die "apt-get update failed (a broken package repo? see above)"

PKGS="docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin nvidia-container-toolkit gh tailscale zfsutils-linux rsync git"
printf '        %-26s %-24s %s\n' package installed available
todo=""
for p in $PKGS; do
  inst=$(dpkg-query -W -f='${Status} ${Version}' "$p" 2>/dev/null | awk '/install ok installed/{print $4}' || true)
  cand=$(apt-cache policy "$p" 2>/dev/null | awk '/Candidate:/{print $2}' || true)
  printf '        %-26s %-24s %s\n' "$p" "${inst:--}" "${cand:-?}"
  if [ -z "$inst" ] || { [ -n "$cand" ] && [ "$cand" != "(none)" ] && dpkg --compare-versions "$inst" lt "$cand"; }; then
    todo="$todo $p"
  fi
done
if [ -z "$todo" ]; then ok "all host tools installed and current"
elif [ $CHECK = 1 ]; then echo "        would install/upgrade:$todo"
else
  # Ubuntu's own docker packages conflict with Docker's (docs.docker.com/engine/install/ubuntu)
  old=$(dpkg-query -W -f='${Package} ${Status}\n' docker.io docker-compose docker-compose-v2 docker-doc podman-docker 2>/dev/null \
        | awk '/install ok installed/{print $1}' | tr '\n' ' ' || true)
  [ -n "$old" ] && { $SUDO apt-get remove -y -qq $old >/dev/null; ok "removed Ubuntu's docker packages: $old"; }
  echo "        installing/upgrading:$todo (an upgrade of docker restarts running containers)"
  $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $todo >/dev/null
  ok "installed/upgraded:$todo"
fi

[ $CHECK = 1 ] && [ -n "$todo" ] && { echo "        (--check: nothing changed)"; }

# NVIDIA driver: Ubuntu's job, only checked
if command -v nvidia-smi >/dev/null && nvidia-smi >/dev/null 2>&1; then
  ok "NVIDIA driver $(nvidia-smi --query-gpu=driver_version --format=csv,noheader | head -1)"
else
  warn "NVIDIA driver not working (Ubuntu installs it: Software & Updates > Additional Drivers, or sudo ubuntu-drivers install; reboot)"
fi

[ $HAVE_SYSTEMD = 1 ] || { warn "no systemd here (a test container?): services, groups, Tailscale login and tank skipped"; exit 0; }

# Docker: running, nvidia runtime registered, you in the docker group
dk() { if docker info >/dev/null 2>&1; then docker "$@"; else $SUDO docker "$@"; fi; }
if [ $CHECK = 0 ]; then
  $SUDO systemctl enable --now docker containerd >/dev/null 2>&1 || true
  if ! dk info 2>/dev/null | grep -qi 'Runtimes:.*nvidia'; then
    $SUDO nvidia-ctk runtime configure --runtime=docker >/dev/null && $SUDO systemctl restart docker && ok "nvidia runtime registered with docker"
  fi
  id -nG "$ME" | tr ' ' '\n' | grep -qx docker || { $SUDO usermod -aG docker "$ME"; ok "$ME added to the docker group"; }
fi
dk info 2>/dev/null | grep -qi 'Runtimes:.*nvidia' && ok "docker $(dk version -f '{{.Server.Version}}'), nvidia runtime" \
  || warn "docker's nvidia runtime not registered"

# Tailscale: running, logged in under the bot's machine name (the public URL, Twilio and chat.js depend on it)
if [ $CHECK = 0 ]; then
  $SUDO systemctl enable --now tailscaled >/dev/null 2>&1 || true
  state=$(tailscale status --json 2>/dev/null | python3 -c 'import json,sys;print(json.load(sys.stdin).get("BackendState",""))' || true)
  if [ "$state" != Running ]; then
    echo "        Tailscale login: open the link it prints and sign in to the tailnet (tail53cc58)."
    echo "        If the old machine is still listed at https://login.tailscale.com/admin/machines, remove it first,"
    echo "        or this one becomes $TS_HOST-1 and the bot's public URL breaks."
    $SUDO tailscale up --hostname "$TS_HOST"
  fi
  $SUDO tailscale set --operator="$ME" >/dev/null 2>&1 || true
fi
dns=$(tailscale status --json 2>/dev/null | python3 -c 'import json,sys;print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null || true)
case "$dns" in
  "$TS_HOST".*) ok "tailscale $dns" ;;
  "") warn "tailscale not logged in yet" ;;
  *) warn "tailscale name is $dns, not $TS_HOST.*: remove the old machine in the admin page, then  sudo tailscale set --hostname $TS_HOST" ;;
esac

# tank: imported and mounted (a pool from the old install needs -f once: different host id)
if mountpoint -q "$POOL_MNT"; then ok "$POOL mounted at $POOL_MNT"
elif [ $CHECK = 1 ]; then warn "$POOL not mounted at $POOL_MNT (would import it)"
else
  $SUDO zpool import "$POOL" 2>/dev/null || $SUDO zpool import -f "$POOL" \
    || die "could not import the $POOL pool (sudo zpool import shows what is there)"
  $SUDO zpool set cachefile=/etc/zfs/zpool.cache "$POOL"      # imported again at every boot
  mountpoint -q "$POOL_MNT" && ok "$POOL imported at $POOL_MNT" || die "$POOL imported but not at $POOL_MNT (zfs get mountpoint $POOL)"
fi
