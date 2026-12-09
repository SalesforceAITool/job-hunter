# Job Hunter daily check (self-improving loop)

Akshay, 9 Dec: "every day check the progress; if anything is blocking, fix it the next day. If email is not sending,
find another way. If LinkedIn or a portal is not working, find what is blocking and why I am not getting interview
calls. Build a self-improving system."

**Where it runs (9 Dec, later):** on the Dell laptop itself. Job Hunter starts Claude Code once a day at 7 AM IST
(`jh/doctor.py`, instructions in `engine/prompts/doctor.md`), with the full database instead of only the report
email. It fixes code on the laptop, commits locally, and its answer goes into the next daily report. Settings →
Daily report → "Run self-check now" starts one by hand. The steps below are the same job done from a cloud session
(kept as a fallback; the cloud schedule is switched off so the two never fix the same thing twice).

## How the loop works

1. **Dell laptop, 23:00 IST**: Job Hunter emails its daily report to akshay.verma0031@gmail.com
   (subject `Job Hunter <day>: N applied ...`). The last line of the plain text is `JH-HEALTH {json}`: build, laptop
   name, counts, sending accounts, reply types, minutes the app was off, and the problems it hit (grouped).
2. **Next morning (cloud)**: the daily check reads that report and the inbox, finds what blocked applications,
   emails or interviews, fixes what can be fixed in code, and pushes the fix to `main`.
3. **Dell laptop, within the hour**: Job Hunter pulls `main` from GitHub by itself (`jh/selfupdate.git_pull_tick`,
   only when the app folder is a git checkout and no run is going) and restarts into the new build.
4. The check writes what it found and did to `docs/DAILY_CHECK_LOG.md`, so the next day starts from there and a
   fix that did not work is noticed.

## Steps for the daily check

1. Read `docs/DAILY_CHECK_LOG.md` (last 7 entries): what was fixed, what was waiting on Akshay, what to verify today.
2. Gmail (connector), last 30 h:
   - `subject:"Job Hunter" from:me newer_than:2d` — the latest daily report. Parse the `JH-HEALTH` line.
     **No report** = a blocker in itself: the laptop was off/asleep, the app was closed, or no Gmail account could
     send (no app password for 0031 yet). Say which is most likely from the last report you have.
     `JH-HEALTH.git_checkout` false = the laptop cannot pull fixes by itself: ask Akshay to run the one-time
     setup in docs/LAPTOP_GIT_SETUP.md (until then, fixes reach the laptop only when someone copies them).
   - Recruiter replies, interview invites, assessments, rejections (`newer_than:2d -from:me`, skip newsletters,
     LinkedIn job alerts and Google security mail).
   - Bounces and limits: `from:mailer-daemon OR subject:"Delivery Status Notification" newer_than:2d`.
   - LinkedIn / portal account mail: `from:linkedin.com (security OR verify OR restricted) newer_than:2d`.
3. Decide, for each problem in `JH-HEALTH.problems` and each signal above:
   - **Code can fix it** (a lane keeps failing the same way, a form question is not answered, a portal changed, the
     outbox stalls, a report counts wrong, few applications because filters drop good jobs, replies not detected):
     find the cause in the code and prompts, fix it, add a test, bump `BUILD` in `jh/__init__.py`.
   - **Needs Akshay** (Gmail app password, LinkedIn signed out or captcha, Chrome / Claude extension not connected,
     laptop off, Claude login expired, a form question only he can answer): list it with the exact step.
   - **Not getting interview calls**: compare applications vs replies over the last 7 days (by source, role, region).
     If a source gives nothing for a week, or most replies are rejections for one reason (US work authorization,
     years, onsite), propose the change to screening or targeting. Changes to `RULES.md` (who to apply to) are
     proposals for Akshay, never made by the check itself.
4. Run `python -m pytest -q -p no:cacheprovider tests`. Push to `main` only when no test that passed on `main`
   before your change fails now. Commit message: `Daily check <date>: <what>`. Never skip or delete a test.
5. Append to `docs/DAILY_CHECK_LOG.md`: date, the report's numbers, problems found, what was fixed (commit), what
   Akshay must do, what to verify tomorrow. Commit it with the fix.
6. Email Akshay (Gmail connector, to akshay.verma0031@gmail.com only), subject `Job Hunter daily check <date>`,
   short Roman Hinglish: yesterday's numbers, interview / reply news first, what was fixed, and at most 3 things he
   must do (each one line, exact steps).

## Never

- Never email recruiters, apply to jobs, or click anything on LinkedIn from the check. It only reads Gmail and
  changes code.
- Never handle, ask for, store or print passwords, app passwords, API keys or tokens.
- Never change `RULES.md` screening rules, the daily budget, or sending caps upward without Akshay's yes.
- Never put personal details (salary, phone, account IDs) in the repo: it is public.
- Never run Job Hunter on another laptop: `run_host` in config.json locks it to the Dell (`jh/hostlock.py`).
