"""4 Dec daily review:
* Gmail refused the 12th send in 24 h on 3 Dec (after 11 accepted) and the 7th on 30 Nov, while the app allowed 12,
  and the warm-up ending on 4 Dec would have raised it to 25: after a limit notice the cap follows what Gmail
  accepted, for 7 days.
"""
import unittest
from datetime import timedelta

from test_backend_helpers import TempData
from jh import db, followups, sendguard

ACC = "jobs.one@example.com"


class CapCutTests(TempData, unittest.TestCase):
    def _row(self, i, hours_ago, status="sent", queued=0, error=None, minutes_ago=0):
        jid = self.conn.execute("INSERT INTO jobs (company, role, status) VALUES (?,?, 'contacted')",
                                ("Co%d" % i, "Salesforce Developer")).lastrowid
        cid = self.conn.execute("INSERT INTO contacts (job_id, email) VALUES (?,?)",
                                (jid, "r%d@co%d.example" % (i, i))).lastrowid
        t = (db.now() - timedelta(hours=hours_ago, minutes=minutes_ago)).replace(microsecond=0).isoformat()
        return self.conn.execute("INSERT INTO emails (job_id, contact_id, kind, status, sent_at, sender, queued, error)"
                                 " VALUES (?,?,?,?,?,?,?,?)", (jid, cid, "initial", status, t, ACC, queued, error)).lastrowid

    def _cfg(self):
        return dict(self.cfg, email={"backend": "smtp", "address": ACC, "app_password": "a" * 16,
                                     "verify_recipients": False})

    def test_notice_lowers_cap_to_accepted_minus_one(self):
        for i in range(8):
            self._row(i, hours_ago=10 + i)
        when = db.now() - timedelta(hours=1)
        self.assertEqual(sendguard.cut_cap_after_limit(self.conn, ACC, when), 7)
        acct = sendguard.accounts(self._cfg())[0]
        self.assertEqual(sendguard.daily_cap(self.conn, self._cfg(), acct), 7)

    def test_later_notices_of_same_lockout_do_not_cascade(self):
        for i in range(8):
            self._row(i, hours_ago=20 + i * 0.3)
        first = db.now() - timedelta(hours=3)
        self.assertEqual(sendguard.cut_cap_after_limit(self.conn, ACC, first), 7)
        later = db.now() - timedelta(hours=2)          # old sends aged out meanwhile, still the same lockout
        self.assertEqual(sendguard.cut_cap_after_limit(self.conn, ACC, later), 7)

    def test_floor_and_expiry(self):
        when = db.now() - timedelta(days=8)            # notice older than the cut window: nothing changes
        self.assertEqual(sendguard.cut_cap_after_limit(self.conn, ACC, when), 0)
        self.assertEqual(sendguard.cut_cap_after_limit(self.conn, ACC, db.now()), sendguard.CAPCUT_MIN)

    def test_warmup_end_does_not_raise_cap_after_notice(self):
        self.conn.execute("INSERT OR REPLACE INTO app_meta (k, v) VALUES (?, ?)",
                          ("mail_first:" + ACC, (db.now() - timedelta(days=10)).isoformat()))
        acct = sendguard.accounts(self._cfg())[0]
        self.assertEqual(sendguard.daily_cap(self.conn, self._cfg(), acct), 25)   # old account, no notice
        for i in range(11):
            self._row(i, hours_ago=5 + i)
        sendguard.cut_cap_after_limit(self.conn, ACC, db.now() - timedelta(minutes=30))
        self.assertEqual(sendguard.daily_cap(self.conn, self._cfg(), acct), 10)

    def test_backfill_from_stored_notices_once(self):
        for i in range(11):
            self._row(i, hours_ago=22 + i * 0.1)
        lim = "Gmail limit notice: sent again later"
        self._row(50, hours_ago=20, status="sending", queued=1, error=lim)          # first refused of the lockout
        self._row(51, hours_ago=19, status="sending", queued=1, error=lim)
        self.assertEqual(sendguard.cap_cut(self.conn, ACC), 10)
        self.conn.execute("DELETE FROM app_meta WHERE k=?", ("mail_capcut:" + ACC,))
        self.assertIsNone(sendguard.cap_cut(self.conn, ACC))                         # derived only once

    def test_mark_limit_sets_the_cut(self):
        for i in range(6):
            self._row(i, hours_ago=3 + i)
        when = db.now() - timedelta(minutes=5)
        counts = {}
        followups._mark_limit(self.conn, self._cfg(), {"address": ACC},
                              {"failed_addr": "x@y.example", "date": when.isoformat(), "subject": "DSN"},
                              lambda *a, **k: None, counts)
        self.assertEqual(counts.get("cap_now"), 5)
        self.assertEqual(sendguard.cap_cut(self.conn, ACC), 5)


if __name__ == "__main__":
    unittest.main()
