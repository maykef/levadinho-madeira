# Twilio pull (owner, 2026-10-11): WhatsApp traffic as Twilio itself saw it, to compare with GoatCounter's taps
# and with the analytics database (which only holds visitors who accepted the notice, and lost 30 Sep - 6 Oct to
# reports/delete_test_chats.sh). Free (Twilio REST API), no message text kept.
#   reports/data/twilio/messages.csv   one row per message: time (UTC), direction, status, error code, visitor (the
#                                      same 10-char HMAC prefix as the analytics DB), country from the dialling code,
#                                      test phone (TEST_NUMBERS), whatsapp or sms (Twilio's own account SMS), the #web-<tag> if the message carried one, our number
#   reports/data/twilio/daily.csv      per UTC day: messages in/out, failures, people (test phones left out), new people,
#                                      people who arrived with a #web tag, and GoatCounter's WhatsApp taps the same day
#                                      (whatsapp-web-* on the main site until 7 Oct, out-whatsapp on the events site after;
#                                      chat-wa = taps from the on-page chat, already inside out-whatsapp)
# Credentials: bot/.env (TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN), visitor key bot/.visitor_key; neither is printed.
#   python3 stats/twilio_pull.py              everything since the sender went live (2026-10-02)
import base64, collections, csv, datetime as dt, hashlib, hmac, importlib.util, json, os, re, sys, time, urllib.request
import phonenumbers

R = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join((os.environ.get("LEVADINHO_DATA") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")), "stats", "twilio")
SINCE = "2026-10-02"
ENV = dict(l.strip().split("=", 1) for l in open(os.path.join(R, "bot", ".env")) if "=" in l and not l.startswith("#"))
KEY = open(os.path.join(R, "bot", ".visitor_key")).read().strip().encode()
TEST = {re.sub(r"\D", "", n) for n in ENV.get("TEST_NUMBERS", "").split(",") if n.strip()}
# senders that are not visitors (visitor hash): the WhatsApp account-setup notice of 4 Oct ("Continue setting up your account")
SYSTEM = {"bb54be2fda"}
TAG = re.compile(r"#(web-[a-z0-9-]{1,40})")


def twilio_messages():
    sid, tok = ENV["TWILIO_ACCOUNT_SID"], ENV["TWILIO_AUTH_TOKEN"]
    auth = {"Authorization": "Basic " + base64.b64encode(f"{sid}:{tok}".encode()).decode()}
    url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json?DateSent%3E={SINCE}&PageSize=1000"
    out = []
    while url:
        page = json.load(urllib.request.urlopen(urllib.request.Request(url, headers=auth), timeout=60))
        out += page["messages"]
        url = "https://api.twilio.com" + page["next_page_uri"] if page.get("next_page_uri") else None
    return out


def when(m):
    import email.utils
    return email.utils.parsedate_to_datetime(m["date_sent"] or m["date_created"]).astimezone(dt.timezone.utc)


def country(digits):
    try:
        return phonenumbers.region_code_for_number(phonenumbers.parse("+" + digits)) or ""
    except Exception:
        return ""


def gc_taps(first, last):
    """GoatCounter WhatsApp taps per UTC day (visitors), from the stats API (no export limit)."""
    spec = importlib.util.spec_from_file_location("gc_pull", os.path.join(R, "stats", "gc_pull.py"))
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    taps, chat = collections.Counter(), collections.Counter()
    for name, want in (("hits", re.compile(r"^whatsapp-web-")), ("events", re.compile(r"^(out-whatsapp|chat-wa):"))):
        seen = []
        while True:
            q = f"/stats/hits?start={first}T00:00:00Z&end={last}T23:59:59Z&daily=true&limit=100"
            if seen:
                q += "&exclude_paths=" + ",".join(str(h["path_id"]) for h in seen)
            r = g.api(g.SITES[name], "GET", q)
            seen += r["hits"]
            time.sleep(0.3)
            if not r.get("more") or not r["hits"]:
                break
        for h in seen:
            if not want.match(h["path"]):
                continue
            for d in h.get("stats", []):
                if d["daily"]:
                    (chat if h["path"].startswith("chat-wa") else taps)[d["day"]] += d["daily"]
    return taps, chat


def main():
    os.makedirs(OUT, exist_ok=True)
    msgs = sorted(twilio_messages(), key=when)
    rows = []
    for m in msgs:
        inbound = m["direction"] == "inbound"
        digits = re.sub(r"\D", "", m["from"] if inbound else m["to"])
        tag = TAG.search(m["body"] or "") if inbound else None
        party = m["from"] if inbound else m["to"]
        rows.append({"time_utc": when(m).strftime("%Y-%m-%dT%H:%M:%SZ"), "direction": "in" if inbound else "out",
                     "status": m["status"], "error_code": m.get("error_code") or "",
                     "visitor": hmac.new(KEY, digits.encode(), hashlib.sha256).hexdigest()[:10] if digits else "",
                     "country": country(digits) if digits else "", "test": int(digits in TEST),
                     "channel": "whatsapp" if party.startswith("whatsapp:") else "sms",
                     "tag": tag[1] if tag else "", "media": m.get("num_media") or "0",
                     "our_number": "sandbox" if "14155238886" in (m["to"] if inbound else m["from"]) else "sender"})
    with open(os.path.join(OUT, "messages.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["time_utc"])
        w.writeheader(); w.writerows(rows)

    days = collections.defaultdict(lambda: collections.Counter())
    people, tagged, known = collections.defaultdict(set), collections.defaultdict(set), set()
    for r in rows:
        d = r["time_utc"][:10]
        days[d]["in" if r["direction"] == "in" else "out"] += 1
        if r["direction"] == "in" and r["error_code"]:
            days[d]["in_failed"] += 1
        if r["direction"] == "out" and r["status"] in ("failed", "undelivered"):
            days[d]["out_failed"] += 1
        if r["direction"] == "in" and not r["test"] and r["visitor"] and r["channel"] == "whatsapp" and r["visitor"] not in SYSTEM:
            people[d].add(r["visitor"])
            if r["tag"]:
                tagged[d].add(r["visitor"])
            if r["visitor"] not in known:
                known.add(r["visitor"]); days[d]["new_people"] += 1
    first = SINCE
    last = dt.datetime.now(dt.timezone.utc).strftime("%F")
    taps, chat = gc_taps(first, last)
    cols = ["date", "msgs_in", "msgs_out", "in_failed", "out_failed", "people", "new_people", "people_with_web_tag",
            "gc_whatsapp_taps", "gc_chat_wa_taps"]
    with open(os.path.join(OUT, "daily.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(cols)
        d = dt.date.fromisoformat(first)
        while d.isoformat() <= last:
            k = d.isoformat(); c = days[k]
            w.writerow([k, c["in"], c["out"], c["in_failed"], c["out_failed"], len(people[k]), c["new_people"],
                        len(tagged[k]), taps[k], chat[k]])
            d += dt.timedelta(1)
    print(f"twilio: {len(rows)} message(s), {len(known)} person(s) excluding test phones -> {OUT}")


if __name__ == "__main__":
    main()
