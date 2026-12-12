# Forecast saver for the fog/clear test (owner, 2026-10-06): once a day (20:07), save tomorrow's hourly forecast
# from five free models at the three cam spots, to score later against the cam labels (log.jsonl). Local only.
# Open-Meteo: free for non-commercial use, CC-BY 4.0 (credit it if anything is ever published).
# Open-Meteo answered 503 at 20:07 UTC on 6 and 7 Oct, so each request is retried for ~30 min; a second cron run at
# 21:37 tries again only if today's file is still missing ("--if-missing").
# forecast_days=3 (2026-10-24): the bot answers "tomorrow" all day, and the 20:07 run used to stop at tomorrow, so
# until the next 20:07 run there was no forecast for the day after. Scoring the fog test still uses the next day only.
import json, os, sys, time, urllib.error, urllib.request
D = os.environ.get("LEVADINHO_DATA") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
SPOTS = {"pico-do-arieiro": (32.7355, -16.9288, 1818), "achada-do-teixeira": (32.7648, -16.9211, 1592),
         "rabacal-madeira": (32.7550, -17.1340, 1290)}
MODELS = "ecmwf_ifs025,icon_global,gfs_seamless,meteofrance_seamless,ukmo_seamless"
VARS = "cloud_cover,cloud_cover_low,relative_humidity_2m,visibility,relative_humidity_850hPa,relative_humidity_800hPa"
os.makedirs(f"{D}/forecasts", exist_ok=True)
DEST = f"{D}/forecasts/{time.strftime('%F')}.json"
# Owner, 2026-10-24: three forecasts a day (06:07, 12:07, 20:07) for the bot. The 06:07 and 12:07 runs ("--latest") write
# forecasts/latest.json, so the dated 20:07 file the fog test scores stays the 20:07 snapshot; backend/load.py uses
# whichever of the two is newer for today.
if "--latest" in sys.argv:
    DEST = f"{D}/forecasts/latest.json"
if "--if-missing" in sys.argv and os.path.exists(DEST):
    sys.exit(0)


def fetch(url):
    for wait in (60, 120, 300, 600, 900, 0):
        try:
            return json.load(urllib.request.urlopen(url, timeout=60))
        except (urllib.error.URLError, TimeoutError) as e:
            if not wait:
                raise
            print(time.strftime("%FT%H:%MZ", time.gmtime()), "open-meteo:", e, f"- retry in {wait}s", flush=True)
            time.sleep(wait)


out = {"saved_utc": time.strftime("%FT%H:%MZ", time.gmtime()), "spots": {}}
for cam, (lat, lon, ele) in SPOTS.items():
    url = (f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&elevation={ele}&hourly={VARS}"
           f"&models={MODELS}&forecast_days=3&timezone=Europe/Lisbon")
    out["spots"][cam] = fetch(url)
json.dump(out, open(DEST, "w"))
print("saved", DEST)
