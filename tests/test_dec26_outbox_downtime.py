"""26 Dec: days the laptop was off counted toward a queued nudge's 7 days (25 nudges expired unsent after 19-24 Dec)."""
import time
import unittest
from datetime import timedelta

from test_backend_helpers import TempData
from jh import db, outbox


class DowntimeCarry(TempData, unittest.TestCase):
    def setUp(self):
        super().setUp()
        jid = self.conn.execute("INSERT INTO jobs (company, role, status) VALUES ('Co','Salesforce Developer','contacted')"
                                ).lastrowid
        cid = self.conn.execute("INSERT INTO contacts (job_id, email) VALUES (?, 'r@co.example')", (jid,)).lastrowid
        self.queued_at = (db.now() - timedelta(days=6)).replace(microsecond=0)
        self.eid = self.conn.execute("INSERT INTO emails (job_id, contact_id, kind, status, queued, sent_at)"
                                     " VALUES (?,?,'nudge1','sending',1,?)",
                                     (jid, cid, self.queued_at.isoformat())).lastrowid

    def _sent_at(self):
        return db.parse_ts(self.conn.execute("SELECT sent_at FROM emails WHERE id=?", (self.eid,)).fetchone()[0])

    def test_first_tick_shifts_nothing(self):
        self.assertEqual(outbox.carry_downtime(self.conn, time.time()), 0)
        self.assertEqual(self._sent_at(), self.queued_at)

    def test_short_gap_shifts_nothing(self):
        now = time.time()
        outbox.carry_downtime(self.conn, now)
        self.assertEqual(outbox.carry_downtime(self.conn, now + 600), 0)
        self.assertEqual(self._sent_at(), self.queued_at)

    def test_two_day_gap_keeps_the_nudge(self):
        now = time.time()
        outbox.carry_downtime(self.conn, now - 2 * 86400)
        self.assertEqual(outbox.carry_downtime(self.conn, now), 1)
        self.assertEqual(self._sent_at(), self.queued_at + timedelta(days=2))
        self.assertEqual(outbox.expire_nudges(self.conn), 0)

    def test_shift_is_capped(self):
        now = time.time()
        outbox.carry_downtime(self.conn, now - 40 * 86400)
        outbox.carry_downtime(self.conn, now)
        self.assertEqual(self._sent_at(), self.queued_at + timedelta(days=14))

    def test_initial_and_sent_rows_untouched(self):
        self.conn.execute("UPDATE emails SET kind='initial' WHERE id=?", (self.eid,))
        now = time.time()
        outbox.carry_downtime(self.conn, now - 86400)
        self.assertEqual(outbox.carry_downtime(self.conn, now), 0)


if __name__ == "__main__":
    unittest.main()
