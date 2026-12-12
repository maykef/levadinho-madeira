-- Levadinho job runner: one row per run of every scheduled data pull (collect/run.py), in levadinho-db.
-- Applied by `python3 collect/run.py init` (idempotent). Plan: seo_research/plans/1_scheduler.md.
-- No visitor data here.

CREATE SCHEMA IF NOT EXISTS collect;
COMMENT ON SCHEMA collect IS 'Levadinho job runner: declared jobs (from collect/jobs.yaml), one row per run, health view.';

-- The jobs as declared in collect/jobs.yaml, synced by run.py on every tick/list/once (so the health view knows
-- the expected cadence and which jobs are enabled even before their first run).
CREATE TABLE IF NOT EXISTS collect.job (
  name                text PRIMARY KEY,
  schedule            text NOT NULL,          -- cron expression, host local time
  cmd                 text NOT NULL,
  cwd                 text NOT NULL,
  timeout_s           integer NOT NULL,
  retries             smallint NOT NULL DEFAULT 0,
  catch_up            boolean NOT NULL DEFAULT false,
  enabled             boolean NOT NULL DEFAULT false,
  expected_interval_s integer NOT NULL,       -- typical gap between two fires of the schedule
  updated_at          timestamptz NOT NULL DEFAULT now()
);

-- 2026-10-27: cron-aware overdue (the fire two back, set on every sync); the median-gap rule flagged hourly jobs
-- with a night gap (quiet hours) as overdue every morning.
ALTER TABLE collect.job ADD COLUMN IF NOT EXISTS overdue_before timestamptz;
-- when the job first appeared: a new job with no runs is red only once it has missed two fires since then
ALTER TABLE collect.job ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now();

CREATE TABLE IF NOT EXISTS collect.run (
  id          bigserial PRIMARY KEY,
  job         text NOT NULL,
  started_at  timestamptz NOT NULL DEFAULT now(),
  ended_at    timestamptz,
  status      text NOT NULL CHECK (status IN ('running','ok','fail','timeout','skipped')),  -- 'running' only while the job is in progress
  trigger     text NOT NULL DEFAULT 'manual', -- 'due' | 'catch-up' | 'manual'
  attempt     smallint NOT NULL DEFAULT 1,
  exit_code   integer,
  rows        integer,                        -- what the job reported with a final "ROWS n" stdout line, if any
  note        text,                           -- last stdout line, or the error tail on failure
  log_path    text,
  egress_ip   text                            -- what the job reported with an "EGRESS <ip>" stdout line (fare collectors)
);
ALTER TABLE collect.run ADD COLUMN IF NOT EXISTS egress_ip text;
CREATE INDEX IF NOT EXISTS run_job_started_idx ON collect.run (job, started_at DESC);

CREATE OR REPLACE VIEW collect.health AS
SELECT j.name AS job,
       j.enabled,
       l.status                                   AS last_status,
       l.started_at                               AS last_started,
       now() - l.started_at                       AS age,
       o.started_at                               AS last_ok,
       j.expected_interval_s,
       j.enabled AND (CASE WHEN o.started_at IS NULL THEN j.created_at < coalesce(j.overdue_before, '-infinity') ELSE
         CASE WHEN j.overdue_before IS NOT NULL THEN o.started_at < j.overdue_before
              ELSE now() - o.started_at > make_interval(secs => 2 * j.expected_interval_s + j.timeout_s) END END) AS overdue,
       (SELECT count(*) FROM collect.run r
         WHERE r.job = j.name AND r.status IN ('fail','timeout')
           AND r.started_at > coalesce(o.started_at, '-infinity'::timestamptz)) AS consecutive_failures,
       l.note                                     AS last_note,
       l.log_path                                 AS last_log
FROM collect.job j
LEFT JOIN LATERAL (SELECT * FROM collect.run WHERE job = j.name ORDER BY started_at DESC LIMIT 1) l ON true
LEFT JOIN LATERAL (SELECT * FROM collect.run WHERE job = j.name AND status = 'ok' ORDER BY started_at DESC LIMIT 1) o ON true;
