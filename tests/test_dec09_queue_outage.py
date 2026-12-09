"""9 Dec daily review: the Claude login was down for more than a day; jobs queued before and during the outage must
not fall out of the 2-day Easy Apply queue window untried."""
import time
import unittest
from datetime import timedelta

from test_backend_helpers import TempData
from jh import chromegate, db, enginegate, events, watch


class QueueOutage(TempData, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.conn = db.connect()

    def tearDown(self):
        self.conn.close()
        super().tearDown()

    def _seen(self, ext, hours_ago, status="queued"):
        first = (db.now() - timedelta(hours=hours_ago)).replace(microsecond=0).isoformat()
        self.conn.execute("INSERT INTO watch_seen (ext_id, title, company, region, url, status, first_seen)"
                          " VALUES (?,?,?,?,?,?,?)", (ext, "Salesforce Developer", "Co", "us",
                          "https://www.linkedin.com/jobs/view/%s/" % ext, status, first))

    def _fresh(self):
        return sorted(q["ext_id"] for q in watch.fresh_queue(self.conn, 50))

    def test_login_outage_gives_the_queue_its_time_back(self):
        now = time.time()
        self._seen("1", hours_ago=60)     # found 12 h before a 48 h outage
        self._seen("2", hours_ago=30)     # found during it
        self._seen("3", hours_ago=24 * 6)  # already stale before the outage: stays out
        self._seen("4", hours_ago=60, status="ignored")
        enginegate.mark_login_down(self.conn, now=now - 48 * 3600)
        enginegate.mark_login_down(self.conn, now=now - 3600)          # later tries keep the first start
        self.assertEqual(self._fresh(), ["2"])
        enginegate.mark_login_ok(self.conn)
        self.assertEqual(self._fresh(), ["1", "2"])
        self.assertIsNone(chromegate._get(self.conn, chromegate.GATED_KEY))
        self.assertEqual(chromegate.gate_end(self.conn), 0)             # once

    def test_outage_from_before_this_build_dated_from_its_warning(self):
        self._seen("1", hours_ago=60)
        began = db.now() - timedelta(hours=40)
        chromegate._set(self.conn, enginegate.LOGIN_KEY, time.time() - 60)   # old build: key set, no start stored
        self.conn.execute("INSERT INTO events (ts, lane, level, type, message) VALUES (?,?,?,?,?)",
                          (began.replace(microsecond=0).isoformat(), "watch", "error", "warning",
                           "Claude login on this laptop has expired: no AI lane can run."))
        enginegate.mark_login_down(self.conn)
        enginegate.mark_login_ok(self.conn)
        self.assertEqual(self._fresh(), ["1"])

    def test_chrome_outage_too(self):
        self._seen("1", hours_ago=47)
        chromegate.mark_down(self.conn, {}, now=time.time() - 3 * 3600, opener=lambda cfg: None)
        chromegate.mark_ok(self.conn)
        first = self.conn.execute("SELECT first_seen FROM watch_seen WHERE ext_id='1'").fetchone()[0]
        self.assertGreater(db.parse_ts(first), db.now() - timedelta(hours=45))

    def test_short_blip_changes_nothing(self):
        self._seen("1", hours_ago=10)
        before = self.conn.execute("SELECT first_seen FROM watch_seen").fetchone()[0]
        enginegate.mark_login_down(self.conn, now=time.time() - 20)
        enginegate.mark_login_ok(self.conn)
        self.assertEqual(self.conn.execute("SELECT first_seen FROM watch_seen").fetchone()[0], before)


if __name__ == "__main__":
    unittest.main()
