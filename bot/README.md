# Levadinho WhatsApp bot (trial)

The trial version of **Levadinho**, a WhatsApp guide for Madeira visitors. It covers
**PR1 Vereda do Areeiro only**, as a teaser for the 2026-10-19 meeting with the Regional
Secretary of Tourism, Environment and Culture, DRT and IFCN.

## How it works

```
WhatsApp → Meta Cloud API → webhook (app.py, :5020) → brain.py → local LLM (vLLM, :8001)
                                                       ├─ pr1_facts.md   (static PR1 knowledge)
                                                       └─ status.json    (live status + IPMA weather,
                                                                          fetched from levadinho-madeira.com every 10 min)
```

**Language rules:**
- **First contact:** if the message is a question, answer it in the language it's written in
  (PT/EN/FR/DE/PL, or English for anything else). Otherwise, e.g. the QR code's pre-filled
  "Olá Levadinho!", send the 5-language picker (a WhatsApp list message).
- **Privacy + language in one menu (2026-10-05, owner: "first the privacy as a menu, then the language"):**
  `brain.PICKER` is one list: the multilingual privacy text and the policy link, then "Pick your language to
  accept and continue". Each language row ("I accept · continue in English") accepts the notice and sets the
  language in one tap; the last row, `consent_no` "✖ Não aceito · Decline", declines. On Twilio it is the
  `levadinho_lang_picker_v3` Content template (`twilio_content.py`, `twilio_content.json`); typed, the decline
  word or the last row's number counts as `consent_no`.
- **Never silent:** after a greeting ("Hello Levadinho!", `meta["warm_up"]`) the bot answers with the follow-up
  question "Thanks! How may I help you today? 🥾" (5 languages, `ASK`), so the chat never looks hung. Unknown
  language → the English notice.
- **Twilio sender** `XEdff0fa9f3e11eb25f57ecf2e007eba1c` has `fallback_url` = the same `/levadinho/twilio`
  URL (a lost tap came back as Twilio error 11220 on the Funnel, 2026-10-05).
- **After that:** every question is answered in its own language (English if not one of the
  five). Anything that isn't a question gets a reply in the chosen language.
- Typing "idioma", "language", "langue", "sprache" or "język" re-opens the picker.

**Grounding:** the model may only use LIVE STATUS and `pr1_facts.md`. Live status always
wins. The status comes from the **official IFCN warnings list**, which IFCN does not update every
day: `status_block()` passes `status.json`'s `source.updated` ("IFCN list updated 14/09/2026") and
the model (and the location reply, `LOC_FAR`) says "according to IFCN's list, updated <date>",
never "this morning's check". Trail notes are Portuguese originals with translations: the model
gets the `en` text, else the `pt` original. Other trails get a link to the trails board at `/`, and off-topic requests are declined.

## Answers from the knowledge store only (since 2026-10-10)

Every follow-up is answered by the model with the 14 tools of `backend/kbtools.py` (the same ones the MCP server
exposes): trail status and facts, nearby trails, fees and rules, buses, taxis, weather, Funchal places (cable car,
market, museums, lidos), notices (cruise ships, events), **webcam** (the latest Rabaçal / Achada do Teixeira /
Pico do Areeiro frame, sent as a picture) and page search. Owner rule: **answer exactly what was asked**. The canned
answers of `answers.py` are no longer used for follow-ups (only "thanks" needs no model). `brain_tools.SYSTEM` holds
the tool-per-question rules; `answer_tools` adds the page's trail and the Madeira date/time. Since 2026-12-04 a "nearby" question that names no place gets a where-are-you question first (`nearby_question`, location button); the reply (town, "yes" = the page's trail, or a pin) gets a list built in code (`nearby_answer`: open trails ≤15 km, easy when asked, closest first, page links).
`guard.py` checks every reply: status only when asked or the trail is CLOSED, never "partly open", printed bus
timetables when the reply leaves departures out, no company names or offers, no invented workarounds, Monte = cable
car (never taxis). Regression: `python3 backend/tests/regression.py tools OUT.json` (49 questions, 49/49 on 2026-10-10).

**Fixes from the 15–20 Oct chats (20 Oct; live since the full restart that evening; uncommitted):**
- `answer_tools`: when a named trail comes with a day or time (`DAY_WORDS`: today/tomorrow/amanhã/morgen/demain/jutro…,
  "9h", "8:30", "8 Uhr"), the trail's IFCN status and note are added to the question, so the bot never guesses opening days.
- `guard.py`: if it drops a "partly open" sentence, it puts IFCN's official status lines back (and drops the model's
  retelling), even when the question wasn't about status ("PR1 tomorrow at 9h?").
- `brain_tools.SYSTEM`: start with the trail's status when they want to walk it on a day; PR1 taxi pick-up = Achada do
  Teixeira at start + ~4 h; shared ride €15–20 pp is the one allowed price and multiplies for a group (2 ≈ €30–40).
- Earlier (19 Oct 18:51, live since the 18:54 restart): no "Friday to Sunday" for PR1, taxis never on SIMplifica,
  no road to Pico Ruivo, never repeat the previous question, links in the visitor's language.

**Fixes from 21–22 Oct (live since the full restart of 22 Oct 22:26):**
- **Where is the visitor? (owner: "if it is not clear where the tourist is, the bot needs to ask")** —
  `brain.walkback_question()`: "can I walk back / turn around / go back to Areeiro" with no place named gets a
  deterministic question in the visitor's language (`WALKBACK_ASK`, PR1 variant on the PR1 pages `PR1_SOURCES`);
  the reply is folded into the original question and answered for that exact place (PR1's direction rule, never
  PR1.2 for "at Pico Ruivo"). `AT_PLACE` per language decides whether a place was named ("at/na/am/przy …").
- Every clarifying question (walk-back, pick-up) is now stored with `store.add_turn` before returning, so the
  follow-up keeps its context (it was lost before).
- `kbtools.trail_facts("PR1")`: monthly sunrise table + "watching the sunrise needs no ticket" note; same in
  `pr1_facts.md`. `guard.py`: a reply that invents a ban on dogs/bikes/drones/camping/picnics becomes the
  honest "no official rule" answer (`NO_RULE_ANSWER`, 5 languages).
- Regression set: 66 questions, 66/66 (`backend/tests/results/tools_v19.json`).
- Taxi booking form (`taxi_form.py`, `taxi_routes.json`) is committed but NOT wired in (owner: wait for the route
  prices and a full month of data); the brain hooks are parked in `taxi_form_brain.patch`.

**25 Oct 2026 (owner: "the prompt must be sleek, clear, easy to follow"):**
- **Short prompt.** `brain_tools.SYSTEM` is seven rules (~1.7 KB, was ~16 KB). What to call lives in each tool's
  description (`WHEN`, bot only: the public MCP keeps the plain docstrings); how to answer with a result travels inside
  that result as `how_to_answer` lines (`_how()`), so a rule is read only when it applies (PR1 tickets with PR1's
  status, the taxi templates with taxi_prices / transport, Monte with the cable car…). New rules go there, not in the
  prompt. `how_to_answer` goes FIRST in the result (since 2026-11-03): results are cut at `MAX_RESULT_CHARS` (12,000)
  and fees_and_rules runs to ~14,800, so at the end its rules were never seen. `_how()` also gets the visitor's words
  for question-triggered rules (`PAY_RULE`: all three SIMplifica payment methods; `SUNRISE_RULE`: sunrise without a
  ticket opens with "It isn't officially confirmed").
- **Fact check** (`bot/grounding.py`): every time, price, phone number, km, driving time and Portuguese-style place name
  in a reply must be in this turn's tool results or the visitor's own words (group-size arithmetic and the PR1
  start + 3–5 h finish allowed); dates are never allowed. Unsupported → the model is asked again once → what is still
  unsupported is cut → nothing left = the fixed no-data sentence (`grounding.NO_DATA`, written in code). The trace gets
  a `fact_check` row. It cannot see a claim with no number or name ("you don't need a 4x4").
- **Fixed sentences for what we don't have:** a tool can return `reply_exactly`, sent as it is when it is the turn's
  only call (a model told "we don't know" makes something up). First user: `places(near_place=…)` outside Funchal /
  Monte ("I only list places in Funchal and Monte…").
- `places(near_place=…)` and `find_trails(near_place=…)` take a town name (38 OpenStreetMap centres in `kbtools.TOWNS`).
- **Morning test:** collect job `bot_morning_test` (08:05) runs `backend/tests/morning.py`: the regression set plus the
  training question set (`seo_research/finetune/questions/*.jsonl`, local) on a copy of the chat store →
  `reports/data/bot_tests/<date>.json` and `summary.log`; exit 1 (red dot on the Data collection tab) when a regression
  test fails twice in a row. Since 2026-11-04 the set has 84 questions, and a question can carry `before` (earlier turns of a
  real chat, replayed on the same visitor), so follow-ups are tested.
- Misspelt and non-classified levadas: `resolve_trail` matches the distinctive words only; a levada name that is no PR
  trail gets a "not on IFCN's classified list" note (never "doesn't exist"); fee questions carry the named trail's fee;
  a bare "ok" gets a short acknowledgement.

**24 Oct 2026 (owner's live tests and the fine-tuning question set):**
- Two bot-only tools on top of the 14 public ones (not on the MCP server):
  - `kbtools.taxi_prices(pickup, destination, people)`: indicative prices per vehicle from `bot/taxi_routes.json`
    (car up to 4, van 5–10 = +20%; per-person share when the group size is given). Prices come from the owner's
    Funchal driver and, for Portela → Machico / Funchal, a hiker's report. The file is local-only
    (`git update-index --skip-worktree`): `bot/` is published by GitHub Pages and the prices must not be.
    Routes without a price get the metered wording; Achada → Areeiro keeps the €15–20 shared ride.
  - `kbtools.day_plan(plan, day)`: the owner's fixed answers, 5 languages, filled with that day's bus times:
    `pr11_pr1` (Balcões + PR1), `pr11_pr10` (Balcões + Levada do Furado), `portela_back` (Portela → Machico taxi or
    → Funchal). The tool's text IS the reply: `brain_tools.answer` returns it as is, and `answer_tools` skips the
    guard and the bus footer for it.
- `forecast_tomorrow` returns ready text in the visitor's language ("Cloud forecast for Pico do Areeiro, next N
  hours: tomorrow, morning (06–10): clear (3 of 5 models, middle value 22% cloud) …" + "Next forecast at 06:07
  tomorrow"); when it is the only call, the reply is that text. Forecasts run at 06:07, 12:07 (`forecast.py
  --latest` → `latest.json`) and 20:07 (dated file, the fog test's snapshot); `load.py forecast` takes the newer.
- Taxi payment = cash (`pickup_question` no longer fires on payment questions); PT car = "carro", van = "carrinha".
- Regression 66/66 offline (`tools_v31`–`v35`); `pr1-back-en`, `pr1-fee-en` and `taxi-achada-machico-en` fail
  intermittently (pass on rerun).

**26 Nov 2026 (real web chat: "is the nunth path open today … bus back to Lido" got PR10 Levada do Furado):** the Nun's Path (Eira do Serrado → Curral das Freiras) is not a PR trail, so the bot had nothing on it and invented a PR10 link. Now a fact sheet `facts:en:walk:nuns-path` in kb.doc (`backend/load.py`, sources in `seo_research/facts/nuns_path.md`: the parish council's own walk page from the web archive, Horários do Funchal line 181 on SIGA, the owner's "a bit steep in places"). `kbtools.nuns_path_q()` recognises the walk in 5 languages (also "walk from Eira do Serrado", not the forest road); `search` pins the sheet and adds today's remaining line 81 departures from Lombo Chão; `brain_tools.answer` prefetches it like Levada Nova. No official status: the bot never says OPEN or CLOSED for it. `brain.PLACE_NAMED` gained `serrado|lido` (the French, German and Polish versions were answered with the PR1 taxi pick-up question). Regression: `nuns-path-en`.

**25 Nov 2026 (two real Polish chats: far-ahead reopening, time zones):**
- "Will it be open in February?" (a month, a season, a year, or a date beyond the 5-day forecast;
  `brain_tools.far_ahead`): fixed sentences, no model, no forecast: the trail's status line, then "Nobody knows yet…
  IFCN decides… Keep checking the trail's page" (`FAR_REPLY`, 5 languages; `FAR_REPLY_ALL` when no trail is named).
  Not for the cable car, market, bus… (`NOT_TRAIL_W`). "When will it reopen?" keeps the forecast prefetch.
- Bot-only tool `kbtools.local_time(city_or_country, madeira_times, lang)`: Madeira's clock against another
  place's, from the system's time-zone database (zoneinfo): time now, difference, and Madeira hours rewritten on the
  visitor's clock ("9:00–12:30" → "10:00–13:30"). Places: `_TZ_ALIAS` (countries and cities in the 5 languages) plus
  zoneinfo's city names; an unknown place → fixed "I don't know the time zone of that place"; a country with several
  zones → "Which city do you mean?". `answer()` prefetches it for time-zone questions (`tz_question`), taking the
  hours from our last answer that gave any; converted hours go out as fixed sentences (`TZ_REPLY`).

**8 Nov 2026 (storm day: IPMA 5-day forecast, 92164005 + 0c3e1a69):**
- Bot-only tool `kbtools.weather_forecast(trail, place, region, lang)`: IPMA's 5-day forecast per place
  (`scripts/ipma_forecast.py`, the weather card's five places), `text` = "IPMA forecast for «area»:" + day lines,
  plus warnings in force, bad-weather days coming and the trail's status; reopening is IFCN's decision (never
  predicted). `forecast_tomorrow` stays for the summit cloud / sunrise question only.
- Reopening questions ("when will the trails reopen?", 5 languages, `brain_tools.REOPEN_Q`) while the trail or every
  trail is closed: `answer()` prefetches `weather_forecast` before the model's first round (the model called
  `trail_status` only, 6 of 6 replays). The storm chip in chat.js asks exactly this.
- Storm mode: guard keeps one status head during a blanket closure; `STORM_LEAD` once per 6 h, never for web users.
- MCP test: `backend/.venv/bin/python backend/tests/test_mcp.py` (the public MCP keeps 14 tools; weather_forecast is
  bot-only).

**25 Oct 2026 (live weather, 13fac3df):**
- `weather_now` and `forecast_tomorrow` fetch live when asked (owner: "run it when someone asks, keep it for one
  hour"): `kbtools._live(key, fetch)` keeps each result 3,600 s in the webhook process (a failed fetch is retried
  after 300 s). Weather = IPMA observations per region (summit 1210974, north 1210965, west 1210970 → 1210987,
  east 1210978, south 1200522; wind fallback 1210973); a region IPMA has no reading for falls back to the morning
  row in `kb.weather_obs`. The reply says when it was measured ("measured at 13:00"), never "right now".
  Forecast = Open-Meteo, 5 models, 3 days; the reply ends "Forecast made at HH:MM". When nobody asks, the
  06:07 / 12:07 / 20:07 forecasts still run.
- `guard.py` no longer reads "partly cloudy" as "partly open"; verbatim tool replies (`trace[-1]["verbatim"]`)
  skip the guard, like `day_plan`.
- Qwen3.5-122B-A10B (RedHatAI NVFP4) A/B against the live 35B on the same code: regression 63/66 both, training
  108/139 both, median reply 2.3 s vs 1.1 s, different mistakes (it put PR3 on SIMplifica, invented a drive time).
  The 35B stays. The 122B container `levadinho-llm-122b` is kept stopped; it needs `--kv-cache-memory-bytes 10G
  --max-num-seqs 16 --limit-mm-per-prompt '{"image":0,"video":0}' --tool-call-parser qwen3_xml`.
- **Rule test, 2026-11-04** (`how_to_answer` lines full / half / none, 2 rounds each; patches, guard and prompt unchanged): regression 72 → 70 → 69 of 72; training 170–178 of 270 in every arm (noise); no rules invented answers and dropped facts. The rules stay. Real answers graded since 5 Oct: 20 good, 14 flawed, 15 wrong of 49; follow-ups go wrong twice as often as first messages. Known causes, not fixed yet: repeated forecast (verbatim return + retry without history), `taxi_prices` returns every route, `transport` lacks trail start/end, no tool for nearby towns with buses.
- Known gap: the fact check (`grounding.py`) only catches ISO dates; a reply wrote "today (Sunday 25 October)"
  for the cruise question.

**Buses (2026-10-12):** after every bus timetable `brain.bus_footer` offers directions to the stop and the taxi
number (never for Monte). A **"bus now"** question asks for the visitor's location (WhatsApp location button; web chat
"📍 Share my location", `location_request` message in `/webchat`); a pin within 30 min gets the nearest boarding stop
with a bus left today, the next departures and a Google Maps walking link. Boarding points: `bot/bus_stops.json`.
Recorded: `location_requested` (`for: bus_now`), `bus_now_answered`, the pin as `location_fix` source `web_pin` /
`whatsapp_pin`. Needs a webhook restart to go live.

## The chat on our pages (since 2026-10-10)

`/chat.js` (site root) puts Levadinho's chat at the top of the pilot pages (`scripts/gen_chat.py`: the 8 trail-code
pages PR6.8, PR9.1, PR7, PR28, PR13, PR13.1, PR6.6, PR1.3 + getting-back, × 5 languages). It shows only when
`GET /health` says `"model": true`; asleep or off, the visitor gets the usual page. Opening message = the page's own
quick-answers card typed out (a CLOSED trail: the closure + the open trails nearby, nothing else); suggested
questions; follow-ups go to **`POST /webchat`** (app.py): same brain, same privacy notice (Accept buttons), same
analytics with channel `web`, visitor `web:<code>` (random code in the browser's localStorage `lvchat`).
- **Country:** looked up from the Funnel's `x-forwarded-for` IP with DB-IP Lite (`bot/geoip/`, git-ignored,
  refreshed monthly by the collect job `geoip_refresh`) and stored on the visitor; the IP is never stored.
- **The owner's browser** (`#skipgc` on any page, `#countme` undoes it) is answered but never recorded; the WhatsApp
  test number is `TEST_NUMBERS` in `.env`.
- Rate limit per code and per IP (in memory only). CORS: levadinho-madeira.com only.
- `GET /cam/<id>.jpg` serves the latest webcam frame (also for WhatsApp pictures via Twilio `media_url`).
- Testing from the workstation: it is on the tailnet, so Chrome sees the Funnel host as a private address and blocks
  the page's call; test with public DNS (`--host-resolver-rules="MAP microscopy-rig-system.tail53cc58.ts.net 176.58.92.199"`).
- Privacy requests for a web visitor: `python bot/privacy_request.py erase web:<code>`.

## Files

| File | Purpose |
|------|---------|
| `pr1_facts.md` | PR1 knowledge compiled 2026-09-26, brought in line with the verified research in `seo_research/facts/` on 2026-09-30 (fines €250–€2,500, operator and multi-day rates, the Areeiro bus, Santana taxi, reopening dates, September works). It has a "not confirmed" section the bot must not state as fact |
| `brain.py` | Conversation flow, language handling, prompt, LLM calls. Knows nothing about WhatsApp |
| `llm_control.py` | Wake-on-demand: is the model up, is the GPU free, `docker start`/`stop levadinho-llm`, the background waiter |
| `tests/test_wake_on_demand.py` | Offline tests (fake docker/GPU/model/WhatsApp, scratch SQLite): `python bot/tests/test_wake_on_demand.py` |
| `tests/test_followups.py` | Offline tests for privacy export/erase of the queue, the chat with the model down, the scrub sweep, `web-*` campaigns, the facts file and the IFCN wording: `python bot/tests/test_followups.py` |
| `store.py` | SQLite (`levadinho.db`): each visitor's language, state and consent choice, the last 8 exchanges (24 h TTL), de-duplication of message ids, guide tokens (30 days), messages waiting for the model (`pending`) and each visitor's last message time (`last_inbound`, for WhatsApp's 24 h window) |
| `chat.py` | Local test chat through the same brain: `python bot/chat.py` (interactive) or `python bot/chat.py "msg1" "msg2"` (scripted). A digit 1–5 answers the picker, `/reset` starts over. With the model asleep it prints "[model down — would queue …]" and the waking-up message instead of crashing (nothing is queued or started). Set `LEVADINHO_DB` to a scratch file to keep the test visitor out of the live store |
| `privacy_request.py` | GDPR access / erasure for one phone number (runbook: `db/PRIVACY_REQUESTS.md`) |
| `app.py` | FastAPI webhook for the Meta Cloud API: GET verification, POST with X-Hub-Signature-256 check, background replies, list-message picker, fallback for non-text messages. Also `POST /twilio` (Twilio sandbox, below) |
| `twilio_wa.py` | The Twilio WhatsApp Sandbox channel: signature check, form → message dict, plain-text picker / notice and typed replies, split + send through Twilio's REST API |
| `tests/test_twilio.py` | pytest, offline: `python -m pytest bot/tests/test_twilio.py -q` (signed / bad-signature posts, the normalised message, background send, the plain-text flow, queued replay, the 1,500-character split) |
| `twilio_env.sh` | Asks for the Twilio Account SID and Auth Token without echoing them (`read -rsp`) and rewrites the four `TWILIO_*` lines in `.env` (mode 600). Run it in a real terminal: Claude Code's `!` prompt has no TTY, so the script refuses |
| `requirements.txt`, `.env.example` | The webhook's Python packages (installed in the miniforge base Python) and every `.env` key, without values |
| `extract_facts.py` → `trail_facts.json` | Facts for all 37 trails (official scrape plus coordinates). **Not used by the trial**; kept for the multi-trail version |
| `.env` (git-ignored) | `WA_TOKEN`, `WA_PHONE_NUMBER_ID`, `WA_APP_SECRET`, `WA_VERIFY_TOKEN`; the `TWILIO_*` keys; optionally `LLM_URL`, `LLM_MODEL`, `STATUS_URL` and the wake-on-demand settings below |

**Heads-up:** GitHub Pages publishes everything in the repo, so this folder's source code is
publicly readable at levadinho-madeira.com/bot/. Secrets live only in the git-ignored `.env`.

## Running it

**Since the slim-down (Dec 2026) the bot runs in the one Levadinho container** (`compose.yml`, see the repo
README: model, database, webhook and job scheduler under supervisord). From the host:

```
./lv status            # processes + every job
./lv bot up            # checks the GPU, starts the model, waits until it answers
./lv bot down          # stops the model, frees the GPU; the webhook stays up and queues questions
./lv bot restart       # FULL restart: model + webhook, GPU shown in between
./lv webhook           # webhook only (wording or .env changes)
```

`bot/start.sh`, `stop.sh`, `watchdog.sh` and `db/backup.sh` are gone: their jobs are `levadinho bot up/down`,
the `watchdog` job (ops/bin/lv-watchdog) and the `backup` job (ops/bin/lv-backup → /mnt/tank/levadinho_restore).
The notes below describe the bot itself; where they say `start.sh`/`stop.sh`, read `./lv bot up`/`down`.

**Check the GPU is free before starting.** The model takes about 85 GB and is off when the container starts
(`LV_MODEL_AUTOSTART=false`); with wake-on-demand the webhook starts it by itself when a queued question waits.
- **Model:** vLLM (supervisord program `llm` in the container), Qwen3.6-35B-A3B-FP8, `127.0.0.1:8001`. Takes about 2 min
  to load; answers take about 0.5–1.5 s with thinking disabled.
- **Webhook:** uvicorn `app:app` on `127.0.0.1:5020` (program `webhook`), log in `data/logs/webhook.log`. Each
  incoming message logs its type and the last 4 digits of the sender.
- **Public URL (since 2026-09-28):** Tailscale Funnel, path `/levadinho` → `127.0.0.1:5020`, so
  the permanent base is `https://microscopy-rig-system.tail53cc58.ts.net/levadinho` (the prefix is
  stripped before it reaches the app). Meta's webhook is `…/levadinho/webhook`; `start.sh` adds the
  Funnel route if it's missing and re-points Meta (harmless now the URL never changes). Other apps'
  Funnel routes on this machine must be left alone. The Cloudflare quick tunnel is retired.
- **Audio guide:** `…/levadinho/guide/?r=<route>&l=<lang>&t=<token>`. The bot sends this link when
  a visitor shares a location pin near a route's start (or types "guide"/"guia" to get WhatsApp's
  "Send location" button). Routes are built by `build_route.py` from a GPX + `source.json` (Piper TTS
  in the git-ignored `bot/.tts/`). `routes/` is public; `routes_private/` (git-ignored, e.g. the
  owner's Ely test loop) is served only with a valid guide token. Desk test: add `&sim=1&speed=5`.
  Plan and task list: `WPA_Implementation_Plan.md` in the repo root.
- **Never touch** the system `cloudflared.service` (epiproc). Never `pkill -f`/`pgrep -f` a
  pattern that also appears in your own command line (it kills the shell); use the PID files.
- **To reset a phone to "new visitor" for testing,** delete its rows from `users` and `turns`
  in `levadinho.db`.

## Wake on demand (since 2026-09-30)

**2026-10-10 (owner):** the idle auto-stop is paused with `LLM_IDLE_MIN=0` in `.env` (model kept loaded while the
computer stays on); remove that line and do a full restart to restore the 30-minute rule.

The webhook runs all the time; the ~85 GB model runs only while it's needed (`llm_control.py`).

- **A message needs the model** (a free-text question, or classifying a first free-text message)
  **while it's down:** `brain.llm()` raises `LLMDown`, `app.py` queues the message in `store.py`
  (`pending`) and replies at once:
  - **GPU free** (≥ `LLM_GPU_FREE_GB` free): "Levadinho is waking up. Give me about 2 minutes 🥾"
    (pt/en/fr/de/pl, guessed from the message, else the chosen language), and `docker start
    levadinho-llm` (or the same `docker run` as `start.sh` if the container doesn't exist);
  - **GPU busy** (someone else's job, or the owner using the GPU): since 2026-11-29 the maintenance
    notice, "Levadinho is under maintenance and will be back soon. Your question is saved: I'll answer
    it here as soon as I'm back. Live trail status now: <homepage in the visitor's language>"
    (`brain.BUSY`, 5 languages). Nothing is stopped to make room. When the GPU frees, the waiter starts the
    model and answers.
  - A visitor gets one notice however many messages they send meanwhile; all are answered in order.
- **The waiter** (a thread started with the webhook) checks every 5 s: once the model answers it
  replays the queue. A queued message is answered only inside **WhatsApp's 24-hour window** from the
  visitor's last message; older ones are dropped and logged (and recorded, if the visitor accepted).
- **Works without the model:** the picker, the privacy notice and its buttons, the language choice,
  campaign QRs (guide link), "guide"/"guia" and location pins. Accept tapped while the model sleeps:
  the acceptance counts at once and the question asked before it is queued.
- **Idle stop:** after `LLM_IDLE_MIN` minutes without an incoming message (and nothing queued) the
  waiter runs `docker stop levadinho-llm`. It never stops anything else.
- **Privacy:** a queued exchange is recorded (`app.record()`, same consent rules) when it's
  answered or dropped, not before. Queued messages live in the working store for at most 24 h and are
  covered by `store.erase()`; `privacy_request.py access` exports them (and the last-incoming time).

| Setting (`.env`) | Default | Meaning |
|---|---|---|
| `LLM_ON_DEMAND` | `1` | `0` = old behaviour: the model is started by hand with `start.sh` and never stopped by the webhook |
| `LLM_AUTO_STOP` | `1` | `1` = stop the idle model whoever started it; `0` = only if the webhook started it (a model started by `start.sh` stays up) |
| `LLM_IDLE_MIN` | `30` | Idle minutes before the model is stopped; `0` = never |
| `LLM_GPU_FREE_GB` | `88` | Free GPU memory (GiB) needed to start the model |
| `LLM_RETRY_S` | `300` | Minimum wait before another start attempt after one that didn't come up |

**Website links** pre-fill a greeting in the page's language plus the page tag: `Hello Levadinho! 👋 #web-pr1`
(EN), `Olá …` (PT), `Bonjour … !` (FR), `Hallo …` (DE), `Cześć …` (PL); see `WA_PREFIX` in `scripts/gen_cta.py`.
The bot takes the language from that greeting, so website visitors go straight to the privacy notice (no
language menu). The tag is kept as the visitor's source (`source` in the store, `campaign_id` in analytics)
and its guide or trail is used when a question names none. Web chats (`/webchat`) record their page tag as `campaign_id` too
(since 2026-10-13), also on the anonymous `message_unrecorded` / `consent_declined` events. Campaign QRs (`#areeiro`, `#ely`) still get the
menu and then open their route's guide.

**Test phones (owner, 2026-10-05):** `TEST_NUMBERS` in `.env` (digits, comma-separated). Those numbers are
never recorded in the analytics database or guide logs; the working store is wiped when they write after an
hour of silence, and at once when they send `reset`. Test: `test_owner_test_number_leaves_nothing`.

**First contact (owner, 2026-10-05):** greetings need no model; anything that isn't a greeting waits for
Accept and is answered right after it (a waiting message starts loading the model); with nothing waiting,
Accept gets one short line. The language menu goes out only when the language can't be told, and only once.
A getting-from-A-to-B request first asks where the visitor is staying (the town is kept as `base`); the
answer uses `transport_facts.md` (official taxi numbers from IFCN's panels, Visit Madeira's contacts) and
never names a business that isn't in the facts. Tests: `tests/test_first_contact.py`.

## Logs and watchdog (since 2026-09-30)

- **`app.log` is never overwritten.** `start.sh` moves the previous one to
  `logs/app-<last write>.log` and keeps the 60 newest.
  - **Why:** on 30 Sep an overwrite destroyed the only record of why messages had stopped.
- **Every Meta delivery is logged:** accepted POSTs, with message and status counts; rejected
  POSTs, with the reason (bad or missing signature, not JSON); webhook verifications; and
  "reply delivery FAILED" statuses.
  - No phone numbers or IPs are logged.
- **`watchdog.sh`** runs from cron every 5 minutes, only while `.running` exists. `start.sh`
  creates the flag and `stop.sh` removes it, so a bot you switched off stays off.
  - **Checks:** the webhook, the public Funnel URL, Meta's API with our token (also catches "API
    access blocked"), and the model, if its container is running (asleep is normal with
    wake-on-demand).
  - **Output:** one line per run in `logs/watchdog.log`.
  - **Recovery:** after 3 failing runs in a row it does a FULL restart (`stop.sh --keep-running`,
    GPU logged, `start.sh`, GPU logged), at most once an hour. If another process still holds the
    GPU after the stop, it starts the webhook only and never the model.
- **"Restart the bot" always means the full cycle:** `stop.sh`, check that the GPU is empty,
  `start.sh`, check that it's reloaded. A webhook-only restart is just for code deploys, and must
  be called that.

## Analytics database (T6/T7, since 2026-09-28)

Every interaction is kept **permanently and pseudonymously** in Postgres + PostGIS, in the
Docker container `levadinho-db` (`127.0.0.1:5433`; data in
`/mnt/nvme8tb/levadinho_madeira/levadinho-db/`; `DB_URL` in `.env`). It runs always,
independently of the GPU bot.

- **Privacy notice first (T13, since 2026-09-28).** Levadinho answers nothing until the
  visitor taps **Accept** on a short notice (`brain.consent_prompt`, shown after the language
  pick, or straight away if the first message is a question). A question asked before Accept
  waits in the working store and is answered right after it. **Don't accept = no service.**
  - Legal basis: legitimate interest, not consent. Refusing service without acceptance rules
    consent out (GDPR Art. 7(4)); the policy says so.
  - Typing "privacy", "privacidade", "confidentialité", "Datenschutz" or "prywatność" shows the
    notice again; Don't accept then stops both recording and the service.
  - Before acceptance, or after declining, `app.record()` writes only an anonymous
    `message_unrecorded` / `consent_declined` event: no visitor id, text or position.
  - Accepts vs. declines: count `consent_given` vs. `consent_declined` events.
  - The acceptance is kept in `visitor.consent`, `consent_version` (the policy date,
    `brain.CONSENT_VERSION`) and `consent_at`.
  - The audio guide's GPS log is a true opt-in consent, asked in the guide itself. "Start · share my walk" sends the log; "Start without
    sharing" keeps everything on the phone.
  - **If the policy changes what is recorded,** bump `CONSENT_VERSION` in `brain.py` and
    `guide.js` together with the policy date.
- **Access and erasure requests:** `python bot/privacy_request.py access|erase <phone>`. Runbook in
  `db/PRIVACY_REQUESTS.md`.

- **No phone numbers or IP addresses.** A visitor is `visitor_id` = HMAC-SHA256 of the phone
  number with the key in `bot/.visitor_key`, which is git-ignored and backed up separately to
  `/mnt/tank/levadinho_backup/keys/`. Access and erasure requests recompute the id from the
  number (`privacy_request.py`).
- **Tables:**
  - `event`: every interaction;
  - `conversation_turn`: every message in and out, scrubbed. Rules replace phones, emails,
    codes and links; then the local model replaces names in the background. If the model is
    asleep, the row keeps `scrub_method='rules'` and a **sweep** (in the same background thread)
    re-scrubs it once `llm_control.is_up()`: every `SCRUB_SWEEP_S` (900 s), every `SCRUB_RETRY_S`
    (120 s) while a backlog is known, `SCRUB_BATCH` (25) rows at a time. The sweep never wakes the
    model or delays a reply. It only takes incoming text and the model's answers; a model output
    that fails the length guard is marked `rules+llm-rejected` and not retried;
  - `location_fix`: every GPS point and WhatsApp pin, stored individually;
  - `visitor`: country from the dialling code, and language;
  - lookups: `route`, `stop`, `campaign`, `event_type` (the catalogue). A `web-*` website tag
    is added to `campaign` (no route, description "website page link") the first time it's seen,
    fail-soft like every analytics write.
- **Self-describing:** every table and column has a `COMMENT`, e.g. `\d+ event` in psql.
- **Wiring:**
  - `app.py` calls `record()` after each reply, using the `meta` that `brain.handle()` fills
    (question labels come from the same `classify()` call);
  - the guide's `/guide/log` also writes to the database;
  - `analytics.py` is fail-soft: if the database is down, the bot keeps replying.
- **Setup / maintenance:** `python bot/analytics.py init` (schema + routes/campaigns, idempotent)
  and `python bot/analytics.py backfill` (imports `bot/tracklog/` test logs).
- **Backup:** `bot/db/backup.sh` runs at 03:30 from cron → `/mnt/tank/levadinho_backup/db/`,
  keeping 30 days.

## Twilio sandbox (since 2026-10-02)

Meta banned the WhatsApp Business account (below), so for the 19 October demo the bot also answers
on the **Twilio WhatsApp Sandbox**. The Meta path (`/webhook`) is untouched and works again as soon as
Meta lifts the ban; both can run at once.

```
WhatsApp → Twilio sandbox (+1 415 523 8886) → POST …/levadinho/twilio (app.py) → same process() / brain.py
         ← Twilio REST API (twilio_wa.send) ←───────────────────────────────────┘
```

- **Endpoint:** `https://microscopy-rig-system.tail53cc58.ts.net/levadinho/twilio` (the Funnel strips
  `/levadinho`, so uvicorn sees `/twilio`). Save it in Twilio console → Messaging → Try it out → Send a
  WhatsApp message → Sandbox settings → "When a message comes in", method POST.
- **How it differs from Meta:**
  - Twilio posts a form (`From`, `Body`, `ProfileName`, `MessageSid`, `NumMedia`, `Latitude`/`Longitude`),
    signed with `X-Twilio-Signature` over the **public** URL (`TWILIO_WEBHOOK_URL`); a bad signature gets 403.
  - `twilio_wa.normalise()` turns it into the dict the Meta path hands to `process()`, with
    `"channel": "twilio"` (a Meta message has no `channel` = Meta). The sender is the number as digits
    only, like Meta's, so the working store, the HMAC visitor id, the analytics, the privacy notice,
    `web-<tag>` sources and `privacy_request.py` all behave the same. `brain.py` is unchanged.
  - The webhook answers an empty `<Response/>` at once (Twilio gives up after 15 s) and replies in the
    background through the REST API. Replies over 1,500 characters go out as several messages, cut on
    paragraph boundaries. Each send logs Twilio's message SID; errors are logged as `Twilio API <status>`.
  - **No buttons or lists.** The picker is sent as text ending `1 Português · 2 English · 3 Français ·
    4 Deutsch · 5 Polski`; the visitor types the digit or the language. The privacy notice is the same
    text and policy link, with its last line replaced by "Reply *ACEITO / ACCEPT / ACCEPTER / AKZEPTIEREN /
    AKCEPTUJĘ* to continue, or NÃO ACEITAR / DON'T ACCEPT / REFUSER / ABLEHNEN / NIE AKCEPTUJĘ to decline"
    (in the visitor's language; the decline words are brain's Don't-accept button labels). Any of those
    words is accepted, case- and accent-insensitive. Declining works like the button: no service, or a
    withdrawal after "privacy". `CONSENT_VERSION` is recorded exactly as with the button. "guide" asks for a pin with "📎 → 📍" instead of the button.
  - **`join bark-wood`** (or any message starting `join `) counts as a first contact with no question:
    the picker, as for Meta's `request_welcome`. `join bark-wood #web-<tag>` becomes the website greeting,
    so the tag is recorded as the source.
- **`.env`:** `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_WA_FROM=whatsapp:+447455718697`
  (Levadinho's own sender since 2026-10-04; `whatsapp:+14155238886` while it was on the sandbox),
  `TWILIO_WEBHOOK_URL` (see `.env.example`). With the SID, token and FROM all set, `start.sh` only warns about a
  rejected Meta token (and checks the Twilio credentials), and the watchdog skips the Meta check
  (`meta=skipped:twilio` in `logs/watchdog.log`, also `skipped:no-token` when `WA_TOKEN` is empty).
- **Status (2026-10-02):** the webhook runs with the Twilio config; local `/health` and the Funnel
  `/levadinho/health` answer 200 and an unsigned `POST /twilio` gets 403. The first sends (12:04) failed
  with **401 / 20003 "Primary compliance profile is not approved"**: an account-level KYC check in
  Twilio's Trust Hub, not a code problem. The owner submitted the verification and the first reply went
  out at 12:16 (`Twilio sent SM…`, HTTP 201). A reply that fails this way is lost, not queued: the
  visitor must send the message again.
- **Log noise:** the `twilio` library logs every request (URL with the Account SID, response headers)
  at INFO into `app.log`. No token is written, but `logging.getLogger("twilio.http_client").setLevel(logging.WARNING)`
  in `app.py` would silence it (not done yet).
- **The website CTA** has pointed at Levadinho's own Twilio number +44 7455 718697 since 2026-10-04
  (`WA_NUMBER` in `scripts/gen_cta.py`). To go back to the sandbox: comment that `WA_NUMBER` / `WA_PREFIX`
  pair, uncomment the sandbox pair (`14155238886`, `join bark-wood`), run `python scripts/gen_cta.py`
  and commit the pages. The links then pre-fill `join bark-wood #web-<tag>`. Reverse to switch back.
- **Sandbox limits:**
  - one **shared** number (+1 415 523 8886) that shows as "Twilio", not Levadinho;
  - every phone must first send the **join phrase** `join bark-wood`;
  - after **72 h without a message** the phone drops out of the sandbox and must send the join phrase again;
  - **no interactive messages** (lists, buttons, location request), and the usual 24 h window for replies;
  - delivery to international numbers is **not guaranteed**: test the demo phones in advance.
  - Unverified: whether Twilio passes the join message on to the webhook or answers it itself. If it
    keeps it, the `#web-<tag>` is lost and the visitor's next message starts the normal flow. On
    2026-10-02 the first two test messages reached the webhook as ordinary text and no bare
    `join bark-wood` arrived (it would log `twilio POST ok: request_welcome`); still unconfirmed.

## Meta setup status (2026-09-28) — LIVE on a real number

> **BANNED since 2026-09-30 ~16:12 (still banned on 2026-10-01 18:17).** Meta's API reports the phone
> number `status: BANNED`, WABA error 141014 "The WABA is banned", `account_review_status: REJECTED`,
> business not verified. A banned account gets **no webhook deliveries** (the sender sees a single grey
> tick) although the verify handshake still succeeds, so the bot looks up but silent. The owner
> submitted an appeal on 2026-09-30 (business.facebook.com/accountquality); the payment-method error
> 141006 that Meta also listed disappeared on 2026-10-01. **Before restarting anything when the bot is
> silent, ask Meta:**
> `set -a; . bot/.env; set +a; curl -s "https://graph.facebook.com/v23.0/$WA_PHONE_NUMBER_ID?fields=status,health_status" -H "Authorization: Bearer $WA_TOKEN"`
> Restarts neither cause nor fix this. Everything below describes the account as it was before the ban.


- **Meta app:** "Levadinho" (ID 1433947322205284), published. Business portfolio "Levadinho-Madeira".
  - Privacy policy: https://levadinho-madeira.com/privacy/ (contact hello@levadinho-madeira.com).
- **Bot number: +44 7405 754593** (UK virtual mobile).
  - Phone number ID `1252178464655857`, WABA "Levadinho Madeira" `1087386100886727`.
  - Status CONNECTED, display name "Levadinho Madeira" approved, messaging tier 250 (before the ban; on 2026-10-02 `health_status` reported the display name as NOT approved — cause unknown).
  - **Open to any phone.**
- **Token:** a permanent System User token (`levadinho-bot`, id 61595071312731, never
  expires), with `whatsapp_business_messaging` + `whatsapp_business_management`, stored in `.env`.
- **Webhooks:** the WABA is subscribed to the app (`POST /{WABA}/subscribed_apps`).
  `start.sh` points the app webhook at the permanent Funnel URL.
- **WhatsApp profile** (set via the API):
  - the avatar picture;
  - category TRAVEL (registration had set it to GOVT);
  - the description;
  - website https://levadinho-madeira.com/.
- **Welcome message:** enabled (`conversational_automation`) and handled in `app.py`
  (`request_welcome` → picker). **Meta never actually sent it in tests**, so the reliable
  path is the QR code with a pre-filled message.
- **QR code** (git-ignored): only one is kept (owner, 2026-09-28), `bot/qr/levadinho-qr-prefilled.png`
  (copy in `~/Downloads/levadinho-qr.png`) → `https://wa.me/447405754593?text=Olá Levadinho! 👋`.
  Generated locally: free, never expires. Campaign QRs (e.g. `#ely`) were deleted; regenerate one
  with the `qrcode` package when needed (pre-fill `Olá Levadinho! 👋 #<tag>`).
  - A QR code can't send the first message itself; WhatsApp always requires the user to tap send.
- **The chat header shows the number, not the name,** until Meta verifies the business
  (Official Business Account or Meta Verified). That needs a registered company, which the
  owner will only create **after the Region clears Stage 1 (the 3-month trial)**.
- **The old test number** +1 555 175 9350 (ID 1411459425373096, WABA 1417869493809954) is
  kept as a comment in `.env`; `.env.bak-testnumber` is a backup.

## Known limits / ideas

- **SIMplifica availability is behind a citizen login and reCAPTCHA.** Don't scrape it. Ask
  the Region for a read-only availability feed; booking inside WhatsApp comes later
  (WhatsApp Flows plus a payment link).
- The bot can't track location in the background. Visitors share a pin or say where they're
  going. Messages the bot initiates outside the 24 h window need approved templates.

## Reopening alerts (since 2026-11-11)

During an IFCN island-wide closure the bot's first answer to each visitor ends with "Want a WhatsApp message as soon as
IFCN reopens the trails? Reply YES" (web chat: a wa.me link that sends "Notify me when the trails reopen #web-reopen").
YES / "notify me" puts the number on `reopen_watch` in `bot/levadinho.db` (STOP removes it; 30-day expiry; erased with
the working store). `scripts/storm_watch.py` WhatsApps the owner (`OWNER_WA` in `bot/.env`) on every new or removed IFCN
announcement; the owner's reply **SEND** (within 48 h) sends the reopening message to everyone waiting and removes each
number once WhatsApp accepts it. Outside the 24-hour window these go out as approved templates
(`twilio_content.py`: `levadinho_reopen_<lang>_v1`, `levadinho_owner_alert_v1`, category UTILITY).
`python3 bot/reopen_notify.py status` | `test-owner`. Code: `bot/reopen_notify.py`. Privacy policy section "Reopening alerts".

## Data alerts (since 2026-11-18)

Collect jobs marked `alert: fares|socials` in `collect/jobs.yaml` (the 7 fare collectors and social_pipeline,
phone_agents, phone_power, social_youtube, official_alert) WhatsApp the owner through `reopen_notify.tell_ops()` when
their last attempt fails, times out or saves fewer than `min_rows`, with a reminder every 6 h and a "back to normal"
message on the next good run (sub-hourly jobs only after 30 min of failure). `collect/run.py` also alerts when a job
hasn't started 20 min after its scheduled time (catch-up jobs whose time fell in the 22:00–09:00 quiet hours are judged
from 09:00). State: `collect/state/alerts.json`. Sending order: the `levadinho_ops_alert_v1` template once WhatsApp
approves it (`python3 bot/twilio_content.py` shows its status), plain text inside the 24-hour window, else the owner-alert
template prefixed "DATA ALERT, not a notice". A new fare or social job needs an `alert:` line.
