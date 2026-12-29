"""Watch mode + run dispatcher.

While the app is open:
  * every `watch.interval_min` (default 10) it reads LinkedIn's PUBLIC job list (no login, no AI, one small
    request per region: Salesforce, Remote, Easy Apply, posted in the last hour), keeps the jobs it has never
    seen whose title is a Salesforce role, and queues them;
  * when no run is going it starts a run of the easy_apply lane for exactly those jobs (they get prefilled,
    questions go to the Questions tab, finished forms are marked ready);
  * every `watch.posts_interval_min` (default 30) it starts a short LinkedIn-posts pass;
  * applications Akshay approved with "Submit selected" are handed to the submit lane as soon as nothing
    else is running — approvals always go first.
Nothing here clicks anything: it only decides WHEN to start runs.
"""
import gzip
import html as htmllib
import json
import logging
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import timedelta

from . import actions, config, db, dedupe, events, runner

log = logging.getLogger("jobhunter.watch")

GEO = {"us": "103644278", "india": "102713980", "world": "92000000"}
REGION_SOURCE = {"us": "linkedin_us", "india": "linkedin_india", "world": "linkedin_world"}
REGION_RANK = {"us": 0, "world": 1, "india": 2}       # 27 Nov: work for clients outside India first
GUEST_URL = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/129.0.0.0 Safari/537.36")
TICK_S = 15
MAX_TARGETS = 10
BOARD_RETRY_S = 900        # an unchanged Job board queue is retried at most every 15 min

TITLE_OK = re.compile(r"salesforce|sfdc|\bapex\b|\blwc\b|\bcpq\b|omnistudio|omni studio|vlocity|agentforce|"
                      r"pardot|marketing cloud|service cloud|sales cloud|experience cloud|data cloud|health cloud|"
                      r"field service lightning|\bfsl\b|copado|mulesoft", re.I)
TITLE_BAD = re.compile(r"account executive|sales executive|sales (manager|director|representative|rep)\b|"
                       r"\b(sdr|bdr)\b|business development|account manager|customer success|recruiter|talent acq|"
                       r"sales development|inside sales|marketing manager|\bintern(ship)?\b", re.I)


# --------------------------------------------------------------------------- LinkedIn guest page

def search_url(region: str, window_s: int = 3600, keywords: str = "salesforce", start: int = 0) -> str:
    q = {"keywords": keywords, "geoId": GEO[region], "f_WT": "2", "f_AL": "true",
         "f_TPR": "r%d" % int(window_s), "sortBy": "DD", "start": str(int(start))}
    return GUEST_URL + "?" + urllib.parse.urlencode(q)


def gunzip_limited(raw: bytes, limit: int) -> bytes:
    """gzip body -> at most `limit` bytes. A plain gzip.decompress() expands a few MB of zeros into gigabytes
    (decompression bomb) and takes the whole app down; anything past the limit is cut (and fails to parse)."""
    import zlib
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    return d.decompress(raw, limit)


def fetch(url: str, timeout: float = 20.0):
    """(http_status, text). Network problems -> (0, error text)."""
    import os
    if os.environ.get("JOBHUNTER_OFFLINE") == "1":     # tests: never touch the network (same as himalayas.fetch_json)
        return 0, "offline mode"
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(3_000_000)
            if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
                raw = gunzip_limited(raw, 6_000_000)
            return r.status, raw.decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:  # DNS, timeout, proxy, TLS
        return 0, "%s: %s" % (type(e).__name__, e)


_URN = re.compile(r"urn:li:jobPosting:(\d{6,15})\b")
_HREF_VIEW = re.compile(r"href=\"[^\"]*?/jobs/view/(?:[^\"/?]*?-)?(\d{6,15})(?=[/?\"#])", re.I)
MAX_CARD = 20000          # bytes of markup looked at per card (keeps the regexes linear on odd pages)


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]{0,2000}>", " ", fragment or ""))).strip()


def _cls(chunk: str, cls: str) -> str:
    """Text of the first element whose class list contains exactly `cls` (not `cls-hidden` etc.)."""
    m = re.search(r"<(\w{1,10})[^>]{0,800}?class=\"(?:[^\"]{0,400}\s)?%s(?:\s[^\"]{0,400})?\"[^>]{0,800}>(.{0,6000}?)</\1>"
                  % re.escape(cls), chunk, re.S | re.I)
    return _text(m.group(2)) if m else ""


def _cards(text: str):
    """One chunk per job card. Split on <li>; a piece with no job id (a nested <li> inside a card) is glued
    back onto the card before it, so its company/location aren't lost."""
    pieces = re.split(r"<li[\s>]", text, flags=re.I)[1:]
    cards = []
    for pc in pieces:
        if _URN.search(pc[:MAX_CARD]) or _HREF_VIEW.search(pc[:MAX_CARD]) or not cards:
            cards.append(pc[:MAX_CARD])
        else:
            cards[-1] = (cards[-1] + "<li " + pc)[:MAX_CARD]
    return cards


def parse_guest_html(text: str) -> list:
    """Job cards from LinkedIn's public job list HTML: [{ext_id, title, company, location, url, listed, ago}]."""
    out, seen = [], set()
    for chunk in _cards((text or "")[:5_000_000]):
        m = _URN.search(chunk) or _HREF_VIEW.search(chunk)
        if not m:
            continue
        ext = m.group(1)
        if ext in seen:
            continue
        title = _cls(chunk, "base-search-card__title") or _cls(chunk, "sr-only")
        if not title:
            continue
        seen.add(ext)
        company = _cls(chunk, "base-search-card__subtitle")
        location = _cls(chunk, "job-search-card__location")
        t = re.search(r"<time[^>]{0,400}?datetime=\"([^\"]{0,40})\"[^>]{0,400}>(.{0,200}?)</time>", chunk, re.S | re.I)
        out.append({"ext_id": ext, "title": title[:200], "company": company[:150], "location": location[:150],
                    "url": "https://www.linkedin.com/jobs/view/%s/" % ext,
                    "listed": t.group(1) if t else "", "ago": _text(t.group(2)) if t else ""})
    return out


def title_ok(title: str) -> bool:
    return bool(TITLE_OK.search(title or "")) and not TITLE_BAD.search(title or "")


# 30 Nov: the public Easy Apply list queued 29 jobs since 29 Nov and the AI skipped every one; half of them on the
# title alone (architect, product/project manager, VP/head of, analyst, administrator, consultant without "developer",
# "Onsite"/"Hybrid" in the title). Only for that no-AI queue: other callers keep title_ok (their screening is separate).
EA_DEV = re.compile(r"develop(er|ers)\b|engineer|\bdev\b|programmer|technical lead|tech lead", re.I)
EA_BAD = re.compile(r"architect|product (manager|owner)|project manager|program manager|development manager|"
                    r"vice president|\bvp\b|head of|director|business analyst|administrator|\badmin\b|"
                    r"on-?site|hybrid", re.I)


# 29 Dec: "Senior Salesforce Engineer(w2 only)", "Salesforce Developer-W2 Position" and "Senior Salesforce Developer
# (14+years)" passed this free filter and would each cost an AI run. W2 is US-only employment (Akshay works from India);
# a title that also offers C2C/1099 stays. Years: the lower bound of a range, as screen.years_required does.
EA_W2 = re.compile(r"\bw-?2\b", re.I)
EA_W2_OK = re.compile(r"\bc2c\b|corp[\s-]*to[\s-]*corp|\b1099\b", re.I)
EA_YRS = re.compile(r"(\d{1,2})\s*\+?\s*(?:(?:-|\u2013|to)\s*\d{1,2}\s*\+?\s*)?(?:years?|yrs?)\b", re.I)


def _max_years():
    try:
        return min(30, max(1, int(config.load().get("max_years_required", 7) or 7)))
    except Exception:
        return 7


def ea_title_reason(title: str, region: str = "") -> str:
    """Why the no-AI Easy Apply queue ignores this title ('' = keep)."""
    t = title or ""
    if region != "india" and EA_W2.search(t) and not EA_W2_OK.search(t):
        return "W2 only (US employment)"
    m = EA_YRS.search(t)
    if m and int(m.group(1)) > _max_years():
        return "title asks %s+ years" % m.group(1)
    return ""


def ea_title_ok(title: str, region: str = "") -> bool:
    t = title or ""
    return title_ok(t) and bool(EA_DEV.search(t)) and not EA_BAD.search(t) and not ea_title_reason(t, region)


# --------------------------------------------------------------------------- seen store

def record_cards(conn, region: str, cards: list) -> list:
    """Store cards in watch_seen; return the newly queued ones (never seen, Salesforce title, not applied)."""
    now = db.now_iso()
    new = []
    for c in cards:
        if conn.execute("SELECT 1 FROM watch_seen WHERE ext_id=?", (c["ext_id"],)).fetchone():
            continue
        status, reason = "queued", None
        if not title_ok(c["title"]):
            status, reason = "ignored", "not a Salesforce technical title"
        elif ea_title_reason(c["title"], region):
            status, reason = "ignored", ea_title_reason(c["title"], region)
        elif not ea_title_ok(c["title"], region):
            status, reason = "ignored", "not a developer title (architect/manager/analyst/admin/onsite)"
        elif known_job(conn, c["ext_id"]):
            status, reason = "known", "already in Job Hunter"
        elif c["company"] and dedupe.job_contacted(conn, c["company"], c["title"]):
            status, reason = "known", "already applied/contacted"
        conn.execute("INSERT OR IGNORE INTO watch_seen (ext_id, title, company, location, region, url, listed, status,"
                     " reason, first_seen, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (c["ext_id"], c["title"], c["company"], c["location"], region, c["url"], c["listed"], status,
                      reason, now, now))
        if status == "queued":
            new.append(dict(c, region=region))
    return new


def known_job(conn, ext_id: str) -> bool:
    """True if a saved job's URL points at this LinkedIn job id (/jobs/view/<id> or /jobs/view/<slug>-<id>)."""
    rx = re.compile(r"/jobs/view/(?:[^/?#\s]*-)?%s(?:[/?#]|$)" % re.escape(ext_id))
    for r in conn.execute("SELECT url, apply_url FROM jobs WHERE url LIKE ? OR apply_url LIKE ?",
                          ("%" + ext_id + "%",) * 2):
        if rx.search(r["url"] or "") or rx.search(r["apply_url"] or ""):
            return True
    return False


def queued(conn, limit=MAX_TARGETS, since="", newest=False) -> list:
    order = "first_seen DESC, ext_id" if newest else "first_seen, ext_id"
    return [dict(r) for r in conn.execute(
        "SELECT * FROM watch_seen WHERE status='queued' AND COALESCE(first_seen,'')>=? ORDER BY " + order + " LIMIT ?",
        (since, limit))]


def fresh_queue(conn, room) -> list:
    """Queued Easy Apply jobs first seen in the last 2 days, outside India first (27 Nov), newest first within a region.
    29 Dec: oldest-first with LIMIT 50 meant that after an outage (75 queued) the first runs took week-old cards and the
    25 newest were not even looked at; Akshay wants to be among the first applicants, so the freshest cards go first."""
    cutoff = (db.now() - timedelta(days=2)).replace(microsecond=0).isoformat()
    rows = [q for q in queued(conn, limit=50, since=cutoff, newest=True)
            if not ea_title_reason(q.get("title"), q.get("region") or "")]   # cards queued before the 29 Dec filter
    return sorted(rows, key=lambda q: REGION_RANK.get(q.get("region"), 5))[:max(0, room)]


PROBE_WAIT_S = 2 * 3600          # public list unreadable for less than this since the last good check -> just wait
EMAIL_BLOCK = re.compile(r"^\s*email:\s*add\s+([^\s@]{1,64}@[^\s)(,;]{1,120})", re.I)
REDO_DAYS = 7


def email_blocked(conn, email, limit=MAX_TARGETS) -> list:
    """Easy Apply forms that stopped only because LinkedIn did not offer the email the app asked for (fixed 11 Nov:
    the application email now comes from Settings). Each one goes back to the Easy Apply lane ONCE (app_meta
    ea_redo_<portal id>), and only if Settings now holds a different email than the one it stopped on."""
    since = (db.now() - timedelta(days=REDO_DAYS)).replace(microsecond=0).isoformat()
    out = []
    rows = conn.execute("SELECT p.id, p.job_id, p.apply_url, p.questions_json, j.company, j.role, j.location, j.url"
                        " FROM portal_apps p JOIN jobs j ON j.id=p.job_id WHERE p.ats='linkedin_easy_apply'"
                        " AND p.status='needs_input' AND COALESCE(p.ready,0)=0 AND p.approved_at IS NULL"
                        " AND p.updated_at>=? ORDER BY p.id", (since,)).fetchall()
    for r in rows:
        try:
            qs = json.loads(r["questions_json"] or "[]")
        except ValueError:
            continue
        stuck = [m.group(1).lower().rstrip(".") for q in (qs if isinstance(qs, list) else []) if isinstance(q, str)
                 for m in [EMAIL_BLOCK.search(q)] if m]
        if not stuck or (email or "").strip().lower() in stuck:
            continue
        if conn.execute("SELECT 1 FROM app_meta WHERE k=?", ("ea_redo_%d" % r["id"],)).fetchone():
            continue
        ext = runner._ext_id(r["apply_url"]) or runner._ext_id(r["url"])
        if not ext:
            continue
        out.append({"job_id": r["job_id"], "portal_id": r["id"], "company": r["company"], "role": r["role"],
                    "location": r["location"], "url": "https://www.linkedin.com/jobs/view/%s/" % ext})
        if len(out) >= limit:
            break
    return out


def recent(conn, limit=12) -> list:
    return [dict(r) for r in conn.execute(
        "SELECT ext_id, title, company, location, region, url, status, reason, first_seen, run_id FROM watch_seen"
        " WHERE status<>'ignored' ORDER BY first_seen DESC LIMIT ?", (limit,))]


def found_today(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM watch_seen WHERE status NOT IN ('ignored') AND substr(first_seen,1,10)=?",
                        (db.today_ist().isoformat(),)).fetchone()[0]


# --------------------------------------------------------------------------- dispatcher

def li_fast_today(conn) -> int:
    """Easy Apply forms worked today (filled or submitted) — the LinkedIn Fast Apply daily cap counts these."""
    day = db.now_iso()[:10]
    return conn.execute("SELECT COUNT(*) FROM portal_apps WHERE ats='linkedin_easy_apply' AND substr(created_at,1,10)=?",
                        (day,)).fetchone()[0]


def agency_emails_today(conn) -> int:
    """Agency pitches written today (sent or waiting in the outbox) - the agencies daily cap counts these."""
    day = db.now_iso()[:10]
    return conn.execute("SELECT COUNT(*) FROM emails e JOIN jobs j ON j.id=e.job_id WHERE j.source='agency' AND"
                        " e.kind='initial' AND e.status IN ('sent','sending','bounced') AND substr(e.sent_at,1,10)=?",
                        (day,)).fetchone()[0]


POSTS_BACKOFF_MAX = 4                      # at most 4x posts_interval_min (2 h at the default 30)


def posts_empty_streak(conn, look=8) -> int:
    """How many of the latest posts runs in a row ended with no contact (15 Dec 2026).

    13 posts runs in a row (14 Dec 21:11 to 15 Dec 10:44) found nobody, about $6.5, with a flat 30-min interval."""
    streak = 0
    try:
        rows = conn.execute("SELECT stats_json FROM runs WHERE stats_json LIKE '%\"posts\"%' AND status!='running'"
                            " ORDER BY id DESC LIMIT 40").fetchall()
    except Exception:
        return 0
    for (raw,) in rows:
        try:
            ln = (json.loads(raw or "{}").get("lanes") or {}).get("posts") or {}
        except ValueError:
            continue
        if ln.get("status") in (None, "skipped"):
            continue
        if int((ln.get("counts") or {}).get("contacts") or 0) > 0:
            break
        streak += 1
        if streak >= look:
            break
    return streak


def posts_interval_s(conn, base_min) -> float:
    """posts_interval_min, doubled after the 3rd empty posts run in a row (30, 60, 120 min); a contact resets it."""
    streak = posts_empty_streak(conn)
    return 60 * float(base_min or 30) * min(POSTS_BACKOFF_MAX, 2 ** max(0, streak - 2))


def over_budget(conn, lane=None) -> bool:
    from . import runner as _r
    return _r.over_budget(conn, None, lane)


class Watcher:
    """One per server. `tick()` is the whole brain; the thread just calls it every TICK_S seconds."""

    def __init__(self, db_path=None, fetcher=None, start_run=None, sleep=time.sleep, jobboard=None, probe_fetch=None):
        self.db_path = db_path
        # Fast Apply's no-AI check of the public Easy Apply list (allowed in account-safety mode: logged-out pages)
        self.probe_fetch = probe_fetch
        injected = fetcher is not None          # tests inject a fetcher; the real app passes none
        self.injected = injected
        if fetcher is None:
            from . import ligate
            fetcher = ligate.get        # shared LinkedIn spacing + rate-limit pause
        self.fetch = fetcher
        self.start_run = start_run or runner.start_run
        self.sleep = sleep
        self.stop = threading.Event()
        self.thread = None
        self.lock = threading.Lock()
        self.state = {"last_poll": None, "next_poll": 0.0, "next_posts": 0.0, "last_error": None,
                      "backoff": 0, "last_found": 0, "polls": 0,
                      # tests inject a fetcher and never want the background Job board refresh / autopilot
                      "no_jobboard": not (jobboard if jobboard is not None else not injected),
                      "next_followups": time.time() + 60, "next_li": time.time() + 300,
                      "next_li_fast": time.time() + 120,
                      # Akshay, 10 Nov (token saving): after an AI cycle FINISHES, wait li_fast.gap_after_min before
                      # the next AI run (Fast Apply / Job board); replies + approvals are free and not held back
                      "next_ai": 0.0, "ai_active": False,
                      # Akshay, 11 Nov (token saving): last no-AI check of LinkedIn's public Easy Apply list
                      "probe": None, "probe_ok_at": 0.0, "quiet_said": False}

    # ---- config
    def cfg(self) -> dict:
        return config.load().get("watch") or dict(config.DEFAULTS["watch"])

    def set(self, patch: dict) -> dict:
        cfg = config.load()
        if isinstance(patch, dict) and "autopilot" in patch:
            on = bool(patch.get("autopilot"))
            ap = dict(cfg.get("autopilot") or {}, on=on)
            upd = {"autopilot": ap}
            if not on:
                upd["watch"] = dict(cfg.get("watch") or {}, on=False)   # off means everything automatic stops
            cfg = config.apply_update(cfg, upd)
            config.save(cfg)
            with self.lock:
                if on:
                    self.state.update(next_poll=0.0, next_followups=time.time() + 30, backoff=0, last_error=None)
            conn = db.connect(self.db_path)
            try:
                events.emit(conn, None, "watch", "step", "Autopilot %s" % ("on: new jobs, replies and follow-ups are"
                            " handled by themselves while the app is open" if on else "off"), "info")
            finally:
                conn.close()
            patch = {k: v for k, v in patch.items() if k != "autopilot"}
            if not patch:
                return self.status()
        cur = dict(cfg.get("watch") or {})
        for k in ("on", "interval_min", "regions", "posts", "posts_interval_min"):
            if k in (patch or {}):
                cur[k] = patch[k]
        new = config.apply_update(cfg, {"watch": cur})
        was_on = bool((cfg.get("watch") or {}).get("on"))
        config.save(new)
        if new["watch"]["on"] and not was_on:
            with self.lock:
                self.state.update(next_poll=0.0, next_posts=time.time() + 60, backoff=0, last_error=None)
            conn = db.connect(self.db_path)
            try:
                events.emit(conn, None, "watch", "step", "Watch mode on: checking LinkedIn every %d min (%s)%s"
                            % (new["watch"]["interval_min"], ", ".join(r.upper() if r == "us" else r.title()
                                                                        for r in new["watch"]["regions"]),
                               "; posts every %d min" % new["watch"]["posts_interval_min"] if new["watch"]["posts"]
                               else ""), "info")
            finally:
                conn.close()
        elif was_on and not new["watch"]["on"]:
            conn = db.connect(self.db_path)
            try:
                events.emit(conn, None, "watch", "step", "Watch mode off", "info")
            finally:
                conn.close()
        return self.status()

    def status(self) -> dict:
        w = self.cfg()
        conn = db.connect(self.db_path)
        try:
            q = conn.execute("SELECT COUNT(*) FROM watch_seen WHERE status='queued'").fetchone()[0]
            out = dict(w, queued=q, found_today=found_today(conn), recent=recent(conn),
                       pending_submit=actions.pending_approvals(conn))
        finally:
            conn.close()
        with self.lock:
            st = dict(self.state)
        now = time.time()
        ap = self.autopilot() if not self.state.get("no_jobboard") else {}
        on = bool(w.get("on") or ap.get("on"))
        out.update(last_poll=st["last_poll"], last_error=st["last_error"], backoff_min=st["backoff"],
                   next_poll_in_s=max(0, int(st["next_poll"] - now)) if on else None,
                   next_posts_in_s=max(0, int(st["next_posts"] - now)) if on and w.get("posts") else None)
        out["linkedin_safe"] = self.linkedin_safe()
        lf = config.load().get("li_fast") or {}
        out["li_fast"] = bool(lf.get("on"))
        out["li_fast_every_min"] = int(lf.get("every_min") or 30)
        out["next_li_fast_in_s"] = max(0, int(st.get("next_li_fast", 0) - now)) if lf.get("on") else None
        out["li_probe"] = st.get("probe")          # last no-AI check of LinkedIn's public Easy Apply list
        if out["linkedin_safe"]:
            on = False                         # no LinkedIn polling in safe mode
            out.update(next_poll_in_s=None, next_posts_in_s=None)
        out["watch_on"] = bool(w.get("on"))
        out["on"] = on
        out["autopilot"] = bool(ap.get("on"))
        if ap.get("on"):
            conn = db.connect(self.db_path)
            try:
                spent = runner.spent_today(conn)
            finally:
                conn.close()
            budget = float((config.load().get("budget") or {}).get("daily_usd") or 0)
            out.update(next_followups_in_s=max(0, int(st["next_followups"] - now)),
                       next_li_in_s=max(0, int(st["next_li"] - now)), spent_today=spent, budget_usd=budget,
                       over_budget=bool(budget) and spent >= budget)
        return out

    # ---- thread
    def start(self):
        if self.thread and self.thread.is_alive():
            return
        try:                                      # 9 Dec: lock Job Hunter to the laptop it first starts on (the Dell)
            from . import hostlock
            hostlock.claim()
        except Exception as e:
            log.warning("host lock: %s", e)
        try:                                      # 15 Dec: Akshay's new resume (FSL v2) for every application
            from . import resume
            resume.adopt_fixed()
        except Exception as e:
            log.warning("resume: %s", e)
        self.thread = threading.Thread(target=self._loop, name="jh-watch", daemon=True)
        self.thread.start()

    def shutdown(self):
        self.stop.set()

    def _loop(self):
        n = 0
        while not self.stop.wait(TICK_S):
            n += 1
            if not self.host_ok():
                continue
            if n % 240 == 0:
                try:
                    self.resume_tick()
                except Exception as e:
                    log.warning("resume check failed: %s", e)
            if n % 4 == 0:
                try:
                    self.doctor_tick()
                except Exception as e:
                    log.exception("self-check failed to start: %s", e)
            try:
                self.tick()
            except Exception as e:   # never let the dispatcher die
                log.exception("watch tick failed: %s", e)
            try:
                self.outbox_tick()
            except Exception as e:
                log.exception("outbox failed: %s", e)
            try:
                self.report_tick()
            except Exception as e:
                log.exception("daily report failed: %s", e)
            if n % 4 == 0:
                try:
                    self.update_tick()
                except Exception as e:
                    log.exception("self-update check failed: %s", e)

    def host_ok(self, now=None):
        """9 Dec (jh/hostlock.py): only the run_host laptop runs lanes, sends mail and the report by itself."""
        from . import hostlock
        ok, why = hostlock.check()
        if ok:
            return True
        now = time.time() if now is None else now
        if "host_warned" not in self.state or now - self.state["host_warned"] >= 3600:
            self.state["host_warned"] = now
            log.warning(why)
            conn = db.connect(self.db_path)
            try:
                events.emit(conn, None, "watch", "warning", why, "warn")
            finally:
                conn.close()
        return False

    def resume_tick(self):
        """15 Dec: pick up the new resume from Downloads (also a newer copy saved later) without a restart."""
        from . import resume
        return resume.adopt_fixed()

    def doctor_tick(self):
        """9 Dec (jh/doctor.py): once a day, when no run is going, Claude checks and fixes Job Hunter on this laptop."""
        from . import doctor
        if self.state.get("no_jobboard") or runner.is_running() or doctor.active():
            return False
        conn = db.connect(self.db_path)
        try:
            if not doctor.due(conn):
                return False
        finally:
            conn.close()
        return doctor.start_background(self.db_path)

    def outbox_tick(self):
        """27 Nov: send at most one queued email / nudge (jh/outbox.py), spaced out over the Gmail accounts."""
        from . import outbox
        cfg = config.load()
        if self.state.get("no_jobboard") or not outbox.queue_mode(cfg):
            return None
        conn = db.connect(self.db_path)
        try:
            return outbox.tick(conn, cfg)
        finally:
            conn.close()

    def update_tick(self):
        """27 Nov: a new build on disk + nothing running -> restart into it (jh/selfupdate.py)."""
        from . import selfupdate
        from . import doctor
        if self.state.get("no_jobboard") or runner.is_running() or doctor.active():
            return None
        pulled = selfupdate.git_pull_tick(self.state)       # 9 Dec: fixes pushed to GitHub reach the laptop by themselves
        if self.state.get("git_pull_last"):                  # 10 Dec: the report shows whether pulling works
            conn = db.connect(self.db_path)
            try:
                conn.execute("INSERT OR REPLACE INTO app_meta (k, v) VALUES ('git_pull_last', ?)",
                             (self.state["git_pull_last"][:300],))
            finally:
                conn.close()
        if pulled:
            conn = db.connect(self.db_path)
            try:
                events.emit(conn, None, "watch", "step", "Downloaded the latest Job Hunter code from GitHub (%s)" % pulled, "info")
            finally:
                conn.close()
        new = selfupdate.pending()
        if not new or self.state.get("update_failed") == new:
            return None
        conn = db.connect(self.db_path)
        try:
            events.emit(conn, None, "watch", "step", "New Job Hunter build %s found - restarting to load it" % new, "info")
        finally:
            conn.close()
        ok, why = selfupdate.restart()
        if not ok:
            self.state["update_failed"] = new
            log.error("self-update: %s", why)
            conn = db.connect(self.db_path)
            try:
                events.emit(conn, None, "watch", "warning", "Not restarting: %s" % why, "error")
            finally:
                conn.close()
        return ok

    def report_tick(self):
        """Akshay, 11 Nov: the daily report email (jh/report.py) when it is due."""
        from . import report
        conn = db.connect(self.db_path)
        try:
            return report.tick(conn)
        finally:
            conn.close()

    # ---- the brain
    def ai_gap_s(self):
        return 60 * int((config.load().get("li_fast") or {}).get("gap_after_min") or 0)

    def tick(self, now=None):
        now = time.time() if now is None else now
        from . import doctor
        if doctor.active():
            return None                             # 9 Dec: no run starts while the self-check may change the code
        if self.state.get("ai_active") and not runner.is_running():
            self.state["ai_active"] = False                     # the AI cycle just finished: start the quiet gap
            self.state["next_ai"] = now + self.ai_gap_s()
        w = self.cfg()
        conn = db.connect(self.db_path)
        try:
            if not runner.is_running():
                try:
                    from . import enginegate
                    enginegate.requeue(conn)
                except Exception as e:
                    log.warning("requeue: %s", e)
            # 1. Akshay's approvals first (auto_submit: every ready form counts as approved)
            if not runner.is_running() and config.load().get("auto_submit"):
                actions.auto_approve_ready(conn)
            if not runner.is_running() and actions.pending_approvals(conn):
                started = self._start(conn, "submit", lanes=["submit"])
                if started:                       # None while Chrome is down: follow-ups below still go
                    return started
            focus = bool(config.load().get("focus_linkedin"))
            if focus:
                # LinkedIn posts + Easy Apply every few minutes; since 27 Nov also replies/follow-ups and agency
                # pitches by themselves (Akshay: "agency apne aap, follow up ... I won't do anything")
                if runner.is_running():
                    return None
                started = self.li_fast_tick(conn, now)
                return started or self.auto_lanes_tick(conn, now)
            # 2. Job board: refresh in the background when due (plain HTTP); auto-fill picks after each refresh
            self.jobboard_tick(conn)
            ap = self.autopilot()
            if self.linkedin_safe():
                # account safety: nothing automatic on LinkedIn (no public-page polling, no LinkedIn runs); Autopilot
                # still checks replies, follows up and works the Job board (company portals, remote boards)
                if ap.get("on") and not runner.is_running():
                    if now >= self.state["next_followups"]:
                        self.state["next_followups"] = now + 60 * int(ap.get("followups_min") or 15)
                        return self._start(conn, "followups", lanes=["followups"])
                if not runner.is_running():
                    started = self.li_fast_tick(conn, now)      # his standing instruction: new LinkedIn jobs at once
                    if started:
                        return started
                if ap.get("on") and not runner.is_running():
                    if not over_budget(conn):
                        return self._start_board(conn)
                    return None
                return self._start_board(conn) if not ap.get("on") or not over_budget(conn) else None
            if ap.get("on") and not w.get("on"):
                w = dict(w, on=True, regions=ap.get("regions") or ["india", "world"])   # autopilot = watch mode on
            if not w.get("on"):
                return self._start_board(conn)
            # 3. poll LinkedIn's public list
            with self.lock:
                due = now >= self.state["next_poll"]
            if due:
                self.poll(conn, w, now)
            # 4. start work when idle: watch-mode Easy Apply jobs, then Job board applications, then posts
            if runner.is_running():
                return None
            q = queued(conn)
            if q:
                return self._start(conn, "easy_apply", lanes=["easy_apply"], targets=q)
            # replies are time-critical and cost nothing (IMAP): check them often
            if ap.get("on") and now >= self.state["next_followups"]:
                self.state["next_followups"] = now + 60 * int(ap.get("followups_min") or 15)
                return self._start(conn, "followups", lanes=["followups"])
            if ap.get("on") and over_budget(conn):
                return None                       # AI budget for today used up: only free checks until tomorrow
            started = self._start_board(conn)
            if started:
                return started
            with self.lock:
                posts_due = w.get("posts") and now >= self.state["next_posts"]
                if posts_due:
                    self.state["next_posts"] = now + posts_interval_s(conn, w.get("posts_interval_min") or 30)
            if posts_due and not over_budget(conn, "posts"):
                return self._start(conn, "posts", lanes=["posts"], quick=True)
            if ap.get("on") and now >= self.state["next_li"]:
                self.state["next_li"] = now + 60 * int(ap.get("linkedin_jobs_min") or 60)
                return self._start(conn, "linkedin_jobs", lanes=["linkedin_jobs"], regions=ap.get("regions"))
            return None
        finally:
            conn.close()

    def poll(self, conn, w, now):
        regions = [r for r in (w.get("regions") or []) if r in GEO] or list(GEO)
        interval = 60 * int(w.get("interval_min") or 10)
        window = max(3600, 2 * interval)
        new, errors, cards_total, unparsed = [], [], 0, None
        for i, region in enumerate(regions):
            if i:
                self.sleep(random.uniform(2.0, 4.0))
            status, text = self.fetch(search_url(region, window))
            if status == 200:
                cards = parse_guest_html(text)
                cards_total += len(cards)
                if not cards and "<li" in text and "jobPosting" not in text and "/jobs/view/" not in text:
                    unparsed = text
                new += record_cards(conn, region, cards)
            elif status in (429, 999, 403):
                errors.append("LinkedIn is limiting requests (HTTP %d)" % status)
            elif status == 0:
                errors.append("no connection (%s)" % (text or "")[:120])
            else:
                errors.append("HTTP %d" % status)
        if unparsed is not None:
            try:
                (config.data_dir() / "logs").mkdir(exist_ok=True)
                (config.data_dir() / "logs" / "watch_last_page.html").write_text(unparsed[:500000], encoding="utf-8")
            except OSError:
                pass
            errors.append("page format not recognised (saved logs/watch_last_page.html)")
        with self.lock:
            st = self.state
            st["polls"] += 1
            st["last_poll"] = db.now_iso()
            st["last_found"] = len(new)
            if errors and len(errors) == len(regions):
                st["backoff"] = min(60, max(int(w.get("interval_min") or 10), (st["backoff"] or 0) * 2 or 20))
                st["last_error"] = errors[0]
                st["next_poll"] = now + 60 * st["backoff"]
            else:
                st["backoff"] = 0
                st["last_error"] = errors[0] if errors else None
                st["next_poll"] = now + interval
        if new:
            names = ", ".join("%s (%s)" % (c["company"] or "?", c["title"][:40]) for c in new[:3])
            events.emit(conn, None, "watch", "watch_found", "New Salesforce Easy Apply job%s: %s%s"
                        % ("" if len(new) == 1 else "s", names, " +%d more" % (len(new) - 3) if len(new) > 3 else ""),
                        "success", {"count": len(new), "jobs": [{k: c.get(k) for k in ("title", "company", "url", "region")}
                                                                 for c in new[:10]]})
        elif errors and len(errors) == len(regions):
            events.emit(conn, None, "watch", "warning", "Watch: %s — next check in %d min"
                        % (errors[0], self.state["backoff"]), "warn")
        return new

    def agency_reserve(self, conn, cfg) -> int:
        """30 Nov: posts emails (mostly India) used the whole 12-a-day Gmail cap by 02:30 IST, so the 13:00 agency
        pitches (outside India) found no slot for 3 days. Posts leave agencies.reserve slots (default 4) free while
        agencies run by themselves and have not reached their own daily cap. The cap itself is unchanged."""
        ag = (cfg or {}).get("agencies") or {}
        if not ag.get("auto", True) or int(ag.get("daily_cap") or 0) <= 0:
            return 0
        try:
            if agency_emails_today(conn) >= int(ag.get("daily_cap") or 0):
                return 0
        except Exception as e:
            log.warning("agency reserve: %s", e)
        r = ag.get("reserve", 4)
        return max(0, min(10, int(r))) if isinstance(r, (int, float)) and not isinstance(r, bool) else 4

    def can_send(self, conn, cfg, reserve=0):
        """Some Gmail account can send today (27 Nov: no AI money on pitches that would wait a day in the outbox)."""
        from . import sendguard
        try:
            return sendguard.any_account_free(conn, cfg, reserve=reserve)
        except Exception as e:
            log.warning("send check: %s", e)
            return True

    def auto_lanes_tick(self, conn, now, local_hour=None):
        """27 Nov: follow-ups (replies, bounces, nudges into the outbox - no AI) every autopilot.focus_followups_min,
        agency pitches (AI) every agencies.every_min inside agencies.start_hour..end_hour IST (UK/US working day)
        until the agency daily cap. Returns the start dict or None."""
        cfg = config.load()
        ap = cfg.get("autopilot") or {}
        if ap.get("on") is False:
            return None
        # Job board: company career sites (Greenhouse / Lever / Ashby / Workable) + remote boards, plain HTTP; picks are
        # filled by board_apply when idle (27 Nov QA: never ran in focus mode)
        try:
            self.jobboard_tick(conn)
        except Exception as e:
            log.warning("job board refresh: %s", e)
        started = self._start_board(conn)
        if started:
            return started
        if now >= self.state.get("next_focus_followups", 0):
            self.state["next_focus_followups"] = now + 60 * int(ap.get("focus_followups_min") or 120)
            if config.email_configured(cfg):
                return self._start(conn, "followups", lanes=["followups"])
        ag = cfg.get("agencies") or {}
        cap = int(ag.get("daily_cap") or 0)
        hour = time.localtime(now).tm_hour if local_hour is None else local_hour
        if ag.get("auto", True) and cap > 0 and int(ag.get("start_hour", 13)) <= hour < int(ag.get("end_hour", 24)) \
                and now >= self.state.get("next_agencies", 0) and now >= self.state.get("next_ai", 0):
            # 29 Nov: the 2 h wait was set before the checks, so every blocked check (Gmail paused / at its cap)
            # cost 2 h and agencies never found a free slot in 3 days; blocked -> look again in 15 min, say why once
            from . import enginegate
            why = ("daily cap reached" if agency_emails_today(conn) >= cap else "AI budget used up" if over_budget(conn)
                   else enginegate.blocked(conn) if self.can_send(conn, cfg) else "no Gmail account can send right now")
            if not why:
                self.state["next_agencies"] = now + 60 * int(ag.get("every_min") or 120)
                self.state.pop("agencies_wait", None)
                return self._start(conn, "agencies", lanes=["agencies"])
            self.state["next_agencies"] = now + 60 * int(ag.get("retry_min") or 15)
            if self.state.get("agencies_wait") != why:
                self.state["agencies_wait"] = why
                try:
                    events.emit(conn, None, "agencies", "step", "Agency pitches waiting: %s" % why, "info")
                except Exception as e:
                    log.warning("agencies wait note: %s", e)
        return None

    def linkedin_safe(self) -> bool:
        """Real app with the account-safety setting on (tests that inject a fetcher keep the old behaviour)."""
        return not getattr(self, "injected", False) and bool(config.load().get("linkedin_safe", True))

    def autopilot(self) -> dict:
        """Autopilot settings, or {} when off (tests that inject a fetcher never get autopilot)."""
        if self.state.get("no_jobboard"):
            return {}
        ap = config.load().get("autopilot") or {}
        return ap if ap.get("on", True) else {}

    def jobboard_tick(self, conn):
        from . import jobboard
        if self.state.get("no_jobboard"):
            return
        cfg = config.load()
        if jobboard.is_refreshing() or not jobboard.due(conn, cfg):
            return

        def after(c):
            try:
                picked = jobboard.auto_pick(c)
                if picked:
                    events.emit(c, None, "jobboard", "step", "Auto-fill picked %d fresh job%s from the Job board"
                                % (len(picked), "" if len(picked) == 1 else "s"), "info", {"listings": picked})
            except Exception as e:
                log.warning("auto-fill pick: %s", e)
        jobboard.refresh_in_thread(self.db_path, on_done=after)

    def _start_board(self, conn):
        """Idle and Job board applications queued -> start a board_apply run."""
        from . import jobboard
        if self.state.get("no_jobboard") or runner.is_running() or not jobboard.pending(conn):
            return None
        if time.time() < self.state.get("next_ai", 0):         # token-saving gap after the last AI cycle
            return None
        # the same queue as the last board_apply start, again: that run could not work it (a hole in the status
        # machine) -> wait instead of restarting a run every TICK_S
        ids, now = jobboard.queued_ids(conn), time.time()
        last = self.state.get("board_last")
        if last and last[0] == ids and now - last[1] < BOARD_RETRY_S:
            return None
        started = self._start(conn, "board_apply", lanes=["board_apply"])
        if started:
            self.state["board_last"] = (ids, now)
        return started

    def li_fast_tick(self, conn, now, local_hour=None):
        """LinkedIn Fast Apply: every li_fast.every_min minutes (during his hours, under the daily cap and the AI budget)
        start an Easy Apply run on LinkedIn jobs from the past hour, in his own Chrome. Returns the start dict or None."""
        lf = config.load().get("li_fast") or {}
        if not lf.get("on") or now < self.state.get("next_li_fast", 0) or now < self.state.get("next_ai", 0):
            return None
        hour = time.localtime(now).tm_hour if local_hour is None else local_hour
        if not (int(lf.get("start_hour", 8)) <= hour < int(lf.get("end_hour", 24))):
            return None
        self.state["next_li_fast"] = now + 60 * int(lf.get("every_min") or 30)
        cap = int(lf.get("daily_cap") or 0)
        if cap and li_fast_today(conn) >= cap:
            return None
        if over_budget(conn):
            return None
        regions = (config.load().get("autopilot") or {}).get("regions") or ["us", "world", "india"]
        regions = sorted(regions, key=lambda r: REGION_RANK.get(r, 5))
        lanes = [x for x in ("easy_apply", "posts", "linkedin_jobs")
                 if x in [str(v) for v in (lf.get("lanes") if isinstance(lf.get("lanes"), list) else [])]] or ["easy_apply"]
        targets = []
        if "posts" in lanes and over_budget(conn, "posts"):
            lanes = [x for x in lanes if x != "posts"]          # 28 Nov: posts used its share of today's AI budget
            if not lanes:
                return None
        if "posts" in lanes and not self.can_send(conn, config.load(), reserve=self.agency_reserve(conn, config.load())):
            lanes = [x for x in lanes if x != "posts"]          # posts only lead to emails: wait while Gmail is paused
            if not lanes:
                return None
        if "easy_apply" in lanes:
            targets, lanes = self.easy_apply_targets(conn, lf, regions, lanes, now)
            if not lanes:
                return None                                     # nothing new anywhere: no AI run, no tokens
        # 30 Nov: posts rode along every li_fast cycle (10 min): 32 runs, $18.59, 0 emails by 11:40 IST, and its budget
        # share was gone before US working hours. Posts keep their own watch.posts_interval_min (default 30).
        if "posts" in lanes and now < float(self.state.get("next_posts") or 0):
            lanes = [x for x in lanes if x != "posts"]
            if not lanes:
                return None
        if "posts" in lanes:
            self.state["next_posts"] = now + posts_interval_s(conn, self.cfg().get("posts_interval_min") or 30)
        if not self.state.get("no_jobboard") and not config.load().get("focus_linkedin"):
            try:
                from . import jobboard
                if jobboard.pending(conn):
                    lanes.append("board_apply")                 # Job board picks ride along in the same cycle
            except Exception as e:
                log.warning("li_fast: job board check failed: %s", e)
        pend = self.state.pop("ai_pending", None) if ("easy_apply" in lanes and not targets) else None
        self.state.pop("ai_pending", None)
        started = self._start(conn, "li_fast", lanes=lanes, regions=regions, quick="posts" in lanes, targets=targets,
                              fast_window=(pend or {}).get("window_s", 0))
        if started and pend:
            self.state["ai_search_at"] = pend["at"]             # the hourly gate counts only searches that started
        return started

    def easy_apply_targets(self, conn, lf, regions, lanes, now):
        """Akshay, 11 Nov: only NEW work goes to the AI. -> (targets, lanes).
        1. Forms that stopped only on the old application email go back once (first).
        2. LinkedIn's public Easy Apply list is read without AI (one request per region); every job ever seen is
           remembered in watch_seen, so only never-seen Salesforce jobs are queued. Nothing new -> Easy Apply is
           dropped from this cycle (no AI run). The list unreadable -> the AI searches LinkedIn itself, as before."""
        from . import engine
        try:
            redo = email_blocked(conn, engine.linkedin_email())
        except Exception as e:
            log.warning("li_fast: email-blocked check failed: %s", e)
            redo = []
        cap = max(1, min(MAX_TARGETS, int(lf.get("per_run") or MAX_TARGETS)))
        found = None
        if lf.get("probe", True) not in (False, "false", "0", 0):
            found = self.li_probe(conn, regions, lf, now)
        if found is None:
            # 8 Dec: jobs already queued (a run that could not start gave them back) do not wait for the public list
            left = redo[:cap] + fresh_queue(conn, cap - len(redo))
            if left:          # this cycle: the jobs in hand; the next cycle searches again
                return left, lanes
            # 16 Nov: LinkedIn's public list pauses us (HTTP 429) for 15-60 min now and then. Falling back to an AI
            # search every 10 minutes cost ~$0.37 a cycle for jobs the list shows anyway once it is back (the next
            # good check looks back over the whole gap). So: wait without AI while the last good check is recent;
            # if the list stays unreadable for long, the AI searches itself at most once an hour.
            last_ok = float(self.state.get("probe_ok_at") or 0)
            if last_ok and now - last_ok < PROBE_WAIT_S:
                if not self.state.get("pause_said"):
                    self.state["pause_said"] = True
                    events.emit(conn, None, "watch", "step", "LinkedIn's public job list is pausing us for a while —"
                                " Easy Apply waits (no AI spent) and picks up every job from the gap when it is back",
                                "info", {"probe": self.state.get("probe")})
                return [], [x for x in lanes if x != "easy_apply"]
            if now - float(self.state.get("ai_search_at") or 0) < 3600:
                return [], [x for x in lanes if x != "easy_apply"]
            # 6 Dec: the AI searches everything posted since the last good check or AI search (+10 min margin), not
            # just the past hour: the first fallback comes PROBE_WAIT_S (2 h) after a good check, so the hour after
            # that check was never searched. ai_search_at is set only once the run really starts (li_fast_tick).
            since = max(float(self.state.get("probe_ok_at") or 0), float(self.state.get("ai_search_at") or 0))
            self.state["ai_pending"] = {"at": now, "window_s": int(now - since) + 600 if since else 86400}
            return [], lanes
        self.state["pause_said"] = False
        targets = redo[:cap] + fresh_queue(conn, cap - len(redo))
        if not targets:
            lanes = [x for x in lanes if x != "easy_apply"]
            if not self.state.get("quiet_said"):
                self.state["quiet_said"] = True
                events.emit(conn, None, "watch", "step", "LinkedIn checked without AI: no new Easy Apply jobs since the"
                            " last run — the AI waits for something new%s" % (" (posts still checked)" if lanes else ""),
                            "info", {"probe": self.state.get("probe")})
        else:
            self.state["quiet_said"] = False
        return targets, lanes

    def li_probe(self, conn, regions, lf, now):
        """Read LinkedIn's PUBLIC Easy Apply list (logged out, no AI) for each region and remember every card.
        -> newly queued cards, or None when no region could be read (LinkedIn pausing us, no connection)."""
        fetch = self.probe_fetch
        if fetch is None:
            from . import ligate
            if not ligate.probe_on():
                return None
            fetch = lambda u: ligate.get(u, public_ok=True)
        # first check after a long break (laptop was off): look back a whole day; then just past the last check
        gap = now - float(self.state.get("probe_ok_at") or 0)
        window = 86400 if gap > 6 * 3600 else max(3600, int(gap) + 1800)
        new, ok, errs = [], 0, []
        for i, region in enumerate([r for r in regions if r in GEO] or ["india", "world"]):
            if i:
                self.sleep(random.uniform(2.0, 4.0))
            try:
                st, text = fetch(search_url(region, window))
            except Exception as e:
                st, text = 0, "%s: %s" % (type(e).__name__, e)
            if st == 200:
                ok += 1
                new += record_cards(conn, region, parse_guest_html(text))
            else:
                # the gate's own "paused" answer is not a request to LinkedIn: log it apart from a real 429
                paused = st == 429 and str(text or "").startswith("LinkedIn paused")
                errs.append("%s: %s" % (region, "paused" if paused else "HTTP %s" % (st or (text or "")[:60])))
        self.state["probe"] = {"at": db.now_iso(), "ok": bool(ok), "new": len(new), "window_h": round(window / 3600, 1),
                               "errors": errs[:3]}
        if not ok:
            log.info("li_fast probe: public list not readable (%s)", "; ".join(errs))
            return None
        self.state["probe_ok_at"] = now
        if new:
            names = ", ".join("%s (%s)" % (c["company"] or "?", c["title"][:40]) for c in new[:3])
            events.emit(conn, None, "watch", "watch_found", "New Salesforce Easy Apply job%s: %s%s"
                        % ("" if len(new) == 1 else "s", names, " +%d more" % (len(new) - 3) if len(new) > 3 else ""),
                        "success", {"count": len(new), "jobs": [{k: c.get(k) for k in ("title", "company", "url", "region")}
                                                                 for c in new[:10]]})
        return new

    def _start(self, conn, kind, lanes, targets=None, quick=False, regions=None, fast_window=0):
        w = self.cfg()
        if kind != "followups":
            from . import enginegate      # 5 Dec: Job Hunter Chrome not connected, 8 Dec: Claude login expired
            if enginegate.blocked(conn):
                return None
        try:
            if kind == "easy_apply":
                regions = sorted({t["region"] for t in targets if t.get("region") in GEO}) or w.get("regions")
                rid = self.start_run("watch", db_path=self.db_path, lanes=lanes, regions=regions,
                                     targets=[{k: t.get(k) for k in ("title", "company", "location", "url", "region")}
                                              for t in targets], quick=False)
                conn.executemany("UPDATE watch_seen SET status='sent', run_id=?, updated_at=? WHERE ext_id=?",
                                 [(rid, db.now_iso(), t["ext_id"]) for t in targets])
            elif kind == "posts":
                rid = self.start_run("watch", db_path=self.db_path, lanes=lanes, quick=True)
            elif kind == "board_apply":
                rid = self.start_run("jobboard", db_path=self.db_path, lanes=lanes)
            elif kind == "li_fast":
                tg = [{k: t.get(k) for k in ("job_id", "title", "role", "company", "location", "url", "region")
                       if t.get(k) is not None} for t in (targets or [])]
                rid = self.start_run("li_fast", db_path=self.db_path, lanes=lanes, regions=regions, fast=True,
                                     **({"quick": True} if quick else {}), **({"targets": tg} if tg else {}),
                                     **({"fast_window": int(fast_window)} if fast_window else {}))
                now_s = db.now_iso()
                conn.executemany("UPDATE watch_seen SET status='sent', run_id=?, updated_at=? WHERE ext_id=?",
                                 [(rid, now_s, t["ext_id"]) for t in (targets or []) if t.get("ext_id")])
                conn.executemany("INSERT OR REPLACE INTO app_meta (k, v) VALUES (?, ?)",
                                 [("ea_redo_%d" % t["portal_id"], str(rid)) for t in (targets or [])
                                  if isinstance(t.get("portal_id"), int)])
            elif kind in ("followups", "linkedin_jobs", "agencies"):
                rid = self.start_run("auto", db_path=self.db_path, lanes=lanes, regions=regions)
            else:
                rid = self.start_run("approved", db_path=self.db_path, lanes=lanes)
            if kind in ("li_fast", "board_apply", "posts", "linkedin_jobs", "easy_apply", "agencies"):
                self.state["ai_active"] = True                  # gap starts when this run finishes (tick)
            return {"kind": kind, "run_id": rid}
        except runner.AlreadyRunning:
            return None

