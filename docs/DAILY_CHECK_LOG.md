# Job Hunter daily check log

Newest first. Written by the daily check (docs/DAILY_CHECK.md).

## 2026-12-15 (laptop check)
- Numbers: applied 2 (Easy Apply 2, portals 0), emails 0 (follow-ups 12), replies 1 (Xoriant call_request, 14 Dec
  11:29), not sent 19 (all were nudges queued in the outbox, none failed), AI $14.45, off 543 min.
- Problems: Job Hunter Chrome (d53a08f8) not connected the whole day: posts, linkedin_jobs, easy_apply, jobright,
  portal, board_apply, himalayas all ended early (33 lane errors, 34 "Chrome lanes wait 120 min"). So 0 first emails
  for 4 days running (posts lane finds them). Outbox: 51 nudges queued (37 nudge1, 14 nudge2), 0 first emails;
  only 2784 sends (12 today = its cap), 0031 still not a sending account. Yesterday's self-check crashed on
  Row.get; d3b5502 fixed it and today's check ran, so that fix works. Laptop off/asleep about 9 h.
  Working tree on the Dell differs from HEAD (docs/, RULES.md, .gitignore and 3 test files missing, 7 tests are
  older copies): about 30 of those old local tests fail; not touched, and not committed.
- Fixed: jh/report.py: a mail still queued in the outbox (status 'sending', queued=1) is no longer listed under
  "Emails that did NOT go out"; JH-HEALTH gets "outbox" (count waiting). Test in tests/test_nov11_daily_report.py
  (build 2026-12-15.1).
- Akshay must: reply to / call Sameer at Xoriant (CPQ Developer, call request 14 Dec); open Chrome in the
  akshay.verma0031 profile with the Claude extension signed in and LinkedIn logged in, keep the laptop awake;
  add the 0031 Gmail app password in Settings -> other Gmail accounts (doubles the daily sends, outbox has 51).
- Proposals: 7 days: 8 applications (5 India, 2 US, 1 world), 4 first emails, 1 real reply (Xoriant, from an
  email). Emails get the replies; with one 12/day account the outbox is all nudges. Consider fewer nudge2s (or
  nudge2 only for outside-India threads) so first emails get slots once Chrome is back. Akshay's decision.
- Verify tomorrow: JH-HEALTH build 2026-12-15.1, "outbox" present, not_sent counts only real failures; Chrome
  lanes run (applied > 2, emails > 0).

## 2026-12-10 (cloud review of the 9 Dec report, build 2026-12-10.1)
- Numbers (9 Dec 09:47-23:00): applied 0, first emails 0, follow-ups 4, replies 0, not sent 23 ("still being sent"),
  outbox 61 waiting, AI $0 over 22 runs, laptop off 5 h 13 min. All time: 62 Easy Apply, 205 emails, 103 replies
  (12 interview, 11 info request, 2 call request).
- Problems: Claude login on the Dell still expired at 23:00 (34+ lane failures) — the one blocker for applying.
  Only 2784 sends (cap 8/day) while 61 emails wait: 0031 app password still missing. Report showed build .2 with
  git_checkout true although .3 was on main, so the hourly pull did not work (reason unknown).
- Fixed: info-level "agencies skipped" no longer listed as a problem; JH-HEALTH.git_pull shows the last pull result.
- Akshay must: `claude auth login` on the Dell; 0031 app password in Settings.
- Verify tomorrow: ai_usd > 0 and applied > 0; build >= 2026-12-10.1 on the Dell; git_pull says "updated" or why not.

## 2026-12-09 (self-check moves to the laptop, build 2026-12-09.3)
- Done: jh/doctor.py — every day at 7 AM IST (and Settings → Daily report → "Run self-check now") Job Hunter starts
  Claude Code on the Dell with engine/prompts/doctor.md and a context file from the database; code + database are
  snapshotted first and code that no longer imports is put back. The cloud schedule is switched off.
- Needs on the Dell: this build copied there (the laptop is not a git checkout) and `claude auth login` done — the
  self-check uses the same Claude login as the AI lanes.
- Verify tomorrow: a "Daily self-check" section in the report and an entry "(laptop check)" in this log.

## 2026-12-09 (daily review, build 2026-12-09.2)
- Found: Claude login on the Dell expired 8 Dec ~10:07 IST, every AI lane fails at $0 since (0 applications, 0 first
  emails in 24 h). Laptop off 8 Dec 18:07 to 9 Dec 09:57. Job Hunter Chrome (d53a08f8) not connected. 2784 does send
  (4 nudges accepted today, cap 8). Build 2026-12-09.1 would have stopped ALL email: 0031 main with no app password,
  2784 off. The laptop is not a git checkout, so the hourly pull does nothing.
- Done: 741944e (0031 switch waits for its app password; 2784 keeps sending; new mail only from the main account),
  4a1607c (queued Easy Apply jobs keep their 2-day window while the engine is stopped). Deployed by copy, takeover 11:51.
- Akshay must: `claude auth login` on the Dell; open the Job Hunter Chrome; add the 0031 app password in Settings ->
  other Gmail accounts; optional: docs/LAPTOP_GIT_SETUP.md.
- Verify tomorrow: AI runs cost > $0 again; "Easy Apply queue: N jobs kept fresh" event; report arrived in 0031.

## 2026-12-09 (setup)
- Found: the Dell laptop sends from akshay.verma2784@gmail.com and its emails do not go out; no daily report reached
  akshay.verma0031@gmail.com in the last 14 days.
- Done (build 2026-12-09.1): config migration makes 0031 the application email, sending Gmail and report address
  (2784 kept, switched off); Job Hunter locked to the laptop it starts on (run_host); daily report lists problems and
  ends with a `JH-HEALTH` line; the laptop pulls fixes from GitHub every hour.
- Akshay must: enter the Gmail app password of akshay.verma0031 in Job Hunter → Settings → Email (once).
- Verify tomorrow: a daily report arrived in 0031 with a `JH-HEALTH` line and `host` = the Dell; emails sent > 0.
