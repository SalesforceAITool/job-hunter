"""Job Hunter Chrome gate (5 Dec 2026).

After a reboot the locked Job Hunter Chrome (engine.chrome_device_id) was not open: engine.chrome_profile_dir was
empty, so app.py opened nothing at boot. Every automatic Chrome lane then started a paid AI run (~$0.25) only to
find "Akshay's Chrome on this laptop is not connected", and the next cycle did the same.

Now:
- a lane that ends with that error marks Chrome as down for 30/60/120 min (strikes remembered 6 h);
- while it is down, the watcher starts no automatic Chrome lane (followups and the outbox need no Chrome and go on;
  Akshay's own clicks still start runs);
- marking it down also tries to open the Job Hunter Chrome profile once (configured folder, or the one Chrome
  profile whose name matches engine.chrome_browser / "Job Hunter"); never any other profile.
"""
import json
import logging
import os
import re
import subprocess
import time
from pathlib import Path

from . import events

log = logging.getLogger("jobhunter.chromegate")

UNTIL_KEY = "chrome_down_until"
STRIKES_KEY = "chrome_down_strikes"
LADDER_MIN = (30, 60, 120)
STRIKE_MEMORY_S = 6 * 3600
# lanes that drive Akshay's Chrome (followups/outbox do not)
CHROME_LANES = frozenset({"easy_apply", "posts", "linkedin_jobs", "jobright", "himalayas", "agencies", "portal",
                          "board_apply", "submit", "li_fast"})
# engine/prompts/common.md: "Akshay's Chrome on this laptop is not connected / not signed in to his LinkedIn"
DOWN_RE = re.compile(r"chrome[^\n]{0,80}\bnot connected|locked chrome[^\n]{0,60}isn.t connected", re.I)


def _get(conn, k):
    r = conn.execute("SELECT v FROM app_meta WHERE k=?", (k,)).fetchone()
    return r[0] if r else None


def _set(conn, k, v):
    conn.execute("INSERT OR REPLACE INTO app_meta (k, v) VALUES (?, ?)", (k, str(v)))


GATED_KEY = "engine_gated_since"   # 9 Dec: when automatic AI lanes stopped (login expired or Chrome down)
QUEUE_DAYS = 2                      # watch.fresh_queue offers jobs first seen this recently
MAX_SHIFT_S = 7 * 86400


def gate_start(conn, now=None, since=None):
    """Remember when the outage began (the first time only)."""
    if _get(conn, GATED_KEY) is None:
        now = time.time() if now is None else now
        _set(conn, GATED_KEY, min(now, since) if since else now)


def gate_end(conn, now=None) -> int:
    """The engine works again: the Easy Apply queue gets back the time it was stopped, so jobs found before or during
    the outage are not dropped by the 2-day freshness window unseen (9 Dec: the login was down for more than a day
    and ~20 requeued jobs, most outside India, would have expired untried). -> rows moved."""
    raw = _get(conn, GATED_KEY)
    if raw is None:
        return 0
    conn.execute("DELETE FROM app_meta WHERE k=?", (GATED_KEY,))
    from datetime import datetime, timedelta, timezone
    from . import db
    now = time.time() if now is None else now
    try:
        since = float(raw)
    except (TypeError, ValueError):
        return 0
    shift = min(max(0.0, now - since), MAX_SHIFT_S)
    if shift < 60:
        return 0
    floor = datetime.fromtimestamp(since, timezone.utc) - timedelta(days=QUEUE_DAYS)
    n = 0
    for ext, first in conn.execute("SELECT ext_id, first_seen FROM watch_seen WHERE status='queued'").fetchall():
        dt = db.parse_ts(first)
        if not dt or dt < floor:
            continue
        new = (dt + timedelta(seconds=shift)).astimezone(dt.tzinfo).replace(microsecond=0).isoformat()
        conn.execute("UPDATE watch_seen SET first_seen=? WHERE ext_id=?", (new, ext))
        n += 1
    if n:
        events.emit(conn, None, "watch", "step", "Easy Apply queue: %d job%s kept fresh for the %.0f h automatic runs"
                    " were stopped" % (n, "" if n == 1 else "s", shift / 3600), "info", {"count": n})
    return n


def down_until(conn, now=None) -> float:
    """Epoch seconds until which automatic Chrome lanes wait (0 when Chrome is not known to be down)."""
    now = time.time() if now is None else now
    try:
        until = float(_get(conn, UNTIL_KEY) or 0)
    except (TypeError, ValueError):
        return 0.0
    return until if until > now else 0.0


def lane_hit(conn, run_id, lane) -> bool:
    """True when this run's lane logged that the locked Chrome is not connected."""
    for (msg,) in conn.execute("SELECT message FROM events WHERE run_id=? AND lane=? AND level='error'",
                               (run_id, lane)):
        if DOWN_RE.search(msg or ""):
            return True
    return False


def lane_used_chrome(conn, run_id, lane) -> bool:
    """True when the lane really opened a page. 7 Dec: run 802 (board_apply) ended 'done' without touching Chrome and
    reset the wait to 30 min while Chrome was still down."""
    return conn.execute("SELECT 1 FROM events WHERE run_id=? AND lane=? AND type='tool' AND (data_json LIKE"
                        " '{\"tool\": \"mcp__claude-in-chrome__navigate\"%' OR data_json LIKE"
                        " '{\"tool\": \"mcp__claude-in-chrome__browser_batch\"%') LIMIT 1", (run_id, lane)).fetchone() is not None


def mark_down(conn, cfg=None, now=None, opener=None) -> float:
    """Pause automatic Chrome lanes on the ladder and try once to open the Job Hunter Chrome. Returns the until."""
    now = time.time() if now is None else now
    try:
        st = json.loads(_get(conn, STRIKES_KEY) or "{}")
    except ValueError:
        st = {}
    strikes = int(st.get("n") or 0) if now - float(st.get("at") or 0) < STRIKE_MEMORY_S else 0
    mins = LADDER_MIN[min(strikes, len(LADDER_MIN) - 1)]
    until = now + mins * 60
    _set(conn, UNTIL_KEY, until)
    gate_start(conn, now)
    _set(conn, STRIKES_KEY, json.dumps({"n": strikes + 1, "at": now}))
    opened = (opener or open_profile)(cfg or {})
    how = ("opened the Job Hunter Chrome profile (%s) — check the Claude extension and LinkedIn are signed in" % opened
           if opened else "open the Job Hunter Chrome yourself (or set its profile folder, engine.chrome_profile_dir)")
    events.emit(conn, None, "watch", "warning",
                "Job Hunter Chrome is not connected: automatic Chrome lanes wait %d min (follow-ups and the outbox go on); %s"
                % (mins, how), "warn", {"until": until, "strikes": strikes + 1, "profile": opened or None})
    return until


def mark_ok(conn):
    """A Chrome lane ran without the not-connected error: forget the strikes."""
    if _get(conn, STRIKES_KEY) or _get(conn, UNTIL_KEY):
        conn.execute("DELETE FROM app_meta WHERE k IN (?, ?)", (STRIKES_KEY, UNTIL_KEY))
    gate_end(conn)


def _local_state_path():
    base = os.environ.get("LOCALAPPDATA")
    return Path(base) / "Google" / "Chrome" / "User Data" / "Local State" if base else None


def find_profile_dir(cfg, local_state=None):
    """(folder, explicit): the configured engine.chrome_profile_dir, else the single Chrome profile whose name is
    engine.chrome_browser or contains "job hunter". Nothing when it is not exactly one."""
    eng = (cfg or {}).get("engine") or {}
    prof = str(eng.get("chrome_profile_dir") or "").strip()
    if prof:
        return prof, True
    path = Path(local_state) if local_state else _local_state_path()
    try:
        cache = (json.loads(path.read_text(encoding="utf-8")).get("profile") or {}).get("info_cache") or {}
    except (OSError, ValueError, AttributeError, TypeError):
        return "", False
    want = str(eng.get("chrome_browser") or "").strip().lower()
    hits = [d for d, v in cache.items() if isinstance(v, dict)
            and ((want and str(v.get("name") or "").strip().lower() == want)
                 or "job hunter" in str(v.get("name") or "").lower())]
    return (hits[0], False) if len(hits) == 1 else ("", False)


def _chrome_exe():
    for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", ""),
                 os.environ.get("LOCALAPPDATA", "")):
        exe = os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")
        if base and os.path.isfile(exe):
            return exe
    return ""


def open_profile(cfg, popen=None, local_state=None):
    """Open the Job Hunter Chrome profile only (Windows). Returns the profile folder opened, or ""."""
    if os.name != "nt" and popen is None:
        return ""
    prof, explicit = find_profile_dir(cfg, local_state)
    if not prof:
        return ""
    exe = _chrome_exe() if popen is None else "chrome.exe"
    if not exe:
        log.warning("Chrome not found: Job Hunter Chrome not opened")
        return ""
    argv = [exe, "--profile-directory=" + prof]
    if explicit:
        argv.append("https://www.linkedin.com/feed/")     # a profile found by name only gets a plain window
    try:
        (popen or subprocess.Popen)(argv, close_fds=True)
        log.info("opened the Job Hunter Chrome (%s)", prof)
        return prof
    except OSError as e:
        log.warning("could not open the Job Hunter Chrome: %s", e)
        return ""
