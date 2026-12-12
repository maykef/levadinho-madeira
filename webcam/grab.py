#!/usr/bin/env python3
"""The Pico do Areeiro (PR1) webcam: NetMadeira's 30-minute timelapse frames of the last 24 h that are not stored yet
(gaps fill themselves). The bot's webcam tool (backend/kbtools.py latest_frame) sends the newest real frame.

  python3 webcam/grab.py

Frames: $LEVADINHO_DATA/webcams/nm_pico-do-arieiro/<YYYY-MM-DD>/<HHMMSS>.jpg (Madeira time = the frame's slot).
Log: $LEVADINHO_DATA/webcams/grab.log.jsonl. Frames older than KEEP_DAYS are deleted.
"""
import datetime, json, os, shutil, urllib.request, zoneinfo

HERE = os.path.dirname(os.path.abspath(__file__))
STORE = os.path.join(os.environ.get("LEVADINHO_DATA") or os.path.join(os.path.dirname(HERE), "data"), "webcams")
TZ = zoneinfo.ZoneInfo("Atlantic/Madeira")
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Levadinho (hello@levadinho-madeira.com)",
      "Referer": "https://levadinho-madeira.com/"}
NM = "https://www.netmadeira.com/assets/images/services/webcams/timelapses/netmadeira/{slug}/24h/{stamp}.jpg"
SLUGS = ["pico-do-arieiro"]
KEEP_DAYS = 14


def log(**kw):
    os.makedirs(STORE, exist_ok=True)
    with open(os.path.join(STORE, "grab.log.jsonl"), "a") as f:
        f.write(json.dumps({"at": datetime.datetime.now(TZ).isoformat(timespec="seconds"), **kw}) + "\n")


def grab(slug):
    now = datetime.datetime.now(TZ)
    t = now.replace(minute=0 if now.minute < 30 else 30, second=0, microsecond=0)
    got = missing = 0
    for k in range(48):
        ts = t - datetime.timedelta(minutes=30 * k)
        out = os.path.join(STORE, f"nm_{slug}", ts.strftime("%Y-%m-%d"), ts.strftime("%H%M%S") + ".jpg")
        if os.path.exists(out):
            continue
        try:
            r = urllib.request.urlopen(urllib.request.Request(NM.format(slug=slug, stamp=ts.strftime("%Y_%m_%d_%H_%M")),
                                                              headers=UA), timeout=30)
            data, ctype = r.read(), r.headers.get("Content-Type", "")
        except Exception:  # noqa: BLE001  (slot skipped by the camera, or not published yet)
            missing += 1
            continue
        if not ctype.startswith("image/") or len(data) < 5000:
            missing += 1
            continue
        os.makedirs(os.path.dirname(out), exist_ok=True)
        open(out, "wb").write(data)
        got += 1
    cut = (now - datetime.timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    base = os.path.join(STORE, f"nm_{slug}")
    for d in os.listdir(base) if os.path.isdir(base) else []:
        if d < cut:
            shutil.rmtree(os.path.join(base, d), ignore_errors=True)
    log(cam=f"nm_{slug}", ok=True, new_frames=got, missing=missing)
    print(f"nm_{slug}: {got} new, {missing} missing")
    print(f"ROWS {got}")


if __name__ == "__main__":
    for s in SLUGS:
        grab(s)
