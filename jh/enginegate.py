"""Runs that could not start their work (8 Dec 2026).

1. Lost jobs: Easy Apply targets are marked 'sent' when a run starts. On 8 Dec two runs (815, 817) found the Job Hunter
   Chrome not connected, and their 12 jobs (11 outside India) were never tried again. A run that could not work now
   gives its untouched jobs back to the queue.
2. Expired Claude login: every AI lane fails at once ("Failed to authenticate ..."), nothing said so clearly and each
   run used up its targets. Automatic AI lanes now wait 30 min between tries ($0 each); the first run that works clears
   it. Follow-ups, the outbox and the daily report need no AI and go on. Akshay's own clicks still start runs.
"""
import re
import time
from datetime import timedelta

from . import chromegate, db, events

LOGIN_KEY = "engine_login_down_until"
UNSTARTED = "run_unstarted:"
REPAIR_KEY = "requeue_unstarted_v1"
LOGIN_WAIT_S = 30 * 60
QUEUE_DAYS = 2                     # the queue only offers jobs first seen this recently (watch.easy_apply_targets)
LOGIN_RE = re.compile(r"failed to authenticate|login (has )?expired|please run /login|oauth token has expired", re.I)


def login_error(error) -> bool:
    return bool(LOGIN_RE.search(str(error or "")))


def login_down_until(conn, now=None) -> float:
    now = time.time() if now is None else now
    try:
        until = float(chromegate._get(conn, LOGIN_KEY) or 0)
    except (TypeError, ValueError):
        return 0.0
    return until if until > now else 0.0


def mark_login_down(conn, now=None):
    now = time.time() if now is None else now
    first = chromegate._get(conn, LOGIN_KEY) is None
    chromegate._set(conn, LOGIN_KEY, now + LOGIN_WAIT_S)
    began = None
    if not first:                  # an outage that began before this build: date it from its first warning
        r = conn.execute("SELECT MAX(ts) FROM events WHERE message LIKE 'Claude login on this laptop%'").fetchone()
        dt = db.parse_ts(r[0]) if r else None
        began = dt.timestamp() if dt else None
    chromegate.gate_start(conn, now, since=began)
    if first:                      # once per outage, not once per try
        events.emit(conn, None, "watch", "warning", "Claude login on this laptop has expired: no AI lane can run. Open a"
                    " terminal here, run  claude auth login  and sign in. Job Hunter tries again every 30 min"
                    " (follow-ups and the outbox go on)", "error")


def mark_login_ok(conn):
    conn.execute("DELETE FROM app_meta WHERE k=?", (LOGIN_KEY,))
    chromegate.gate_end(conn)


def blocked(conn, now=None) -> str:
    """Why automatic AI lanes wait right now ("" when they may start)."""
    if login_down_until(conn, now):
        return "the Claude login on this laptop has expired (run: claude auth login)"
    if chromegate.down_until(conn, now):
        return "the Job Hunter Chrome is not connected"
    return ""


def needs_action(conn) -> str:
    """25 Dec: what only Akshay can fix, for the daily report. Unlike blocked() this does not depend on the 30/60 min
    retry timers: the keys stay until a run works again (mark_login_ok / chromegate.mark_ok). On 25 Dec the report
    said only "0 applied" while the Claude login had been expired for 7 days."""
    if chromegate._get(conn, LOGIN_KEY) is not None:
        return ("Claude login on the laptop has expired, so no AI lane (Easy Apply, posts, agencies, boards) can run."
                " Open a terminal on the laptop, run  claude auth login  and sign in.")
    if chromegate._get(conn, chromegate.UNTIL_KEY) is not None:
        return ("The Job Hunter Chrome is not connected (Chrome closed, or the Claude extension signed out), so"
                " Easy Apply and the other Chrome lanes wait. Open the Job Hunter Chrome and check the Claude extension"
                " and LinkedIn are signed in.")
    return ""


def mark_unstarted(conn, run_id):
    chromegate._set(conn, UNSTARTED + str(run_id), db.now_iso())


def unstarted(conn, run_id) -> bool:
    return chromegate._get(conn, UNSTARTED + str(run_id)) is not None


def _touched(conn, ext_id) -> bool:
    """The job got a verdict, a contact or a form: never hand it out again."""
    for r in conn.execute("SELECT id, status FROM jobs WHERE url LIKE ?", ("%/jobs/view/" + ext_id + "%",)).fetchall():
        if r["status"] != "qualified" or conn.execute(
                "SELECT 1 FROM contacts WHERE job_id=? UNION SELECT 1 FROM portal_apps WHERE job_id=? LIMIT 1",
                (r["id"], r["id"])).fetchone():
            return True
    return False


def requeue(conn) -> int:
    """Give the untouched jobs of runs that could not work back to the queue. Called by the watcher while no run is
    active, so it can't race the 'sent' mark set right after a start."""
    if chromegate._get(conn, REPAIR_KEY) is None:      # once: the runs that failed before this build
        since = (db.now() - timedelta(days=QUEUE_DAYS)).replace(microsecond=0).isoformat()
        for (rid,) in conn.execute("SELECT id FROM runs WHERE started_at>=?", (since,)).fetchall():
            if chromegate.lane_hit(conn, rid, "easy_apply"):
                mark_unstarted(conn, rid)
        chromegate._set(conn, REPAIR_KEY, db.now_iso())
    n = 0
    for (k,) in conn.execute("SELECT k FROM app_meta WHERE k LIKE ?", (UNSTARTED + "%",)).fetchall():
        rid = k[len(UNSTARTED):]
        for (ext,) in conn.execute("SELECT ext_id FROM watch_seen WHERE status='sent' AND run_id=?", (rid,)).fetchall():
            if _touched(conn, ext):
                continue
            conn.execute("UPDATE watch_seen SET status='queued', updated_at=? WHERE ext_id=?", (db.now_iso(), ext))
            # seen.filter_jobs allows one retry per saved job; the failed run never used it
            conn.execute("UPDATE jobs SET lookup_tries=0 WHERE url LIKE ?", ("%/jobs/view/" + ext + "%",))
            n += 1
        conn.execute("DELETE FROM app_meta WHERE k LIKE 'ea_redo_%' AND v=?", (rid,))
        conn.execute("DELETE FROM app_meta WHERE k=?", (k,))
    if n:
        events.emit(conn, None, "watch", "step", "%d Easy Apply job%s back in the queue: the run that had %s could not"
                    " start its work" % (n, "" if n == 1 else "s", "it" if n == 1 else "them"), "info", {"count": n})
    return n
