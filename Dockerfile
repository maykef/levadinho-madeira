# Levadinho: the whole back end in ONE container (owner, 12 Dec 2026).
#   model (vLLM, Qwen3.6-35B-A3B-FP8)  +  PostgreSQL/PostGIS  +  webhook (bot, web chat, audio guide)  +  job scheduler
# The website is NOT here: GitHub Pages serves it from this same repo, and the daily update runs as a GitHub Action.
# The repo itself is bind-mounted at /app (compose.yml), so `git pull` + `docker compose restart` updates the code.
#
# Base: the exact vLLM build the live bot ran on 12 Dec 2026 (0.30.1rc1.dev143), pinned by digest, never :nightly.
FROM vllm/vllm-openai@sha256:c718e2d7402c7e0c3449e76b6c43a3c595406fbcba8da87de0fa17742b00aad5

ARG UID=1000
ARG GID=1000
ENV DEBIAN_FRONTEND=noninteractive TZ=Atlantic/Madeira LANG=C.UTF-8 LEVADINHO_DATA=/app/data

RUN apt-get update && apt-get install -y --no-install-recommends \
        postgresql-16 postgresql-16-postgis-3 postgresql-contrib \
        supervisor tzdata curl git ca-certificates gnupg \
    && ln -sf /usr/share/zoneinfo/Atlantic/Madeira /etc/localtime && echo Atlantic/Madeira > /etc/timezone \
    && curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o /usr/share/keyrings/githubcli.gpg \
    && echo "deb [signed-by=/usr/share/keyrings/githubcli.gpg] https://cli.github.com/packages stable main" \
         > /etc/apt/sources.list.d/github-cli.list \
    && curl -fsSL https://dl.google.com/linux/linux_signing_key.pub | gpg --dearmor -o /usr/share/keyrings/google-chrome.gpg \
    && echo "deb [arch=amd64 signed-by=/usr/share/keyrings/google-chrome.gpg] https://dl.google.com/linux/chrome/deb/ stable main" \
         > /etc/apt/sources.list.d/google-chrome.list \
    && apt-get update && apt-get install -y --no-install-recommends gh nodejs npm google-chrome-stable \
    && rm -rf /var/lib/apt/lists/*

# The app user has the host user's uid, so files it writes in the bind-mounted repo belong to the owner.
RUN (getent group $GID >/dev/null && groupmod -n app "$(getent group $GID | cut -d: -f1)" || groupadd -g $GID app) \
    && (getent passwd $UID && usermod -l app -d /home/app -m $(getent passwd $UID | cut -d: -f1) || useradd -m -u $UID -g $GID -s /bin/bash app) \
    && mkdir -p /home/app/.config /home/app/.cache && chown -R $UID:$GID /home/app

# Headless Chrome driver for the APRAM berth-bookings page (cruise/berths.js, job cruise_calls).
RUN mkdir -p /opt/node && cd /opt/node && npm init -y >/dev/null && npm install --omit=dev puppeteer-core@23.11.1 >/dev/null
ENV NODE_PATH=/opt/node/node_modules

# The app's own Python, apart from vLLM's packages.
COPY ops/requirements.txt /tmp/requirements.txt
RUN uv venv /opt/app --python /usr/bin/python3 && uv pip install --python /opt/app/bin/python -r /tmp/requirements.txt
ENV PATH=/opt/app/bin:$PATH

COPY ops/supervisord.conf /etc/supervisor/supervisord.conf
COPY ops/bin/ /usr/local/bin/
RUN chmod +x /usr/local/bin/levadinho /usr/local/bin/lv-*

WORKDIR /app
ENTRYPOINT ["/usr/local/bin/lv-entrypoint"]
