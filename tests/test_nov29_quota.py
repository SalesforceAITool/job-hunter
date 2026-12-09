"""29 Nov daily review:
* Gmail answered 550 after the app counted only 11 sends: attempts put back in the outbox after a Gmail limit notice
  (queued=1) dropped out of the rolling 24 h count although Gmail had counted them;
* 18 queued nudges would take the young account's whole 12/24 h quota, so posts/agencies never got a slot.
"""
import time
import unittest
from datetime import timedelta

from test_backend_helpers import TempData
from jh import config, db, outbox, runner, sendguard, watch

ACC = "jobs.one@example.com"


class QuotaTests(TempData, unittest.TestCase):
    def _row(self, i, kind="initial", hours_ago=2, queued=0, status="sent", error=None):
        jid = self.conn.execute("INSERT INTO jobs (company, role, status) VALUES (?,?, 'contacted')",
                                ("Co%d" % i, "Salesforce Developer")).lastrowid
        cid = self.conn.execute("INSERT INTO contacts (job_id, email) VALUES (?,?)",
                                (jid, "r%d@co%d.example" % (i, i))).lastrowid
        t = (db.now() - timedelta(hours=hours_ago)).replace(microsecond=0).isoformat()
        return self.conn.execute("INSERT INTO emails (job_id, contact_id, kind, status, sent_at, sender, queued, error)"
                                 " VALUES (?,?,?,?,?,?,?,?)", (jid, cid, kind, status, t, ACC, queued, error)).lastrowid

    def test_limit_notice_requeue_still_counts(self):
        self._row(1)
        self._row(2, status="sending", queued=1, error="Gmail limit notice: sent again later")
        self.assertEqual(sendguard.sent_today(self.conn, ACC), 2)

    def test_plain_queued_rows_do_not_count(self):
        self._row(1, status="sending", queued=1)                       # waiting, never handed to Gmail
        self._row(2, status="sending", queued=1, error="SMTP send failed: (550, b'5.4.5 Daily user sending limit')")
        self.assertEqual(sendguard.sent_today(self.conn, ACC), 0)

    def test_old_limit_requeue_outside_window(self):
        self._row(1, status="sending", queued=1, error="Gmail limit notice: sent again later", hours_ago=30)
        self.assertEqual(sendguard.sent_today(self.conn, ACC), 0)

    def test_nudges_get_half_the_quota_and_new_mail_the_rest(self):
        cfg = dict(self.cfg, email={"backend": "smtp", "address": ACC, "app_password": "a" * 16,
                                    "verify_recipients": False, "daily_cap": 12})
        for i in range(6):
            self._row(10 + i, kind="nudge1", hours_ago=5)                  # 6 nudges already went out today
        self.assertFalse(sendguard.nudge_room(self.conn, cfg, sendguard.accounts(cfg)[0]))
        nid = self._row(30, kind="nudge1", status="sending", queued=1)
        self.conn.execute("UPDATE emails SET sent_at=NULL, in_reply_to='<o@x>' WHERE id=?", (nid,))
        sent = []

        def send(c, to, *a, **k):
            sent.append(to)
            return "<m@x>"
        res = outbox.tick(self.conn, cfg, send_fn=send)
        self.assertIn("half", res.get("waiting", ""))
        self.assertEqual(sent, [])
        iid = self._row(31, kind="initial", status="sending", queued=1)
        self.conn.execute("UPDATE emails SET sent_at=NULL WHERE id=?", (iid,))
        self.assertEqual(outbox.tick(self.conn, cfg, send_fn=send), {"sent": iid})   # new email still goes


class AgencyRetryTests(TempData, unittest.TestCase):
    def test_blocked_agencies_look_again_in_15_min_not_2_h(self):
        cfg = config.load()
        cfg["focus_linkedin"] = True
        cfg["li_fast"] = dict(cfg.get("li_fast") or {}, on=False)
        cfg["agencies"] = dict(cfg.get("agencies") or {}, daily_cap=15, every_min=120, start_hour=13, end_hour=24)
        cfg["email"]["backend"] = "file"
        config.save(cfg)
        calls = []
        w = watch.Watcher(None, start_run=lambda trig, **k: calls.append((trig, k["lanes"])) or len(calls))
        w.state["next_focus_followups"] = time.time() + 86400        # follow-ups not due
        free = [False]
        w.can_send = lambda conn, cfg: free[0]
        orig = runner.is_running
        runner.is_running = lambda: False
        try:
            now = time.time()
            self.assertIsNone(w.auto_lanes_tick(self.conn, now, local_hour=14))           # Gmail paused
            n = self.conn.execute("SELECT COUNT(*) FROM events WHERE lane='agencies' AND message LIKE"
                                  " 'Agency pitches waiting%'").fetchone()[0]
            self.assertEqual(n, 1)
            free[0] = True
            w.auto_lanes_tick(self.conn, now + 16 * 60, local_hour=14)
            self.assertEqual(calls[-1], ("auto", ["agencies"]))
        finally:
            runner.is_running = orig


if __name__ == "__main__":
    unittest.main()
