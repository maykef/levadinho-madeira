#!/usr/bin/env python3
"""Levadinho job runner: every scheduled job declared in ops/jobs.yaml, run once a minute by the container's
`scheduler` program (ops/bin/lv-scheduler). Same runner as the old collect/run.py, without the phone/proxy parts.

  python3 ops/run.py init          apply ops/schema.sql to levadinho-db (idempotent)
  python3 ops/run.py list          print every job from jobs.yaml (and sync them into collect.job)
  python3 ops/run.py tick          run what is due since the last tick (+ catch-up of missed catch_up jobs); < 1 s
  python3 ops/run.py once <job>    run one job now, in the foreground (exit 0 when its last attempt is ok)
  python3 ops/run.py status        print the collect.health view

Per job: a flock in data/state/<job>.lock (never two runs of the same job), a kill after timeout_s, retries
with backoff, stdout+stderr appended to data/logs/jobs/<job>/<YYYY-MM-DD>.log and one row per attempt in
collect.run. The DB connection is the one backend/load.py uses: DB_URL from the environment or bot/.env.
If the DB is unreachable the row is queued in data/state/pending.jsonl and flushed on the next tick.
Dependencies (ops/requirements.txt): psycopg, pyyaml, croniter. A job's cwd is relative to the repo root.
"""
import datetime as dt
import fcntl
import json
import os
import re
import shlex
import signal
import statistics
import subprocess
import sys
import time

import psycopg
import yaml
from croniter import croniter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.environ.get("LEVADINHO_DATA") or os.path.join(ROOT, "data")
STATE = os.path.join(DATA, "state")
JOBS_YAML = os.path.join(HERE, "jobs.yaml")
LOG_ROOT = os.path.join(DATA, "logs", "jobs")
PENDING = os.path.join(STATE, "pending.jsonl")
LAST_SPAWN = os.path.join(STATE, "last_spawn.json")
CURRENT = {}                 # the attempt in progress: proc, run_id, row (for the SIGTERM handler)
TICK_WINDOW_S = 120          # a fire inside this window counts as "due now"; older fires are catch-ups
PYTHON = sys.executable


# ----------------------------------------------------------------------------- config
def db_url():
    if os.environ.get("DB_URL"):
        return os.environ["DB_URL"]
    for line in open(os.path.join(ROOT, "bot", ".env"), encoding="utf-8"):
        if line.startswith("DB_URL="):
            return line.split("=", 1)[1].strip()
    sys.exit("DB_URL not set and not in bot/.env")


def load_jobs():
    with open(JOBS_YAML, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    jobs = {}
    for j in cfg["jobs"]:
        for k in ("name", "schedule", "cmd", "cwd", "timeout_s"):
            if k not in j:
                sys.exit(f"jobs.yaml: job {j.get('name', '?')} lacks {k}")
        if not croniter.is_valid(j["schedule"]):
            sys.exit(f"jobs.yaml: bad schedule for {j['name']}: {j['schedule']!r}")
        j["cwd"] = os.path.normpath(os.path.join(ROOT, j["cwd"]))
        j.setdefault("retries", 0)
        j.setdefault("catch_up", False)
        j.setdefault("enabled", False)
        j["expected_interval_s"] = expected_interval(j["schedule"])
        j["overdue_before"] = overdue_before(j["schedule"], j["timeout_s"])
        jobs[j["name"]] = j
    return jobs


def now_local():
    return dt.datetime.now().astimezone()


def expected_interval(schedule):
    """Typical gap between fires: the median of the next 20 gaps."""
    it = croniter(schedule, now_local())
    times = [it.get_next(dt.datetime) for _ in range(21)]
    return int(statistics.median((b - a).total_seconds() for a, b in zip(times, times[1:])))


def overdue_before(schedule, timeout_s):
    """The fire two back from now (allowing the timeout): a job whose last ok run started before it has missed two
    fires in a row. Follows the cron, so a job off overnight (quiet hours 21:00-08:00) isn't overdue in the morning."""
    f1 = last_fire(schedule, now_local() - dt.timedelta(seconds=timeout_s))
    return last_fire(schedule, f1 - dt.timedelta(seconds=1))


def last_fire(schedule, at):
    return croniter(schedule, at).get_prev(dt.datetime)


# ----------------------------------------------------------------------------- db
def connect():
    return psycopg.connect(db_url(), connect_timeout=5)


def sync_jobs(conn, jobs):
    with conn.cursor() as cur:
        for j in jobs.values():
            cur.execute(
                """INSERT INTO collect.job (name, schedule, cmd, cwd, timeout_s, retries, catch_up, enabled,
                                            expected_interval_s, overdue_before, updated_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now())
                   ON CONFLICT (name) DO UPDATE SET schedule = EXCLUDED.schedule, cmd = EXCLUDED.cmd,
                     cwd = EXCLUDED.cwd, timeout_s = EXCLUDED.timeout_s, retries = EXCLUDED.retries,
                     catch_up = EXCLUDED.catch_up, enabled = EXCLUDED.enabled,
                     expected_interval_s = EXCLUDED.expected_interval_s, overdue_before = EXCLUDED.overdue_before,
                     updated_at = now()""",
                (j["name"], j["schedule"], j["cmd"], j["cwd"], int(j["timeout_s"]), int(j["retries"]),
                 bool(j["catch_up"]), bool(j["enabled"]), j["expected_interval_s"], j["overdue_before"]))
        # a job removed from jobs.yaml used to linger enabled in collect.job and clutter collect.health
        # (found 2026-10-22: the five pre-merge social_* rows); disable it, keep its run history
        cur.execute("UPDATE collect.job SET enabled = false, updated_at = now() "
                    "WHERE enabled AND name <> ALL(%s)", (list(jobs),))
    conn.commit()


def last_starts(conn):
    """Latest started_at per job, any status but 'skipped' (a skipped run means the lock was held: a run exists)."""
    rows = conn.execute("SELECT job, max(started_at) FROM collect.run WHERE status <> 'skipped' GROUP BY job").fetchall()
    return {job: ts for job, ts in rows}


def queue_pending(row):
    os.makedirs(STATE, exist_ok=True)
    with open(PENDING, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, default=str) + "\n")


def insert_run(conn, row):
    conn.execute(
        """INSERT INTO collect.run (job, started_at, ended_at, status, trigger, attempt, exit_code, rows, note, log_path, egress_ip)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (row["job"], row["started_at"], row["ended_at"], row["status"], row["trigger"], row["attempt"],
         row["exit_code"], row["rows"], row["note"], row["log_path"], row.get("egress_ip")))
    conn.commit()


def flush_pending(conn):
    if not os.path.exists(PENDING):
        return 0
    n = 0
    with open(PENDING, encoding="utf-8") as f:
        lines = [l for l in f if l.strip()]
    for line in lines:
        row = json.loads(line)
        for k in ("started_at", "ended_at"):
            if row.get(k):
                row[k] = dt.datetime.fromisoformat(row[k])
        insert_run(conn, row)
        n += 1
    os.remove(PENDING)
    return n


# ----------------------------------------------------------------------------- running one job
def run_once(job, trigger="manual"):
    """Run `job` now with lock, timeout and retries. Returns the exit status (0 = last attempt ok)."""
    jobs = load_jobs()
    if job not in jobs:
        sys.exit(f"unknown job {job!r}; see `run.py list`")
    j = jobs[job]
    os.makedirs(STATE, exist_ok=True)
    lock = open(os.path.join(STATE, f"{job}.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        record({"job": job, "started_at": now_local(), "ended_at": now_local(), "status": "skipped",
                "trigger": trigger, "attempt": 1, "exit_code": None, "rows": None,
                "note": "skipped: previous run still holds the lock", "log_path": None})
        print(f"{job}: skipped, still running", file=sys.stderr)
        return 0

    signal.signal(signal.SIGTERM, _killed)
    signal.signal(signal.SIGINT, _killed)
    attempts = 1 + int(j["retries"])
    code = 1
    for attempt in range(1, attempts + 1):
        started = now_local()
        log_dir = os.path.join(LOG_ROOT, job)
        os.makedirs(log_dir, exist_ok=True)
        log_path = os.path.join(log_dir, started.strftime("%Y-%m-%d") + ".log")
        row = {"job": job, "started_at": started, "ended_at": None, "status": "running", "trigger": trigger,
               "attempt": attempt, "exit_code": None, "rows": None, "note": None, "log_path": log_path}
        run_id = record(row)       # 'running' row (updated below); None when the DB is down
        CURRENT.update(run_id=run_id, row=row, proc=None)
        status, code, tail_out, tail_err = execute(j, log_path, started, attempt, attempts)
        rows = parse_rows(tail_out)
        note = (tail_out[-1] if status == "ok" and tail_out else
                " | ".join(tail_err[-5:] or tail_out[-3:])[-500:] or f"{status} (no output)")
        # 12 Nov: easyJet 'ok, ROWS 0' on 4 of 19 days (no phone tether: "stopped early: no phone could open a
        # session", exit 0). A job that declares min_rows fails when it reports fewer rows (or none).
        if status == "ok" and j.get("min_rows") and (rows is None or rows < int(j["min_rows"])):
            status = "fail"
            note = f"ROWS {rows} < min_rows {j['min_rows']}: " + " | ".join(tail_err[-3:] or tail_out[-2:])[-400:]
        row.update(ended_at=now_local(), status=status, exit_code=code, rows=rows,
                   egress_ip=parse_egress(tail_out), note=note)
        finish(run_id, row)
        CURRENT.clear()
        if status == "ok":
            break
        if attempt < attempts:
            time.sleep(30 * attempt)
    fcntl.flock(lock, fcntl.LOCK_UN)
    if j.get("alert"):
        try:
            alert_result(j, status, row.get("note"), row.get("rows"))
        except Exception as e:  # noqa: BLE001  (an alert never breaks the job)
            print(f"owner alert failed: {e!r}", file=sys.stderr)
    return 0 if status == "ok" else (124 if status == "timeout" else 1)


def _killed(signum, _frame):
    """12 Nov: a kill of the runner left the job's process group running (own session) and its row 'running'
    forever (gflights, ryanair_far). Stop the group, close the row as failed, exit."""
    proc = CURRENT.get("proc")
    if proc is not None and proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=20)
        except Exception:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                pass
    row = CURRENT.get("row")
    if row is not None and row.get("log_path"):      # keep what the job printed (the .part files)
        try:
            with open(row["log_path"], "a", encoding="utf-8") as log:
                for label in ("out", "err"):
                    part = row["log_path"] + f".part.{label}"
                    if os.path.exists(part):
                        log.write(f"--- std{label}\n" + open(part, encoding="utf-8", errors="replace").read())
                        os.remove(part)
                log.write(f"==== {now_local().strftime('%F %T')} runner killed ({signal.Signals(signum).name})\n")
        except OSError:
            pass
    if row is not None:
        row.update(ended_at=now_local(), status="fail", exit_code=128 + signum,
                   note=f"runner killed ({signal.Signals(signum).name}); job stopped")
        finish(CURRENT.get("run_id"), row)
    sys.exit(128 + signum)


def reap_abandoned(conn, jobs):
    """'running' rows whose runner is gone (lock free) and that are past every timeout: close them as failed."""
    rows = conn.execute("SELECT id, job, started_at FROM collect.run WHERE status = 'running'").fetchall()
    now = now_local()
    n = 0
    for rid, job, started in rows:
        j = jobs.get(job)
        limit = (int(j["timeout_s"]) + 120) * (1 + int(j.get("retries", 0))) if j else 6 * 3600
        if (now - started).total_seconds() < limit:
            continue
        lp = os.path.join(STATE, f"{job}.lock")
        if os.path.exists(lp):
            with open(lp, "a") as f:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(f, fcntl.LOCK_UN)
                except BlockingIOError:
                    continue                       # a runner still holds it
        conn.execute("UPDATE collect.run SET status='fail', ended_at=now(), note=%s WHERE id=%s",
                     ("abandoned: the runner died without closing this run", rid))
        n += 1
    if n:
        conn.commit()
    return n


def execute(j, log_path, started, attempt, attempts):
    """Run the command, append its output to the day log. Returns (status, exit_code, stdout_tail, stderr_tail)."""
    with open(log_path, "a", encoding="utf-8") as log:
        log.write(f"\n==== {started.strftime('%F %T')} {j['name']} attempt {attempt}/{attempts}: {j['cmd']} (cwd {j['cwd']})\n")
        log.flush()
        out_path = log_path + ".part.out"
        err_path = log_path + ".part.err"
        with open(out_path, "w", encoding="utf-8") as out, open(err_path, "w", encoding="utf-8") as err:
            proc = subprocess.Popen(["bash", "-c", j["cmd"]], cwd=j["cwd"], stdout=out, stderr=err,
                                    start_new_session=True,      # unbuffered: the dashboard shows the log live
                                    env={**os.environ, "PYTHONUNBUFFERED": "1"})
            CURRENT["proc"] = proc
            try:
                code = proc.wait(timeout=int(j["timeout_s"]))
                status = "ok" if code == 0 else "fail"
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, 15)
                    proc.wait(timeout=20)
                except Exception:
                    try:
                        os.killpg(proc.pid, 9)
                    except Exception:
                        pass
                code, status = 124, "timeout"
        tails = []
        for label, path in (("stdout", out_path), ("stderr", err_path)):
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
            os.remove(path)
            if text:
                log.write(f"--- {label}\n{text}" + ("" if text.endswith("\n") else "\n"))
            tails.append([l for l in text.splitlines() if l.strip()][-20:])
        ended = now_local()
        log.write(f"==== {ended.strftime('%F %T')} {status} exit {code} after {int((ended - started).total_seconds())} s\n")
    return status, code, tails[0], tails[1]


def parse_egress(lines):
    """The fare collectors print 'EGRESS <public ip>' once their phone's SIM is verified."""
    for line in reversed(lines):
        m = re.match(r"^EGRESS\s+([0-9a-fA-F.:]+)\s*$", line)
        if m:
            return m.group(1)
    return None


def parse_rows(lines):
    for line in reversed(lines):
        m = re.match(r"^ROWS\s+(\d+)\s*$", line)
        if m:
            return int(m.group(1))
    return None


def record(row):
    """Insert the run row; returns its id, or None when the DB is unreachable (then it is queued at finish)."""
    try:
        with connect() as conn:
            rid = conn.execute(
                """INSERT INTO collect.run (job, started_at, ended_at, status, trigger, attempt, exit_code, rows, note, log_path)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (row["job"], row["started_at"], row["ended_at"], row["status"], row["trigger"], row["attempt"],
                 row["exit_code"], row["rows"], row["note"], row["log_path"])).fetchone()[0]
            conn.commit()
            return rid
    except Exception as e:
        if row["status"] != "running":
            queue_pending(row)
        print(f"collect.run: DB unreachable ({type(e).__name__}); queued", file=sys.stderr)
        return None


def finish(run_id, row):
    if run_id is None:
        queue_pending(row)
        return
    try:
        with connect() as conn:
            conn.execute("UPDATE collect.run SET ended_at=%s, status=%s, exit_code=%s, rows=%s, note=%s, egress_ip=%s WHERE id=%s",
                         (row["ended_at"], row["status"], row["exit_code"], row["rows"], row["note"], row.get("egress_ip"), run_id))
            conn.commit()
    except Exception as e:
        queue_pending(row)
        print(f"collect.run: DB unreachable at finish ({type(e).__name__}); queued", file=sys.stderr)


# ----------------------------------------------------------------------------- owner alerts (WhatsApp)
# Owner, 2026-11-18: "We cannot lose data. Make Levadinho text me via WhatsApp if a fare run isn't working. Same with
# socials." Jobs with `alert: <label>` in jobs.yaml: a failed run (min_rows included) or a run that never started
# -> one WhatsApp through bot/reopen_notify.tell_ops; a reminder every ALERT_REPEAT_S while it stays broken; one
# "back to normal" when it next succeeds. Sub-hourly jobs alert only after ALERT_STREAK_S of continuous failure
# (one adb blip is not an outage). State: collect/state/alerts.json.
ALERTS = os.path.join(STATE, "alerts.json")
ALERT_REPEAT_S = 6 * 3600
ALERT_STREAK_S = 30 * 60
MISSED_GRACE_MIN = 20         # a run that hasn't started 20 min after its fire = not running


def _alerts_load():
    try:
        return json.load(open(ALERTS))
    except (OSError, ValueError):
        return {}


def _alerts_save(st):
    os.makedirs(STATE, exist_ok=True)
    tmp = ALERTS + ".tmp"
    json.dump(st, open(tmp, "w"), indent=1)
    os.replace(tmp, ALERTS)


def _tell(what, text):
    sys.path.insert(0, os.path.join(ROOT, "bot"))
    import reopen_notify
    res = reopen_notify.tell_ops(what, text)
    print(f"owner alert ({what}): {res}", file=sys.stderr)
    return res


def _label(j):
    return str(j.get("alert_name") or j["name"])


def alert_result(j, status, note, rows):
    """After a job's last attempt: alert on failure, 'back to normal' after an alerted failure."""
    lock = open(ALERTS + ".lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    try:
        st = _alerts_load()
        now = time.time()
        cur = st.get(j["name"]) or {}
        if status == "ok":
            if cur.get("sent"):
                _tell(f"{_label(j)} back to normal", f"latest run ok, {rows if rows is not None else 'no'} rows")
            st.pop(j["name"], None)
            _alerts_save(st)
            return
        cur.setdefault("since", now)
        cur["note"] = (note or status)[:300]
        streak_ok = j["expected_interval_s"] >= 3600 or now - cur["since"] >= ALERT_STREAK_S
        if streak_ok and now - cur.get("sent", 0) >= ALERT_REPEAT_S:
            if cur["note"].startswith("OFFICIAL NOTICE"):     # official_alert: a post found, not a breakdown
                res = _tell("official account post found (capture is working)", cur["note"])
            else:
                res = _tell(f"{_label(j)} not working", f"run {status}: {cur['note']}")
            if res.startswith("sent"):
                cur["sent"] = now
        st[j["name"]] = cur
        _alerts_save(st)
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)


def alert_missed(jobs, starts, now):
    """From tick (day hours only): an alert job with no run started 20 min after its latest fire (09:00 for a catch-up
    job whose fire fell in quiet hours) -> "not running"."""
    lock = open(ALERTS + ".lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    try:
        st = _alerts_load()
        changed = False
        for name, j in jobs.items():
            if not j.get("alert") or not j["enabled"]:
                continue
            fire = last_fire(j["schedule"], now - dt.timedelta(minutes=MISSED_GRACE_MIN))
            due = fire
            if not (DAY_FROM <= fire.hour < DAY_TO):          # fire in quiet hours: catch-up at 09:00, or nothing
                if not j["catch_up"]:
                    continue
                due = fire.replace(hour=DAY_FROM, minute=0, second=0, microsecond=0)
                if fire.hour >= DAY_TO:
                    due += dt.timedelta(days=1)
            last = starts.get(name)
            if (last is not None and last >= fire) or (now - due).total_seconds() < MISSED_GRACE_MIN * 60:
                continue
            cur = st.get(name) or {}
            if time.time() - cur.get("sent", 0) < ALERT_REPEAT_S:
                continue
            when = last.strftime("%d %b %H:%M") if last else "never"
            res = _tell(f"{_label(j)} not running", f"no run started since {when}; scheduled {j['schedule']}")
            if res.startswith("sent"):
                cur.update(sent=time.time(), since=cur.get("since", time.time()), note="not running")
                st[name] = cur
                changed = True
        if changed:
            _alerts_save(st)
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)


# ----------------------------------------------------------------------------- tick
# Quiet hours (owner, 2026-11-16: "no noises after 22:00 ... run from 9AM to 10PM"): no job starts between 22:00 and
# 09:00 local time. Jobs whose fire falls in that window run at 09:00 if catch_up is true; otherwise the next day fire.
DAY_FROM, DAY_TO = 9, 22


def tick():
    jobs = load_jobs()
    now = now_local()
    os.makedirs(STATE, exist_ok=True)
    spawned = {}
    if os.path.exists(LAST_SPAWN):
        spawned = {k: dt.datetime.fromisoformat(v) for k, v in json.load(open(LAST_SPAWN)).items()}
    starts = {}
    db_ok = False
    try:
        with connect() as conn:
            n = flush_pending(conn)
            if n:
                print(f"flushed {n} pending row(s)")
            sync_jobs(conn, jobs)
            r = reap_abandoned(conn, jobs)
            if r:
                print(f"closed {r} abandoned run(s)")
            starts = last_starts(conn)
            db_ok = True
    except Exception as e:
        print(f"tick: DB unreachable ({type(e).__name__}); using data/state/last_spawn.json only", file=sys.stderr)
    for name, ts in spawned.items():          # a spawn the DB hasn't seen yet (child still connecting), or DB down
        if name not in starts or starts[name] < ts:
            starts[name] = ts

    quiet = not (DAY_FROM <= now.hour < DAY_TO)
    if quiet:
        print(f"{now.strftime('%F %T')} quiet hours ({DAY_TO}:00-{DAY_FROM:02d}:00): nothing spawned") if now.minute == 0 else None
    for name, j in jobs.items():
        if (quiet and not j.get("quiet_ok")) or not j["enabled"]:
            continue                                    # quiet_ok: silent job allowed in quiet hours (weekly_sweep, owner 2026-11-21)
        fire = last_fire(j["schedule"], now)
        last = starts.get(name)
        if last is not None and last >= fire:
            continue                                    # already ran for this fire
        missed_s = (now - fire).total_seconds()
        if missed_s <= TICK_WINDOW_S:
            trigger = "due"
        elif j["catch_up"]:
            trigger = "catch-up"
        else:
            continue                                    # sub-hourly job: wait for the next fire
        subprocess.Popen([PYTHON, os.path.abspath(__file__), "once", name, "--trigger", trigger],
                         cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        spawned[name] = now
        print(f"{now.strftime('%F %T')} spawned {name} ({trigger}, fire {fire.strftime('%F %T')})")
    json.dump({k: v.isoformat() for k, v in spawned.items()}, open(LAST_SPAWN, "w"))
    if not quiet and db_ok and now.minute % 10 == 0:
        try:
            alert_missed(jobs, starts, now)
        except Exception as e:  # noqa: BLE001
            print(f"alert_missed failed: {e!r}", file=sys.stderr)


# ----------------------------------------------------------------------------- read-only views
def list_jobs():
    jobs = load_jobs()
    try:
        with connect() as conn:
            sync_jobs(conn, jobs)
    except Exception as e:
        print(f"(DB unreachable: {type(e).__name__}; listing from jobs.yaml only)", file=sys.stderr)
    print(f"{'job':28} {'enabled':8} {'schedule':16} {'catch_up':9} {'timeout':8} {'retries':8} cmd")
    for j in jobs.values():
        print(f"{j['name']:28} {'yes' if j['enabled'] else 'no':8} {j['schedule']:16} "
              f"{'yes' if j['catch_up'] else 'no':9} {int(j['timeout_s']):<8} {int(j['retries']):<8} {j['cmd']}")


def fmt_td(td):
    if td is None:
        return "-"
    s = int(td.total_seconds())
    if s < 3600:
        return f"{s // 60} min"
    if s < 86400:
        return f"{s / 3600:.1f} h"
    return f"{s / 86400:.1f} d"


def status():
    with connect() as conn:
        sync_jobs(conn, load_jobs())
        rows = conn.execute("""SELECT job, enabled, last_status, last_started, age, last_ok, expected_interval_s,
                                      overdue, consecutive_failures, last_note
                               FROM collect.health WHERE enabled ORDER BY job""").fetchall()
    print(f"{'job':28} {'on':3} {'last':8} {'started':17} {'age':8} {'cadence':8} {'overdue':8} {'fails':6} note")
    for job, enabled, last, started, age, last_ok, cadence, overdue, fails, note in rows:
        print(f"{job:28} {'yes' if enabled else 'no':3} {last or '-':8} "
              f"{started.astimezone().strftime('%F %H:%M') if started else '-':17} {fmt_td(age):8} "
              f"{fmt_td(dt.timedelta(seconds=cadence)):8} {'YES' if overdue else 'no':8} {fails:<6} {(note or '')[:60]}")


def init():
    with psycopg.connect(db_url(), autocommit=True) as conn:
        conn.execute(open(os.path.join(HERE, "schema.sql"), encoding="utf-8").read())
    print("schema collect applied")


# ----------------------------------------------------------------------------- cli
def main(argv):
    if not argv:
        sys.exit(__doc__)
    cmd, args = argv[0], argv[1:]
    if cmd == "init":
        init()
    elif cmd == "list":
        list_jobs()
    elif cmd == "tick":
        tick()
    elif cmd == "status":
        status()
    elif cmd == "once":
        if not args:
            sys.exit("usage: run.py once <job> [--trigger due|catch-up|manual]")
        trigger = args[args.index("--trigger") + 1] if "--trigger" in args else "manual"
        sys.exit(run_once(args[0], trigger))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
