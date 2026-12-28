"""28 Dec daily review:
* the 26 Dec 23:00 report waited for the Gmail cap until 27 Dec 22:19 and went out titled "Sun 27 Dec"; at 23:00 the
  27 Dec slot sent a second "Sun 27 Dec" report covering 41 minutes. A day's report now goes out once.
* the daily report is sent with mailer.send (no emails row), so the rolling Gmail cap did not count it although
  Gmail does. Its send time is now counted in sent_today and next_free.
"""
import json
import unittest
from datetime import datetime, timedelta

from test_backend_helpers import TempData
from jh import config, db, report, sendguard

ACC = "jobs.one@example.com"


def ist(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=db.IST)


class ReportOncePerDay(TempData, unittest.TestCase):
    def setUp(self):
        super().setUp()
        report._next_try["at"] = 0.0
        cfg = config.load()
        cfg["email"]["address"] = "apply@example.com"
        config.save(cfg)

    def _sent(self):
        d = self.data / "outbox"
        return len(list(d.glob("*.eml"))) if d.exists() else 0

    def test_late_report_counts_for_its_own_day(self):
        cfg = config.load()
        self.conn.execute("INSERT INTO app_meta (k, v) VALUES (?, ?)", (report.META_KEY, "2026-12-25T23:00:00+05:30"))
        self.conn.execute("INSERT INTO runs (started_at, status, trigger, stats_json) VALUES (?, 'done', 'auto', '{}')",
                          ("2026-12-27T10:00:00+05:30",))
        res = report.tick(self.conn, cfg, now_dt=ist(2026, 12, 27, 22, 19), now_s=1)     # 26 Dec slot, held back
        self.assertTrue(res["ok"], res)
        self.assertIn("27 Dec", res["subject"])
        self.assertEqual(self._sent(), 1)
        self.assertIsNone(report.tick(self.conn, cfg, now_dt=ist(2026, 12, 27, 23, 0), now_s=2))
        self.assertIsNone(report.tick(self.conn, cfg, now_dt=ist(2026, 12, 28, 9, 0), now_s=3))
        self.assertEqual(self._sent(), 1)
        self.assertEqual(report.due(self.conn, cfg, now_dt=ist(2026, 12, 28, 23, 0))[0], ist(2026, 12, 27, 22, 19))

    def test_normal_day_unchanged(self):
        cfg = config.load()
        self.conn.execute("INSERT INTO app_meta (k, v) VALUES (?, ?)", (report.META_KEY, "2026-12-26T23:00:00+05:30"))
        self.assertTrue(report.tick(self.conn, cfg, now_dt=ist(2026, 12, 27, 23, 0), now_s=1)["ok"])
        self.assertTrue(report.tick(self.conn, cfg, now_dt=ist(2026, 12, 28, 23, 1), now_s=2)["ok"])
        self.assertEqual(self._sent(), 2)


class ReportCountsInCap(TempData, unittest.TestCase):
    def _cfg(self):
        return dict(self.cfg, email={"backend": "smtp", "address": ACC, "app_password": "a" * 16,
                                     "verify_recipients": False})

    def _row(self, i, hours_ago):
        jid = self.conn.execute("INSERT INTO jobs (company, role, status) VALUES (?,?, 'contacted')",
                                ("Co%d" % i, "Salesforce Developer")).lastrowid
        cid = self.conn.execute("INSERT INTO contacts (job_id, email) VALUES (?,?)",
                                (jid, "r%d@co%d.example" % (i, i))).lastrowid
        t = (db.now() - timedelta(hours=hours_ago)).replace(microsecond=0).isoformat()
        self.conn.execute("INSERT INTO emails (job_id, contact_id, kind, status, sent_at, sender, queued)"
                          " VALUES (?,?,?,?,?,?,0)", (jid, cid, "nudge1", "sent", t, ACC))

    def test_report_counts_in_rolling_window(self):
        for i in range(3):
            self._row(i, hours_ago=2 + i)
        self.assertEqual(sendguard.sent_today(self.conn, ACC), 3)
        sendguard.note_report(self.conn, ACC, (db.now() - timedelta(hours=1)).replace(microsecond=0).isoformat())
        self.assertEqual(sendguard.sent_today(self.conn, ACC), 4)
        self.assertEqual(sendguard._sent_since(self.conn, ACC, 24, kinds=("nudge1", "nudge2")), 3)  # not a nudge
        sendguard.note_report(self.conn, ACC, (db.now() - timedelta(hours=25)).replace(microsecond=0).isoformat())
        self.assertEqual(sendguard.sent_today(self.conn, ACC), 3)                   # aged out

    def test_next_free_sees_the_report(self):
        cfg = self._cfg()
        self.conn.execute("INSERT OR REPLACE INTO app_meta (k, v) VALUES (?, ?)",
                          ("mail_capcut:" + ACC, json.dumps({"cap": 3, "set": db.now().timestamp() - 3600,
                                                             "until": db.now().timestamp() + 6 * 86400})))
        self.conn.execute("INSERT OR REPLACE INTO app_meta (k, v) VALUES (?, ?)", ("mail_capcut_init:" + ACC, db.now_iso()))
        self.conn.execute("INSERT OR REPLACE INTO app_meta (k, v) VALUES (?, ?)",
                          ("mail_first:" + ACC, (db.now() - timedelta(days=60)).isoformat()))
        self._row(1, hours_ago=5)
        self._row(2, hours_ago=4)
        cap = sendguard.daily_cap(self.conn, cfg, sendguard.accounts(cfg)[0])
        self.assertEqual(cap, 3)
        self.assertEqual(sendguard.next_free(self.conn, cfg), 0.0)
        sendguard.note_report(self.conn, ACC)
        self.assertGreater(sendguard.next_free(self.conn, cfg), 0.0)
        acct, _why = sendguard.pick(self.conn, cfg, ignore_gap=True)
        self.assertIsNone(acct)


if __name__ == "__main__":
    unittest.main()
