"""27 Dec daily review:
* when a 7-day Gmail cap cut ended, the cap jumped straight back to 25 and Gmail refused again within days (6, 15 and
  26 Dec). The cap now climbs back by one per day on which the account really sent.
* followups read the limit notices newest first, so the cut was set from the last notice of a lockout and counted
  the earlier refused sends as accepted. Now oldest first, and the refused send is requeued before the cut.
"""
import json
import unittest
from datetime import timedelta

from test_backend_helpers import TempData
from jh import db, followups, sendguard

ACC = "jobs.one@example.com"


class CapStepTests(TempData, unittest.TestCase):
    def _row(self, i, hours_ago, status="sent", error=None, email=None):
        jid = self.conn.execute("INSERT INTO jobs (company, role, status) VALUES (?,?, 'contacted')",
                                ("Co%d" % i, "Salesforce Developer")).lastrowid
        cid = self.conn.execute("INSERT INTO contacts (job_id, email) VALUES (?,?)",
                                (jid, email or "r%d@co%d.example" % (i, i))).lastrowid
        t = (db.now() - timedelta(hours=hours_ago)).replace(microsecond=0).isoformat()
        return self.conn.execute("INSERT INTO emails (job_id, contact_id, kind, status, sent_at, sender, queued, error)"
                                 " VALUES (?,?,?,?,?,?,?,?)", (jid, cid, "nudge1", status, t, ACC, 0, error)).lastrowid

    def _cfg(self):
        return dict(self.cfg, email={"backend": "smtp", "address": ACC, "app_password": "a" * 16,
                                     "verify_recipients": False})

    def _set_cut(self, cap, until_days_ago):
        until = (db.now() - timedelta(days=until_days_ago)).timestamp()
        self.conn.execute("INSERT OR REPLACE INTO app_meta (k, v) VALUES (?, ?)",
                          ("mail_capcut:" + ACC, json.dumps({"cap": cap, "set": until - 7 * 86400, "until": until})))
        self.conn.execute("INSERT OR REPLACE INTO app_meta (k, v) VALUES (?, ?)",
                          ("mail_capcut_init:" + ACC, db.now_iso()))
        self.conn.execute("INSERT OR REPLACE INTO app_meta (k, v) VALUES (?, ?)",
                          ("mail_first:" + ACC, (db.now() - timedelta(days=60)).isoformat()))

    def _cap(self):
        return sendguard.daily_cap(self.conn, self._cfg(), sendguard.accounts(self._cfg())[0])

    def test_expired_cut_without_sends_keeps_cap(self):
        self._set_cut(10, until_days_ago=5)          # laptop off since: no climb
        self.assertEqual(self._cap(), 10)

    def test_climbs_one_per_send_day(self):
        self._set_cut(10, until_days_ago=5)
        for d in (4, 3, 2):
            self._row(d, hours_ago=d * 24)
        self._row(9, hours_ago=2 * 24 + 1)           # same day twice counts once
        self.assertEqual(self._cap(), 13)

    def test_never_above_normal_cap(self):
        self._set_cut(24, until_days_ago=10)
        for d in range(1, 6):
            self._row(d, hours_ago=d * 24)
        self.assertEqual(self._cap(), 25)

    def test_new_notice_during_climb_stays_near_climb(self):
        self._set_cut(10, until_days_ago=3)
        for i in range(20):                          # many accepted sends in the last 24 h
            self._row(i, hours_ago=1 + i)
        cap = sendguard.cut_cap_after_limit(self.conn, ACC, db.now())
        self.assertLessEqual(cap, 10 + 2 + 1)        # climb (at most 2 send days) + 1, not 19

    def test_oldest_notice_sets_cap_and_refused_sends_not_counted(self):
        for i in range(3):
            self._row(i, hours_ago=5 + i)            # accepted earlier
        refused = []
        for i in range(10, 14):
            refused.append(self._row(i, hours_ago=1 - (i - 10) * 0.1, email="x%d@co.example" % i))
        sent_rows = self.conn.execute("SELECT e.sent_at, c.email FROM emails e JOIN contacts c ON c.id=e.contact_id"
                                      " WHERE e.id IN (%s)" % ",".join(map(str, refused))).fetchall()
        notices = [{"failed_addr": r["email"], "date": (db.parse_ts(r["sent_at"]) + timedelta(seconds=2)).isoformat(),
                    "limit": True, "subject": "Delivery Status Notification (Failure)"} for r in sent_rows]
        counts = {}
        for b in sorted(notices, key=lambda b: b["date"]):
            followups._mark_limit(self.conn, self._cfg(), {"address": ACC}, b, lambda *a, **k: None, counts)
        cut = json.loads(self.conn.execute("SELECT v FROM app_meta WHERE k=?", ("mail_capcut:" + ACC,)).fetchone()[0])
        self.assertEqual(cut["cap"], sendguard.CAPCUT_MIN)   # 3 accepted - 1 -> floor 3; refused ones not counted
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM emails WHERE status='sending' AND queued=1").fetchone()[0], 4)


if __name__ == "__main__":
    unittest.main()
