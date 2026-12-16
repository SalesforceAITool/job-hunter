"""16 Dec: an agency marked 'no email found' because SalesQL showed a login wall is retried in 2 days, not 30."""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from jh import agencies, db


class AgencyOutageRetry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "jh.db")
        self.conn.execute("DELETE FROM app_meta WHERE k=?", (agencies.REPAIR_KEY,))
        jobs = [(1, "Jarvis Cole", "no email found", "2026-12-15T17:46:00+05:30"),        # outage run, repaired
                (2, "Solving IT", "no email found (SalesQL down)", "2026-12-16T13:48:00+05:30"),
                (3, "Old Agency", "no email found", "2026-12-01T10:00:00+05:30")]          # real no-contact
        for jid, name, why, ts in jobs:
            self.conn.execute("INSERT INTO jobs(id, source, company, status, skip_reason, updated_at) VALUES(?,?,?,?,?,?)",
                              (jid, "agency", name, "skipped", why, ts))
            self.conn.execute("INSERT INTO agencies(name, norm, status, job_id) VALUES(?,?,?,?)",
                              (name, name.lower(), "new", jid))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def nxt(self, jid):
        return self.conn.execute("SELECT status, next_touch FROM agencies WHERE job_id=?", (jid,)).fetchone()

    def test_retry_days(self):
        self.assertEqual(agencies._retry_days("no email found (SalesQL down)"), 2)
        self.assertEqual(agencies._retry_days("no email found"), 30)
        self.assertEqual(agencies._retry_days(None), 30)

    def test_refresh_status_uses_outage_retry_and_repairs_once(self):
        agencies.refresh_status(self.conn)
        st, n1 = self.nxt(1)
        self.assertEqual(st, "no_contact")
        self.assertEqual(n1, (date(2026, 12, 15) + timedelta(days=2)).isoformat())
        self.assertEqual(self.nxt(2)[1], "2026-12-18")
        self.assertEqual(self.nxt(3)[1], "2026-12-31")
        self.assertEqual(self.conn.execute("SELECT v FROM app_meta WHERE k=?", (agencies.REPAIR_KEY,)).fetchone()[0], "1")

    def test_repair_runs_only_once(self):
        agencies.repair_salesql_outage(self.conn)
        self.conn.execute("UPDATE jobs SET skip_reason='no email found' WHERE id=1")
        self.assertEqual(agencies.repair_salesql_outage(self.conn), 0)

    def test_outage_reason_still_counts_as_retryable_no_email(self):
        from jh import seen
        self.assertTrue("no email found (SalesQL down)".startswith(seen.RETRY_REASONS[0]))


if __name__ == "__main__":
    unittest.main()
