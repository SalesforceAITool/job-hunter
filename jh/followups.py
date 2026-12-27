"""Follow-ups: business-day nudge schedule, reply/auto-reply/bounce detection, nudge sending (SPEC §9).

Schedule: nudge1 when >=1 business day (Mon-Fri) since the initial email with no reply,
nudge2 when >=3 business days since nudge1, then the sequence is done.
"""
import re
from datetime import date, datetime, timedelta

from . import config, db, mailer
from . import replies as replies_mod

LANE = "followups"

NUDGE1_TEMPLATES = [
    "Hi {first},\n\nJust following up on my note about the {role} role. Happy to share anything else that helps, "
    "and I can make time on US hours for a quick call.\n\nThanks,\nAkshay Verma",
    "Hi {first},\n\nBringing this back to the top of your inbox. I'm still very interested in the {role} position "
    "at {company}, and my resume is attached to the email below.\n\nThanks,\nAkshay Verma",
    "Hi {first},\n\nQuick follow-up on the {role} role. If it's still open, I'd be glad to walk you through my "
    "Salesforce work on a short call whenever it suits you.\n\nThanks,\nAkshay Verma",
    "Hi {first},\n\nChecking in on my note about the {role} opening at {company}. Let me know if you need anything "
    "else from my side.\n\nThanks,\nAkshay Verma",
]
NUDGE2_TEMPLATES = [
    "Hi {first},\n\nOne last check-in on the {role} role. If the timing isn't right, no worries at all, and thanks "
    "for reading.\n\nThanks,\nAkshay Verma",
    "Hi {first},\n\nI don't want to crowd your inbox, so this is my last note about the {role} position at "
    "{company}. If it moves forward, I'd be glad to talk.\n\nThanks,\nAkshay Verma",
    "Hi {first},\n\nA final follow-up on the {role} role. If someone else on the team handles hiring for it, I'd be "
    "grateful if you could pass my resume along.\n\nThanks,\nAkshay Verma",
]

# Agency pitches (jobs.source='agency'): not about one job, so the nudges talk about their open reqs.
AGENCY_NUDGE1 = [
    "Hi {first},\n\nJust following up on my note. If {company} has any Salesforce reqs open with US clients "
    "(Apex, LWC, Agentforce, CPQ), I'm available within 15 days on C2C and happy to jump on a quick call.\n\n"
    "Thanks,\nAkshay Verma",
    "Hi {first},\n\nBringing this back up in case it got buried. Happy to be on your bench for remote Salesforce "
    "contract roles; my resume is on the email below.\n\nThanks,\nAkshay Verma",
]
AGENCY_NUDGE2 = [
    "Hi {first},\n\nLast note from me for now. If a Salesforce contract comes up that suits a remote, US-hours "
    "developer on C2C, I'd be glad to hear from you. Thanks for reading.\n\nThanks,\nAkshay Verma",
]

AUTO_SUBJECT = re.compile(r"out of (the )?office|automatic reply|auto[- ]?reply|autoreply|auto[- ]?response|"
                          r"away from (the )?office|on vacation|on leave|thank you for (your email|contacting)", re.I)
_GENERIC_NAME = re.compile(r"\b(inbox|team|hr|talent|hiring|careers?|jobs|recruit\w*|attraction|people)\b", re.I)


# ------------------------------------------------------------------ pure schedule logic

def add_business_days(d: date, n: int) -> date:
    """d plus n business days (Mon-Fri); weekends are skipped."""
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def business_days_between(a: date, b: date) -> int:
    """Number of business days d with a < d <= b."""
    n, d = 0, a
    while d < b:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


AGENCY_ROLE_PREFIX = "Salesforce contract roles for your clients"   # jh.agencies.AGENCY_ROLE (pseudo jobs)


def _next_business_day(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def nudge_due(initial_date: date, nudge1_date=None, nudge2_date=None, agency=False):
    """(kind, due_date) of the next nudge, or (None, None) when the sequence is done.
    Agency pitches (Agencies tab: "follow-ups on day 3 and 7"): nudge1 on day 3, nudge2 on day 7 after the pitch
    (moved to the next weekday when that falls on a weekend)."""
    if nudge2_date:
        return None, None
    if agency:
        if nudge1_date:
            return "nudge2", max(_next_business_day(initial_date + timedelta(days=7)), add_business_days(nudge1_date, 1))
        return "nudge1", _next_business_day(initial_date + timedelta(days=3))
    if nudge1_date:
        return "nudge2", add_business_days(nudge1_date, 3)
    # A weekend send is read on Monday, so a full business day has passed only on Tuesday.
    base = initial_date
    while base.weekday() >= 5:
        base += timedelta(days=1)
    if base != initial_date:
        return "nudge1", add_business_days(base, 1)
    return "nudge1", add_business_days(initial_date, 1)


def thread_state(t: dict) -> dict:
    """Derived fields for one contact thread (emails + replies lists already loaded)."""
    emails, replies = t.get("emails", []), t.get("replies", [])
    inits = [e for e in emails if e["kind"] == "initial"]
    # the initial that actually went out wins over earlier dry-run / failed attempts for the same contact
    initial = next((e for e in inits if e["status"] in ("sent", "bounced")), None) or (inits[-1] if inits else None)
    sent = {e["kind"]: e for e in emails if e["status"] in ("sent", "bounced")}
    replied = any(r["kind"] == "reply" for r in replies)
    bounced = any(e["status"] == "bounced" for e in emails) or any(r["kind"] == "bounce" for r in replies)
    initial_sent = bool(initial and initial["status"] in ("sent", "bounced"))
    if replied:
        status = "replied"
    elif bounced:
        status = "bounced"
    elif "nudge2" in sent:
        status = "nudge2"
    elif "nudge1" in sent:
        status = "nudge1"
    elif initial_sent:
        status = "sent"
    elif initial:
        status = initial["status"] if initial["status"] in ("dry_run", "failed") else "pending"
    else:
        status = "pending"
    next_kind, next_due = None, None
    inflight = any(e["kind"] != "initial" and e["status"] == "sending" for e in emails)   # waiting in the outbox
    if status in ("sent", "nudge1") and not t.get("stop_nudges") and not inflight:
        next_kind, next_due = nudge_due(db.ts_date(initial["sent_at"]),
                                        db.ts_date(sent["nudge1"]["sent_at"]) if "nudge1" in sent else None,
                                        None, agency=(t.get("role") or "").startswith(AGENCY_ROLE_PREFIX))
    touches = [e["sent_at"] for e in emails if e["sent_at"]] + [r["received_at"] for r in replies if r["received_at"]]
    return {
        "initial": initial, "initial_sent": initial_sent,
        "sent_at": initial["sent_at"] if initial else None,
        "last_touch_at": max(touches) if touches else None,
        "app_status": status, "replied": replied, "bounced": bounced,
        "next_kind": next_kind, "next_followup": next_due,
        "sequence_done": status == "nudge2" or bool(t.get("stop_nudges")),
    }


def is_auto_reply(msg: dict) -> bool:
    """Out-of-office / automatic replies (SPEC §9): subject keywords or Auto-Submitted != no."""
    auto = (msg.get("auto_submitted") or "").lower()
    if auto and auto != "no":
        return True
    if msg.get("x_autoreply") in ("yes", "true", "1") or msg.get("precedence") == "auto_reply":
        return True
    return bool(AUTO_SUBJECT.search(msg.get("subject") or ""))


def first_name(name: str) -> str:
    name = (name or "").strip()
    if not name or name in ("-",) or _GENERIC_NAME.search(name):
        return "there"
    first = re.split(r"[\s,]+", name)[0].strip(".")
    return first if len(first) > 1 else "there"


def display_company(company: str) -> str:
    return re.sub(r"\s*\((jobright|linkedin[^)]*)\)\s*$", "", company or "", flags=re.I).strip() or "your team"


def display_role(role: str) -> str:
    """'Salesforce Developer (US remote; public-sector consulting)' -> 'Salesforce Developer' (tracker notes off)."""
    r = re.sub(r"\s*(\([^()]*\)|\[[^\[\]]*\])", "", role or "").strip(" -,;")
    return re.sub(r"\s+", " ", r) or (role or "").strip() or "open"


def nudge_text(kind: str, contact_id: int, name: str, role: str, company: str) -> str:
    if (role or "").startswith("Salesforce contract roles for your clients"):
        templates = AGENCY_NUDGE1 if kind == "nudge1" else AGENCY_NUDGE2
    else:
        templates = NUDGE1_TEMPLATES if kind == "nudge1" else NUDGE2_TEMPLATES
    tpl = templates[(contact_id or 0) % len(templates)]
    return tpl.format(first=first_name(name), role=display_role(role), company=display_company(company))


def reply_subject(subject: str) -> str:
    s = (subject or "").strip()
    return s if re.match(r"^re\s*:", s, re.I) else "Re: " + s


# ------------------------------------------------------------------ the lane

def _mark_bounce(conn, b, emit, counts):
    from . import sendguard
    addr = (b.get("failed_addr") or "").lower()
    if not addr:
        return
    if sendguard._get(conn, "limitdsn:%s:%s" % (addr, (b.get("date") or "")[:16])):
        return      # this notice was already recognised as a Gmail limit / account failure
    rows = conn.execute("SELECT id, job_id FROM contacts WHERE lower(trim(email))=?", (addr,)).fetchall()
    for c in rows:
        if conn.execute("SELECT 1 FROM replies WHERE contact_id=? AND kind='bounce'", (c["id"],)).fetchone():
            continue
        if not conn.execute("SELECT 1 FROM emails WHERE contact_id=? AND status='sent'", (c["id"],)).fetchone():
            continue
        conn.execute("UPDATE emails SET status='bounced' WHERE contact_id=? AND status='sent'", (c["id"],))
        conn.execute("UPDATE contacts SET stop_nudges=1 WHERE id=?", (c["id"],))
        conn.execute("INSERT INTO replies (contact_id, job_id, from_addr, subject, snippet, received_at, kind)"
                     " VALUES (?,?,?,?,?,?, 'bounce')",
                     (c["id"], c["job_id"], "mailer-daemon", b.get("subject"), "Delivery failed to " + addr,
                      b.get("date") or db.now_iso()))
        # job is bounced only when no other contact on it is still reachable
        live = conn.execute("SELECT COUNT(*) FROM emails WHERE job_id=? AND status='sent'", (c["job_id"],)).fetchone()[0]
        if not live:
            conn.execute("UPDATE jobs SET status='bounced', updated_at=? WHERE id=? AND status!='replied'",
                         (db.now_iso(), c["job_id"]))
        counts["bounces"] += 1
        emit(LANE, "bounce_found", "Bounced: %s" % addr, "warn",
             {"contact_id": c["id"], "job_id": c["job_id"], "email": addr, "subject": b.get("subject")})


def _record_replies(conn, t, msgs, emit, counts, mb=None, cfg=None) -> bool:
    """Store new replies for a thread; returns True if a real (non-auto) reply exists."""
    real = False
    for m in msgs:
        if mailer.is_bounce(m):
            continue
        kind = "auto" if is_auto_reply(m) else "reply"
        exists = conn.execute("SELECT 1 FROM replies WHERE contact_id=? AND received_at=? AND COALESCE(subject,'')=?",
                              (t["contact_id"], m["date"], m["subject"] or "")).fetchone()
        if kind == "reply":
            real = True
        if exists:
            continue
        cat = replies_mod.classify(m.get("subject"), m.get("text") or m.get("snippet")) if kind == "reply" else None
        cur = conn.execute("INSERT INTO replies (contact_id, job_id, from_addr, subject, snippet, received_at, kind, category,"
                           " message_id) VALUES (?,?,?,?,?,?,?,?,?)",
                           (t["contact_id"], t["job_id"], m["from_addr"], m["subject"], m["snippet"], m["date"], kind, cat,
                            m.get("message_id")))
        if kind == "reply":
            counts["replies"] += 1
            conn.execute("UPDATE jobs SET status='replied', updated_at=? WHERE id=?", (db.now_iso(), t["job_id"]))
            drafted = _draft(conn, mb, cfg, cur.lastrowid, cat, m, t.get("name"), t.get("company"), t.get("role"),
                             t.get("job_id"), counts, emit)
            emit(LANE, "reply_found", "Reply from %s (%s) — %s: %s" % (
                t["name"] or m["from_addr"], display_company(t["company"]), replies_mod.CATEGORY_LABEL.get(cat, "Reply"),
                m["subject"]), "success",
                 {"contact_id": t["contact_id"], "job_id": t["job_id"], "from": m["from_addr"], "category": cat,
                  "draft": drafted, "subject": m["subject"], "snippet": m["snippet"]})
        else:
            counts["auto_replies"] += 1
            emit(LANE, "step", "Auto-reply from %s (nudges continue): %s" % (m["from_addr"], m["subject"]), "info",
                 {"contact_id": t["contact_id"]})
    return real


def _india_job(conn, job_id):
    r = conn.execute("SELECT location, source, jd_text FROM jobs WHERE id=?", (job_id,)).fetchone() if job_id else None
    if not r:
        return False
    return r["source"] == "linkedin_india" or bool(re.search(r"\bindia\b", r["location"] or "", re.I))


def _draft(conn, mb, cfg, reply_id, cat, m, name, company, role, job_id, counts, emit) -> bool:
    """Save a ready-to-send reply in Gmail Drafts for replies that need his answer. Never sends."""
    if mb is None or cfg is None or cat not in replies_mod.ACTION or not m.get("from_addr") or not hasattr(mb, "save_draft"):
        return False
    try:
        body = replies_mod.draft_text(cat, name or m.get("from_addr"), company, role, india=_india_job(conn, job_id))
        mid = m.get("message_id") or None
        msg = mailer.build_message(cfg, m["from_addr"], reply_subject(m.get("subject") or (role or "Salesforce role")), body,
                                   None, in_reply_to=mid, references=(m.get("references") + " " + mid).strip()
                                   if mid and m.get("references") else mid)
        ok = bool(mb.save_draft(msg))
    except Exception as e:
        emit(LANE, "warning", "Could not save a reply draft for %s: %s" % (m.get("from_addr"), e), "warn")
        return False
    if ok:
        conn.execute("UPDATE replies SET draft=1 WHERE id=?", (reply_id,))
        counts["drafts"] = counts.get("drafts", 0) + 1
    return ok


def _applied_companies(conn, days=30):
    """(job_id, company) of jobs he applied to or emailed in the last days (for matching inbound mail)."""
    since = (db.today_ist() - timedelta(days=days)).isoformat()
    rows = conn.execute(
        "SELECT DISTINCT j.id, j.company FROM jobs j WHERE substr(COALESCE(j.updated_at, j.created_at),1,10)>=? AND ("
        " EXISTS (SELECT 1 FROM portal_apps p WHERE p.job_id=j.id AND p.status IN ('submitted','prefilled','needs_input'))"
        " OR EXISTS (SELECT 1 FROM emails e WHERE e.job_id=j.id AND e.status IN ('sent','bounced')))"
        " ORDER BY j.id DESC LIMIT 600", (since,)).fetchall()
    return [(r["id"], r["company"]) for r in rows]


def scan_inbound(conn, mb, cfg, emit, counts, days=7):
    """Replies we can't see by thread: ATS / company mail about Easy Apply and portal applications, recruiters
    writing from another address. Matched to his applied jobs by company name / email domain."""
    if not hasattr(mb, "recent_inbox"):
        return
    own = ((cfg.get("email") or {}).get("address") or "").lower()
    known = {(r["from_addr"] or "", r["received_at"] or "", r["subject"] or "")
             for r in conn.execute("SELECT from_addr, received_at, subject FROM replies WHERE received_at>=?",
                                   ((db.today_ist() - timedelta(days=days + 2)).isoformat(),))}
    comps = _applied_companies(conn)
    if not comps:
        return
    for m in mb.recent_inbox(days):
        frm = (m.get("from_addr") or "").lower()
        if not frm or frm == own or (frm, m.get("date") or "", m.get("subject") or "") in known:
            continue
        if any(frm.endswith("@" + d) or frm.endswith("." + d) for d in replies_mod.NOISE_DOMAINS) or is_auto_reply(m):
            continue
        cat = replies_mod.classify(m.get("subject"), m.get("text") or m.get("snippet"))
        if cat in ("ack", "other") and replies_mod.NOREPLY.match(frm):
            continue                       # "thanks for applying" robots
        if cat == "ack":
            continue
        job_id = replies_mod.match_company(m, comps)
        if not job_id:
            continue
        if conn.execute("SELECT 1 FROM replies WHERE from_addr=? AND received_at=? AND COALESCE(subject,'')=?",
                        (frm, m.get("date"), m.get("subject") or "")).fetchone():
            continue
        job = conn.execute("SELECT company, role FROM jobs WHERE id=?", (job_id,)).fetchone()
        cur = conn.execute("INSERT INTO replies (contact_id, job_id, from_addr, subject, snippet, received_at, kind, category,"
                           " message_id) VALUES (NULL,?,?,?,?,?,'inbound',?,?)",
                           (job_id, frm, m.get("subject"), m.get("snippet"), m.get("date"), cat, m.get("message_id")))
        known.add((frm, m.get("date") or "", m.get("subject") or ""))
        counts["inbound"] = counts.get("inbound", 0) + 1
        if cat != "rejection":
            conn.execute("UPDATE jobs SET status='replied', updated_at=? WHERE id=?", (db.now_iso(), job_id))
        sender = m.get("from_name") or frm
        drafted = False if replies_mod.NOREPLY.match(frm) else _draft(
            conn, mb, cfg, cur.lastrowid, cat, m, sender, job["company"], job["role"], job_id, counts, emit)
        emit(LANE, "reply_found", "%s from %s about %s — %s" % (
            "Message", frm, display_company(job["company"]), replies_mod.CATEGORY_LABEL.get(cat, "Reply")),
             "success" if cat != "rejection" else "info",
             {"job_id": job_id, "from": frm, "category": cat, "draft": drafted, "subject": m.get("subject"),
              "snippet": m.get("snippet"), "inbound": True})


def _original(conn, mb, t):
    """(message_id, subject) of the initial email; looks it up in Gmail Sent Mail for imported rows."""
    ini = t["initial"]
    if ini.get("message_id"):
        return ini["message_id"], ini.get("subject") or ""
    hint = ini.get("subject") or None
    found = mb.find_sent_message(t["email"], hint)
    if not found or not found.get("message_id"):
        return None, None
    conn.execute("UPDATE emails SET message_id=?, subject=COALESCE(subject, ?) WHERE id=?",
                 (found["message_id"], found.get("subject"), ini["id"]))
    return found["message_id"], ini.get("subject") or found.get("subject") or ""


MIN_NUDGE_GAP = timedelta(hours=24)


def _too_soon(t: dict, today: date) -> bool:
    """True while our last email in this thread is less than MIN_NUDGE_GAP old (clock time on `today`)."""
    sent = [e.get("sent_at") for e in t.get("emails") or [] if e.get("status") in ("sent", "bounced")]
    last = db.parse_ts(max([x for x in sent if x] or [t.get("sent_at") or ""]) or None)
    if not last:
        return False
    return datetime.combine(today, db.now().timetz()) - last < MIN_NUDGE_GAP


def run_followups(conn, run_id, cfg, emit_fn=None, stop_event=None, today=None) -> dict:
    """Check bounces and replies in EVERY Gmail inbox Job Hunter can read, then send (or queue) due nudges — each from
    the account that sent the first email of its thread. emit_fn(lane, type, message, level, data)."""
    from . import events, outbox, sendguard
    if emit_fn is None:
        def emit_fn(lane, type, message, level="info", data=None):
            return events.emit(conn, run_id, lane, type, message, level, data)
    emit = emit_fn
    today = today or db.today_ist()
    counts = {"checked": 0, "replies": 0, "auto_replies": 0, "bounces": 0, "nudges_sent": 0,
              "nudges_due": 0, "nudges_skipped": 0, "errors": 0}
    stopped = lambda: stop_event is not None and stop_event.is_set()  # noqa: E731
    dry = bool(cfg.get("dry_run"))
    open_threads = lambda ids=None: [t for t in db.load_threads(conn, ids).values()  # noqa: E731
                                     if t["initial_sent"] and t["app_status"] in ("sent", "nudge1", "nudge2")]
    threads = open_threads()
    readable = sendguard.accounts(cfg)
    if not config.email_configured(cfg) or not readable:
        due = sum(1 for t in threads if t["next_followup"] and t["next_followup"] <= today)
        counts["nudges_due"] = due
        emit(LANE, "warning", "Gmail is not set up (Settings) - skipped reply/bounce checks and %d due nudges" % due,
             "warn")
        counts["skipped_reason"] = "gmail not configured"
        return counts
    try:
        sendguard.fix_limit_bounces(conn)
        sendguard.fix_limit_bounces_again(conn)
    except Exception as e:
        log_warn = "limit-bounce repair failed: %s" % e
        emit(LANE, "warning", log_warn, "warn")
    queue = outbox.queue_mode(cfg)

    emit(LANE, "step", "Checking %d open threads for replies and bounces in %d inbox%s" % (
        len(threads), len(readable), "" if len(readable) == 1 else "es"))
    # 1. replies, bounces and application mail - in every inbox (a recruiter may answer any of his addresses)
    for i, acct in enumerate(readable):
        if stopped():
            break
        acfg = sendguard.acct_cfg(cfg, acct)
        try:
            with mailer.mailbox(acfg) as mb:
                try:
                    bounces = mb.find_bounces(14)   # 27 Nov: 7 days missed bounces between runs
                    burst = _limit_bursts(bounces)
                    streak = _account_streak(conn, acct["address"], bounces)
                    # 27 Dec: oldest notice first - find_bounces returns newest first, so the adaptive cap was
                    # set from the LAST notice of a lockout, counting earlier refused sends as accepted
                    order = sorted(range(len(bounces)),
                                   key=lambda k: (db.parse_ts(bounces[k].get("date")) or db.now()).timestamp())
                    for j in order:
                        b = bounces[j]
                        # Gmail's limit notices come as a burst of "failures" within a minute or two (26 Nov: 9 at
                        # 14:39-14:40 for valid addresses); the outbox spaces sends out, so real bounces never do
                        if b.get("limit") or j in burst or j in streak:
                            _mark_limit(conn, cfg, acct, b, emit, counts, streak=j in streak)
                        else:
                            _mark_bounce(conn, b, emit, counts)
                except Exception as e:  # bounce check failure shouldn't block replies/nudges
                    counts["errors"] += 1
                    emit(LANE, "warning", "Bounce check failed (%s): %s" % (acct["address"], e), "warn")
                threads = open_threads([t["contact_id"] for t in threads]) if threads else threads
                for t in threads:
                    if stopped():
                        emit(LANE, "warning", "Stopped by user", "warn")
                        break
                    if i == 0:
                        counts["checked"] += 1
                    try:
                        _record_replies(conn, t, mb.find_replies(t["email"], t["sent_at"]), emit, counts, mb, acfg)
                    except Exception as e:
                        counts["errors"] += 1
                        emit(LANE, "error", "Reply check for %s failed: %s" % (t["email"], e), "error",
                             {"contact_id": t["contact_id"]})
                if not stopped():
                    try:
                        scan_inbound(conn, mb, acfg, emit, counts)
                    except Exception as e:      # the inbound scan never blocks nudges
                        counts["errors"] += 1
                        emit(LANE, "warning", "Inbox scan for application replies failed: %s" % e, "warn")
        except mailer.MailError as e:
            counts["errors"] += 1
            emit(LANE, "error", "Mailbox %s unavailable: %s" % (acct["address"], e), "error")
            counts["error"] = str(e)
    if stopped():
        return counts

    # 2. due nudges, grouped by the account that sent the thread's first email
    threads = open_threads([t["contact_id"] for t in threads]) if threads else threads
    by_sender = {}
    for t in threads:
        if not t["next_followup"] or t["next_followup"] > today:
            continue
        # 3 Dec: "1 business day" was a calendar date, so first emails sent at 16:00 got nudge 1 queued at 00:14 the
        # same night (8 h later), using up the 12-a-day Gmail slots. A nudge now waits >= 24 h after our last email.
        if _too_soon(t, today):
            continue
        # someone else on this job already answered (HR replied -> don't chase the manager)
        if conn.execute("SELECT 1 FROM jobs WHERE id=? AND status='replied'", (t["job_id"],)).fetchone():
            continue
        counts["nudges_due"] += 1
        by_sender.setdefault(sendguard.sender_of(t["initial"], cfg) or "", []).append(t)
    for acct in readable:
        due = by_sender.pop(acct["address"], [])
        if not due or stopped():
            continue
        acfg = sendguard.acct_cfg(cfg, acct)
        try:
            with mailer.mailbox(acfg) as mb:
                for t in due:
                    if stopped():
                        break
                    if not _nudge(conn, run_id, cfg, acfg, acct, mb, t, emit, counts, dry, queue):
                        break                         # this account hit Gmail's limit: the rest waits for next time
        except mailer.MailError as e:
            counts["errors"] += 1
            emit(LANE, "error", "Mailbox %s unavailable: %s" % (acct["address"], e), "error")
    for sender, due in by_sender.items():           # threads started from an account Job Hunter can't use here
        counts["nudges_skipped"] += len(due)
        emit(LANE, "warning", "%d follow-up%s wait for %s: add its app password in Settings > Email accounts so replies"
             " there are seen and nudges can go out from it" % (len(due), "" if len(due) == 1 else "s",
                                                               sender or "an unknown account"), "warn",
             {"sender": sender, "contacts": [t["contact_id"] for t in due][:50]})
    return counts


def _nudge(conn, run_id, cfg, acfg, acct, mb, t, emit, counts, dry, queue) -> bool:
    """Queue (outbox) or send one due nudge from acct. False = stop using this account in this run."""
    from . import sendguard
    kind = t["next_kind"]
    if dry:
        emit(LANE, "step", "[dry run] would send %s to %s (%s)" % (kind, t["email"], t["company"]),
             "info", {"contact_id": t["contact_id"], "kind": kind, "dry_run": True})
        return True
    orig_id, orig_subject = _original(conn, mb, t)
    if not orig_id:
        counts["nudges_skipped"] += 1
        emit(LANE, "warning", "Skipped %s to %s: original email not found in Sent Mail"
             % (kind, t["email"]), "warn", {"contact_id": t["contact_id"]})
        return True
    subject = reply_subject(orig_subject or ("%s role" % (t["role"] or "Salesforce")))
    body = nudge_text(kind, t["contact_id"], t["name"], t["role"], t["company"])
    label = "Nudge 1" if kind == "nudge1" else "Nudge 2"
    if queue:
        cur = conn.execute(
            "INSERT INTO emails (job_id, contact_id, kind, subject, body, in_reply_to, status, sent_at, run_id, sender,"
            " queued) VALUES (?,?,?,?,?,?, 'sending', ?, ?, ?, 1)",
            (t["job_id"], t["contact_id"], kind, subject, body, orig_id, db.now_iso(), run_id, acct["address"]))
        counts["nudges_queued"] = counts.get("nudges_queued", 0) + 1
        emit(LANE, "step", "%s queued for %s (%s), from %s" % (label, t["name"] or t["email"],
                                                           display_company(t["company"]), acct["address"]),
             "info", {"contact_id": t["contact_id"], "job_id": t["job_id"], "kind": kind, "email_id": cur.lastrowid})
        return True
    try:
        mid = mailer.send(acfg, t["email"], subject, body, None, in_reply_to=orig_id, references=orig_id)
    except Exception as e:
        if not getattr(e, "maybe_sent", False):
            counts["errors"] += 1
            what = sendguard.on_send_error(conn, cfg, acct["address"], e)
            emit(LANE, "error", "Follow-up for %s failed: %s" % (t["email"], e), "error", {"contact_id": t["contact_id"]})
            return what not in ("limit", "auth")
        # Gmail may already have it: record the nudge as done so the next run never sends it twice
        conn.execute(
            "INSERT INTO emails (job_id, contact_id, kind, subject, body, in_reply_to, status, error, sent_at,"
            " run_id, sender) VALUES (?,?,?,?,?,?, 'sent', ?, ?, ?, ?)",
            (t["job_id"], t["contact_id"], kind, subject, body, orig_id,
             (str(e) + " - may have been delivered; not retried")[:1000], db.now_iso(), run_id, acct["address"]))
        counts["errors"] += 1
        emit(LANE, "warning", "%s to %s may not have gone out (not retried): %s" % (label, t["email"], str(e)[:200]),
             "warn", {"contact_id": t["contact_id"], "kind": kind})
        return True
    cur = conn.execute(
        "INSERT INTO emails (job_id, contact_id, kind, subject, body, message_id, in_reply_to,"
        " status, sent_at, run_id, sender) VALUES (?,?,?,?,?,?,?, 'sent', ?, ?, ?)",
        (t["job_id"], t["contact_id"], kind, subject, body, mid, orig_id, db.now_iso(), run_id, acct["address"]))
    sendguard.mark_sent(conn, acct["address"])
    counts["nudges_sent"] += 1
    emit(LANE, "nudge_sent", "%s sent to %s (%s)" % (label, t["name"] or t["email"], display_company(t["company"])),
         "success", {"contact_id": t["contact_id"], "job_id": t["job_id"], "kind": kind, "email_id": cur.lastrowid})
    return True


def _mark_limit(conn, cfg, acct, b, emit, counts, streak=False):
    """Gmail's "you have reached a limit for sending mail" notice: not a dead address. Pause the account and put the
    message that triggered it back in the outbox (it was never delivered). streak=True: one of a row of instant
    failures for every message the account sent (28 Nov) - it may already be stored as a bounce: undo that."""
    from . import sendguard
    addr = (b.get("failed_addr") or "").lower()
    key = "limitdsn:%s:%s" % (addr, (b.get("date") or "")[:16])
    if sendguard._get(conn, key):
        return
    sendguard._set(conn, key, db.now_iso())
    hours = sendguard.opts(cfg)["limit_pause_h"]
    when = db.parse_ts(b.get("date")) or db.now()
    if streak and addr:
        _undo_bounce(conn, addr, b)
    # the pause counts from the notice, not from when Job Hunter read it (an old notice pauses nothing now)
    until_s = when.timestamp() + 3600 * float(hours)
    # a streak message goes out again only after Gmail's rolling day has passed (the account itself is held by the
    # normal pause and the rolling 24 h cap)
    retry_s = max(until_s, when.timestamp() + 24 * 3600) if streak else until_s
    if until_s > db.now().timestamp():
        sendguard.pause(conn, acct["address"], (until_s - db.now().timestamp()) / 3600.0,
                        "Gmail limit notice: " + (b.get("subject") or ""))
    counts["limit_notices"] = counts.get("limit_notices", 0) + 1
    if not addr:
        _cut_cap(conn, acct, when, counts)
        return
    # the message that hit the limit: sent from this account to this address within 15 minutes before the notice
    lo = (when - timedelta(minutes=15)).replace(microsecond=0).isoformat()
    hi = (when + timedelta(minutes=1)).replace(microsecond=0).isoformat()
    row = conn.execute("SELECT e.id, e.kind FROM emails e JOIN contacts c ON c.id=e.contact_id WHERE lower(trim(c.email))=?"
                       " AND e.status IN ('sent','bounced') AND e.sent_at>=? AND e.sent_at<=? ORDER BY e.sent_at DESC, e.id DESC"
                       " LIMIT 1", (addr, lo, hi)).fetchone()
    if row and until_s > db.now().timestamp() - 3 * 86400:
        conn.execute("UPDATE emails SET status='sending', queued=1, sender=?, next_try=?, error=? WHERE id=?",
                     (acct["address"], datetime.fromtimestamp(retry_s, db.IST).replace(microsecond=0).isoformat(),
                      "Gmail limit notice: sent again later", row["id"]))
    # the refused send is requeued first, so the cap below counts only what Gmail really accepted
    _cut_cap(conn, acct, when, counts)
    emit(LANE, "warning", "Gmail limit notice for %s (sent from %s): not a dead address%s"
         % (addr or "?", acct["address"], "; the message goes out again later" if row else ""), "warn",
         {"email": addr, "account": acct["address"]})


def _cut_cap(conn, acct, when, counts):
    from . import sendguard
    cap = sendguard.cut_cap_after_limit(conn, acct["address"], when)
    if cap:
        counts["cap_now"] = cap


def _undo_bounce(conn, addr, b):
    """A notice first stored as a dead-address bounce turns out to be an account-level failure: the contact is
    reachable again (unless another, real bounce exists) and the job goes back to 'contacted'."""
    for c in conn.execute("SELECT id, job_id FROM contacts WHERE lower(trim(email))=?", (addr,)).fetchall():
        hit = conn.execute("UPDATE replies SET kind='limit' WHERE contact_id=? AND kind='bounce' AND received_at=?",
                           (c["id"], b.get("date") or "")).rowcount
        if not hit:
            continue
        # _mark_bounce marked every sent message of the contact; the ones before this notice were delivered
        before = ((db.parse_ts(b.get("date")) or db.now()) - timedelta(minutes=15)).replace(microsecond=0).isoformat()
        conn.execute("UPDATE emails SET status='sent' WHERE contact_id=? AND status='bounced' AND sent_at<?",
                     (c["id"], before))
        if not conn.execute("SELECT 1 FROM replies WHERE contact_id=? AND kind='bounce'", (c["id"],)).fetchone():
            conn.execute("UPDATE contacts SET stop_nudges=0 WHERE id=?", (c["id"],))
            conn.execute("UPDATE jobs SET status='contacted', updated_at=? WHERE id=? AND status='bounced'",
                         (db.now_iso(), c["job_id"]))


def _account_streak(conn, account, bounces, quick_s=120, min_run=3) -> set:
    """Indexes of failure notices that are really the account being blocked, not dead addresses (28 Nov: 9 notices,
    each 0-1 s after its send, for 9 consecutive sends 4 minutes apart to 8 domains incl. gmail.com; Gmail refused
    with 5.4.5 right after). Rule: >= min_run consecutive sends from this account all failed within quick_s seconds,
    to >= 2 domains, and none of the notices says the mailbox does not exist."""
    quick = {}   # email id -> bounce index
    for j, b in enumerate(bounces):
        addr = (b.get("failed_addr") or "").lower()
        t = db.parse_ts(b.get("date"))
        if not addr or not t or b.get("dead"):
            continue
        lo = (t - timedelta(seconds=quick_s)).replace(microsecond=0).isoformat()
        hi = (t + timedelta(seconds=5)).replace(microsecond=0).isoformat()
        row = conn.execute("SELECT e.id FROM emails e JOIN contacts c ON c.id=e.contact_id WHERE lower(trim(c.email))=?"
                           " AND lower(COALESCE(e.sender,''))=? AND e.sent_at>=? AND e.sent_at<=?"
                           " ORDER BY e.sent_at DESC LIMIT 1", (addr, (account or "").lower(), lo, hi)).fetchone()
        if row:
            quick[row[0]] = j
    if len(quick) < min_run:
        return set()
    sends = conn.execute("SELECT e.id, lower(trim(c.email)) FROM emails e LEFT JOIN contacts c ON c.id=e.contact_id"
                         " WHERE lower(COALESCE(e.sender,''))=? AND e.sent_at IS NOT NULL AND COALESCE(e.queued,0)=0"
                         " AND e.status IN ('sent','bounced') ORDER BY e.sent_at, e.id",
                         ((account or "").lower(),)).fetchall()
    out, run = set(), []

    def close(run):
        doms = {(r[1] or "").split("@")[-1] for r in run}
        if len(run) >= min_run and len(doms) >= 2:
            out.update(quick[r[0]] for r in run)

    for r in sends:
        if r[0] in quick:
            run.append(r)
        else:
            close(run)
            run = []
    close(run)
    return out


def _limit_bursts(bounces) -> set:
    """Indexes of bounce notices that arrived in a burst (>= 5 within 3 minutes): Gmail's sending-limit failures."""
    ts = [(i, db.parse_ts(b.get("date"))) for i, b in enumerate(bounces)]
    out = set()
    for i, t in ts:
        if not t:
            continue
        near = [j for j, u in ts if u and abs((u - t).total_seconds()) <= 180]
        if len(near) >= 5:
            out.update(near)
    return out
