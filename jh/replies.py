"""Turn replies into scheduled interviews (architect review 2026-10-22).

classify(subject, text) -> category:
  interview     an interview is being set up (invite, slot, meeting link)
  call_request  they want to talk / ask for his number / availability
  assessment    a test, assignment or form to fill
  info_request  they ask for details (rate, CTC, notice, visa, location, updated resume)
  rejection     not moving forward
  ack           "thanks for applying / application received" (no human action needed)
  other         a human reply that is none of the above

For interview / call_request / info_request / assessment the app saves a ready-to-send DRAFT reply in his Gmail
Drafts (never sends it): his standard facts + two call windows that overlap US hours. He opens Gmail, checks it,
and presses Send.
"""
import re

CATEGORY_LABEL = {"interview": "Interview", "call_request": "Wants a call", "assessment": "Test / form",
                  "info_request": "Asks for details", "rejection": "Not moving forward", "ack": "Application received",
                  "other": "Reply"}
ACTION = ("interview", "call_request", "assessment", "info_request")

_REJECT = re.compile(r"unfortunately|not (?:be )?moving forward|decided to (?:move|proceed|go) (?:forward )?with other|"
                     r"position has been (?:filled|closed)|regret to inform|not (?:a )?(?:right )?fit|will not be progressing|"
                     r"not selected|no longer (?:open|considering)|(?:a )?(?:better|stronger|closer) (?:fit|match)|"
                     r"applications? from other (?:candidates|applicants)|decided not to (?:proceed|move forward)|"
                     r"(?:pursue|proceed with|go with) other (?:candidates|applicants)|"
                     # 14 Dec: Xoriant "Candidate should be based within USA which is mandatory" was not a rejection
                     r"(?:should|must|needs? to|has to|have to) be (?:based|located|residing|living) (?:in|within|out of) "
                     r"(?:the )?(?:usa?|u\.s\.a?\.?|united states|uk|united kingdom|europe|eu|canada|australia)\b|"
                     r"\b(?:usa?|us|uk) (?:citizens?|residents?|based candidates?|immigrants?) only\b|"
                     r"\bonly (?:for |open to )?(?:usa?|us|uk)[- ](?:citizens?|residents?|based)|"
                     # 26 Dec: Kriit "the CLM position is on hold ... I'll connect with you" was a call_request, and
                     # Radioactive "Non-profit cloud experience is mandatory" was 'other'; both are a no for now.
                     r"\b(?:is|are|was|has been|been|put|kept) (?:currently |now |temporarily )?on hold\b|"
                     r"\b(?:experience|exposure|certification|background) (?:is|was) (?:mandatory|compulsory|a must)\b", re.I)
_INTERVIEW = re.compile(r"\binterview(?:s|ing)?\b(?!\s+(?:prep|tips))|invite you to (?:a|an|the)\s+(?:call|meeting|discussion)|"
                        r"calendly\.com|teams\.microsoft\.com/(?:l/meetup|meet/)|microsoft teams meeting|zoom\.us/j/|meet\.google\.com|"
                        r"(?:schedule|book|pick) (?:a |your )?(?:time|slot)|time slots?|next round|technical round|"
                        r"hiring manager would like to (?:meet|speak)", re.I)
_ASSESS = re.compile(r"\bassessment\b|coding (?:test|challenge|exercise)|hackerrank|codility|testgorilla|take[- ]home|"
                     r"\bassignment\b|online test|fill (?:out|in) (?:this|the) (?:form|questionnaire)|candidate form|"
                     r"skills? (?:matrix|sheet)|google form|forms\.gle", re.I)
_CALL = re.compile(r"\b(?:quick|short|brief|phone|a) call\b|speak (?:with|to) you|talk (?:to|with) you|connect (?:with you|on a call)|"
                   r"(?:your|best) (?:phone|contact) number|tried (?:calling|to call|reaching)|call you|"
                   r"when (?:are you|would you be) (?:available|free)|your availability|good time to (?:talk|call)", re.I)
_INFO = re.compile(r"(?:share|send|attach) (?:me |us )?(?:a copy of )?(?:your )?(?:updated |latest )?(?:resume|cv)|"
                   r"update(?:d)? (?:resume|cv)|current (?:ctc|location|salary)|"
                   r"expected (?:ctc|rate|salary|compensation)|notice period|visa|work (?:authori[sz]ation|permit)|"
                   r"(?:hourly|bill|pay) rate|\bw-?2\b|\bc2c\b|\b1099\b|relocat|(?:share|send|provide) (?:the )?(?:below |following )?details|"
                   r"(?:are|r) you (?:open|available|comfortable|willing)|please confirm|let me know (?:if|your)", re.I)
_ACK = re.compile(r"thank(?:s| you) for (?:applying|your application|your interest)|application (?:has been )?received|"
                  r"we(?:'ve|’ve| have) received your (?:job )?application|received your (?:job )?application|"
                  # 3 Dec: INDI Staffing's "We've received your job application - Next Steps ... Thank you for submitting
                  # your application via LinkedIn. We've forwarded your details to our clients" was stored as a reply
                  r"thank(?:s| you) for submitting your application|forwarded your (?:details|profile|resume|cv) to",
                  re.I)


# Where the quoted history starts. 14 Dec: Outlook's "____ From: Akshay ... Sent:" block was scanned, so the words of
# our own nudge ("short call") turned Xoriant's location rejection into call_request and saved a call-offer draft.
_QUOTE = re.compile(r"^\s*(?:>|On .{0,200}wrote:|From:\s|-{2,}\s*Original Message|_{8,}|Sent from my |Get Outlook for )"
                    # 15 Dec: Gmail snippets are one line, so the Outlook block also counts mid-line
                    r"|_{8,}\s*From:\s|\bGet Outlook for (?:Android|iOS)",
                    re.I | re.M)


def own_text(text) -> str:
    """The sender's own words: everything before the first quoted-history marker (the whole text if that is empty)."""
    t = text or ""
    m = _QUOTE.search(t)
    head = t[:m.start()] if m else t
    return head if head.strip() else t


def classify(subject, text) -> str:
    blob = "%s\n%s" % (subject or "", own_text(text)[:3000])
    if _REJECT.search(blob):
        return "rejection"
    if _INTERVIEW.search(blob):
        return "interview"
    if _ASSESS.search(blob):
        return "assessment"
    if _CALL.search(blob):
        return "call_request"
    if _INFO.search(blob):
        return "info_request"
    if _ACK.search(blob):
        return "ack"
    return "other"


SLOTS = ("11:00 AM - 1:00 PM IST (Mon-Fri)",
         "7:00 PM - 10:00 PM IST, which is 9:30 AM - 12:30 PM US Eastern (Mon-Fri)")


def _first(name):
    n = (name or "").strip().split()
    return n[0].strip(",.").title() if n and "@" not in n[0] else "there"


def draft_text(category, name, company, role, india=False) -> str:
    """Plain-text draft reply in Akshay's voice. Short; he edits before sending."""
    hi = "Hi %s," % _first(name)
    what = (role or "the role").strip()
    if category == "interview":
        opening = ("Thank you for the invitation to interview for %s - I'm glad to move forward. If the time isn't fixed"
                   " yet, any of the windows below works for me; if you've already sent a slot or meeting link, I'll"
                   " accept it." % what)
    elif category == "call_request":
        opening = "Thanks for reaching out about %s - happy to talk. My number is +91 75664 42162, or send a meeting link." % what
    elif category == "assessment":
        opening = ("Thank you - I'll complete the assessment/form for %s and send it back within 24 hours. Please let me"
                   " know if there is a deadline." % what)
    else:
        opening = "Thank you for getting back to me about %s. Here are my details:" % what
    if india:
        facts = ["Location: India, fully remote", "Experience: 7+ years in Salesforce (Agentforce, CPQ, Apex/LWC, integrations), 11 certifications",
                 "Notice period: can join within 15 days", "Open to full-time remote or contract"]
    else:
        facts = ["Location: India, working US hours (remote)",
                 "Engagement: C2C through my company Trysyntx IT Solution Pvt. Ltd. (GST registered, USD invoices), or as you prefer",
                 "Rate: around USD 30/hour, flexible", "Availability: can start within 15 days",
                 "Experience: 7+ years in Salesforce (Agentforce in production, CPQ + SAP integration, Apex/LWC), 11 certifications"]
    body = [hi, "", opening, ""]
    if category in ("info_request", "call_request", "interview"):
        body += ["- " + f for f in facts] + [""]
    if category in ("interview", "call_request", "info_request"):
        body += ["I'm available for a call at:"] + ["- " + s for s in SLOTS] + \
                ["", "Or share a time that suits you and I'll make it work.", ""]
    body += ["Best regards,", "Akshay Kumar Verma", "+91 75664 42162 | linkedin.com/in/akshay-kumar-18565910a"]
    return "\n".join(body)


NOREPLY = re.compile(r"^(?:no-?reply|noreply|do-?not-?reply|notifications?|jobs-noreply|jobalerts?|alerts?|mailer|info|news|"
                     r"updates?|marketing|hello)[^@]*@", re.I)
NOISE_DOMAINS = ("linkedin.com", "indeed.com", "naukri.com", "glassdoor.com", "google.com", "accounts.google.com",
                 "salesql.com", "jobright.ai", "himalayas.app", "medium.com", "github.com")
_STOP = {"inc", "llc", "ltd", "limited", "pvt", "private", "corp", "corporation", "group", "global", "technologies",
         "technology", "solutions", "services", "consulting", "software", "systems", "the", "and", "company", "india",
         "labs", "digital", "infotech", "it", "tech",
         # generic words found inside many company names/domains ("cloudlabsit.com" is not "Vitim Cloud")
         "cloud", "clouds", "force", "sales", "salesforce", "data", "soft", "info", "infosolutions", "staffing",
         "talent", "people", "partners", "consultancy", "analytics", "enterprises", "ventures", "networks", "works",
         "remote", "jobs", "careers", "recruit", "recruiting", "hire", "hiring", "india", "usa", "inc."}


def company_tokens(company):
    """Distinctive lowercase tokens of a company name (>= 4 letters, not generic)."""
    toks = re.findall(r"[a-z0-9]+", (company or "").lower())
    return [t for t in toks if len(t) >= 4 and t not in _STOP]


_LEGAL = {"inc", "llc", "ltd", "limited", "pvt", "private", "corp", "corporation", "co", "plc", "gmbh", "the"}


def _name_words(company):
    """Lowercase words of the company's own name: the part before a comma or "(", without legal suffixes
    ("IDR, Inc." -> ["idr"], "Next Ventures" -> ["next", "ventures"], "Capgemini (via X)" -> ["capgemini"])."""
    head = re.split(r"[,(]", company or "", maxsplit=1)[0]
    return [w for w in re.findall(r"[a-z0-9]+", head.lower()) if w not in _LEGAL]


def match_company(msg, companies):
    """companies: [(job_id, company)] -> job_id whose company the inbound message is about, else None.

    18 Dec 2026: IDR's "take the next step" screening mail (idrrecruiting@idr-inc.com, an Easy Apply reply) went to
    the Next Ventures agency job: "IDR" has no token of 4+ letters, so its domain never matched, and Next Ventures'
    only distinctive token was the English word "next". Now the whole short name also matches a domain label
    ("idr" in idr-inc.com), and a name reduced to one token by the generic-word list must appear as a phrase
    ("next ventures"), not as a lone word."""
    frm = (msg.get("from_addr") or "").lower()
    dom = frm.split("@")[-1]
    labels = set(re.split(r"[.-]", dom))
    head = "%s\n%s" % (msg.get("subject") or "", (msg.get("text") or "")[:800])
    head_l = head.lower()
    best = None
    for jid, comp in companies:
        toks = company_tokens(comp)
        words = _name_words(comp)
        compact = "".join(words)
        if toks and any(t in dom for t in toks):
            return jid
        if len(compact) >= 3 and compact not in _STOP and (compact in labels or compact == "".join(dom.split(".")[:-1])):
            return jid
        if best is not None or not toks:
            continue
        if len(toks) == 1 and len(words) > 1 and len(toks[0]) <= 4:   # "next", "lean": common words
            if re.search(r"\b%s\b" % r"\W+".join(map(re.escape, words)), head_l):
                best = jid
        elif all(re.search(r"\b%s\b" % re.escape(t), head_l) for t in toks[:2]):
            best = jid
    return best


REMATCH_KEY = "inbound_rematch_v1"


def rematch_inbound(conn, days=7) -> list:
    """Once (18 Dec 2026): inbound replies of the last days matched again with today's match_company. A reply that
    now belongs to another applied job moves there (that job becomes 'replied' unless it is a rejection); the old job
    goes back to 'bounced'/'contacted'/'qualified' from its own emails when no other reply points at it."""
    try:
        if conn.execute("SELECT 1 FROM app_meta WHERE k=?", (REMATCH_KEY,)).fetchone():
            return []
        from datetime import timedelta
        from . import db
        from .followups import _applied_companies
        since = (db.today_ist() - timedelta(days=days)).isoformat()
        rows = conn.execute("SELECT id, job_id, from_addr, subject, snippet, category FROM replies"
                            " WHERE kind='inbound' AND received_at>=?", (since,)).fetchall()
        comps = _applied_companies(conn)
    except Exception:
        return []
    moved = []
    for r in rows:
        new = match_company({"from_addr": r["from_addr"], "subject": r["subject"], "text": r["snippet"]}, comps)
        if not new or new == r["job_id"]:
            continue
        conn.execute("UPDATE replies SET job_id=? WHERE id=?", (new, r["id"]))
        if r["category"] != "rejection":
            conn.execute("UPDATE jobs SET status='replied', updated_at=? WHERE id=?", (db.now_iso(), new))
        old = r["job_id"]
        if old and not conn.execute("SELECT 1 FROM replies WHERE job_id=? AND COALESCE(kind,'reply') IN"
                                    " ('reply','inbound')", (old,)).fetchone():
            st = [e["status"] for e in conn.execute("SELECT status FROM emails WHERE job_id=?", (old,))]
            back = "contacted" if "sent" in st else "bounced" if "bounced" in st else "qualified"
            conn.execute("UPDATE jobs SET status=?, updated_at=? WHERE id=? AND status='replied'",
                         (back, db.now_iso(), old))
        moved.append({"id": r["id"], "from": r["from_addr"], "old_job": old, "new_job": new})
    conn.execute("INSERT OR REPLACE INTO app_meta(k, v) VALUES(?, ?)", (REMATCH_KEY, str(len(moved))))
    return moved


RECLASS_KEY = "replies_reclass_v2"  # v2 (26 Dec): "on hold", "X experience is mandatory"


def reclassify_stored(conn) -> list:
    """Once: stored replies that today's classifier calls a rejection become 'rejection' (15 Dec 2026).

    Before 6bb6c66 our own quoted nudge ("short call") made Xoriant's "should be based within USA" a call_request, and
    the daily self-check then told Akshay to call back. Only rows that now read as a rejection change (snippets are
    short, so other categories are left alone). A saved reply draft for such a row is no longer counted (draft=0);
    the returned list names those, so the draft can be deleted from Gmail Drafts by hand."""
    try:
        if conn.execute("SELECT 1 FROM app_meta WHERE k=?", (RECLASS_KEY,)).fetchone():
            return []
        rows = conn.execute("SELECT id, from_addr, subject, snippet, category, draft FROM replies"
                            " WHERE COALESCE(kind,'reply') IN ('reply','inbound')"
                            " AND COALESCE(category,'') != 'rejection'").fetchall()
    except Exception:                      # older DB without these columns
        return []
    changed = []
    for r in rows:
        if classify(r["subject"], r["snippet"]) == "rejection":
            conn.execute("UPDATE replies SET category='rejection', draft=0 WHERE id=?", (r["id"],))
            changed.append({"id": r["id"], "from": r["from_addr"], "was": r["category"], "had_draft": bool(r["draft"])})
    conn.execute("INSERT OR REPLACE INTO app_meta(k, v) VALUES(?, ?)", (RECLASS_KEY, str(len(changed))))
    return changed
