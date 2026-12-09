# Job Hunter daily check log

Newest first. Written by the daily check (docs/DAILY_CHECK.md).

## 2026-12-09 (setup)
- Found: the Dell laptop sends from akshay.verma2784@gmail.com and its emails do not go out; no daily report reached
  akshay.verma0031@gmail.com in the last 14 days.
- Done (build 2026-12-09.1): config migration makes 0031 the application email, sending Gmail and report address
  (2784 kept, switched off); Job Hunter locked to the laptop it starts on (run_host); daily report lists problems and
  ends with a `JH-HEALTH` line; the laptop pulls fixes from GitHub every hour.
- Akshay must: enter the Gmail app password of akshay.verma0031 in Job Hunter → Settings → Email (once).
- Verify tomorrow: a daily report arrived in 0031 with a `JH-HEALTH` line and `host` = the Dell; emails sent > 0.
