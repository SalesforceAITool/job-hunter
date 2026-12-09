"""6 Dec daily review:
* The AI fallback search (LinkedIn's public list unreadable) came 2 h after the last good check but searched only
  the past hour (f_TPR=r3600): jobs posted in the hour after that check were never searched. Now the window covers
  the whole gap, and the hourly gate counts only searches that really started.
* The daily report retried every 30 min for 12 h while Gmail sat at its cap: it now waits for the first free slot.
"""
import time
import unittest
from datetime import timedelta

from test_backend_helpers import TempData
from test_nov11_only_new import FakeList
from jh import config, db, engine, report, sendguard, watch

ACC = "jobs.one@example.com"


class FallbackWindowTests(TempData, unittest.TestCase):
    def setUp(self):
        super().setUp()
        cfg = config.load()
        cfg["li_fast"] = dict(cfg["li_fast"], every_min=10, start_hour=0, end_hour=24, lanes=["easy_apply"],
                              gap_after_min=0, per_run=5)
        config.save(cfg)
        self.calls, self.lst = [], FakeList()
        self.w = watch.Watcher(None, start_run=lambda trig, **k: self.calls.append(k) or len(self.calls),
                               probe_fetch=self.lst, sleep=lambda s: None)

    def tick(self, t):
        self.w.state["next_li_fast"] = 0
        return self.w.li_fast_tick(self.conn, t, local_hour=12)

    def test_window_helper(self):
        self.assertEqual(engine.li_fast_window(), "r3600")
        self.assertEqual(engine.li_fast_window(1800), "r3600")             # never under the interval
        self.assertEqual(engine.li_fast_window(7800), "r8100")             # rounded up to 15 min
        self.assertEqual(engine.li_fast_window(10 * 86400), "r86400")      # at most a day
        self.assertEqual(engine.li_fast_window("x"), "r3600")

    def test_first_fallback_after_a_good_check_covers_the_gap(self):
        t0 = time.time()
        self.tick(t0)                                   # good check, nothing new: no run
        self.assertEqual(self.calls, [])
        self.lst.status = 429
        self.assertIsNone(self.tick(t0 + 3600))         # under PROBE_WAIT_S: just wait
        self.tick(t0 + watch.PROBE_WAIT_S + 300)        # fallback AI search
        kw = self.calls[-1]
        self.assertGreaterEqual(kw["fast_window"], watch.PROBE_WAIT_S + 300)
        self.assertNotIn("targets", kw)
        # an hour later: the window covers the time since that search, not since the good check
        self.tick(t0 + watch.PROBE_WAIT_S + 300 + 3700)
        self.assertLess(self.calls[-1]["fast_window"], 3700 + 700)

    def test_prompt_uses_the_window(self):
        cfg = dict(config.load(), _li_fast=True, _li_fast_window=7800)
        t = engine.compose_system_prompt("easy_apply", str(engine.PROMPTS_DIR / "easy_apply.md"), 1, li_fast=5,
                                         prof_cfg=cfg)
        self.assertIn("f_TPR=r8100", t)
        self.assertNotIn("f_TPR=r3600", t)

    def test_refused_start_does_not_use_up_the_hour(self):
        self.lst.status = 429
        refused = watch.Watcher(None, start_run=lambda trig, **k: None, probe_fetch=self.lst, sleep=lambda s: None)
        refused._start = lambda *a, **k: None           # e.g. the Job Hunter Chrome is not connected
        refused.state["next_li_fast"] = 0
        refused.li_fast_tick(self.conn, time.time(), local_hour=12)
        self.assertFalse(refused.state.get("ai_search_at"))


class ReportWaitTests(TempData, unittest.TestCase):
    def setUp(self):
        super().setUp()
        report._next_try["at"] = 0.0

    def _cfg(self):
        return dict(self.cfg, email={"backend": "smtp", "address": ACC, "app_password": "a" * 16,
                                     "verify_recipients": False})

    def _send(self, hours_ago):
        t = (db.now() - timedelta(hours=hours_ago)).replace(microsecond=0).isoformat()
        self.conn.execute("INSERT INTO emails (kind, status, sent_at, sender, queued) VALUES ('initial','sent',?,?,0)",
                          (t, ACC))

    def test_next_free_is_when_the_oldest_send_ages_out(self):
        cfg = self._cfg()
        cap = sendguard.daily_cap(self.conn, cfg, sendguard.accounts(cfg)[0])
        self.assertEqual(sendguard.next_free(self.conn, cfg), 0.0)
        for i in range(cap):
            self._send(20 - i * 0.1)
        nf = sendguard.next_free(self.conn, cfg)
        self.assertAlmostEqual(nf, time.time() + 4 * 3600, delta=120)

    def test_report_waits_for_the_free_slot(self):
        cfg = self._cfg()
        cap = sendguard.daily_cap(self.conn, cfg, sendguard.accounts(cfg)[0])
        for i in range(cap):
            self._send(20 - i * 0.1)
        orig = report.send
        report.send = lambda conn, cfg, *a, **k: {"ok": False, "error": "no Gmail account can send right now (cap)"}
        orig_due = report.due
        report.due = lambda conn, cfg, now_dt=None: (db.now() - timedelta(days=1), db.now())
        try:
            now = time.time()
            report.tick(self.conn, cfg, now_s=now)
            self.assertGreater(report._next_try["at"], now + 3 * 3600)
            self.assertIsNone(report.tick(self.conn, cfg, now_s=now + 1800))
        finally:
            report.send, report.due = orig, orig_due
            report._next_try["at"] = 0.0


if __name__ == "__main__":
    unittest.main()
