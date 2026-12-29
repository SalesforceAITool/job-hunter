"""29 Dec daily review: after the login outage 75 Easy Apply cards were queued; the queue drained oldest first and
the 25 newest were cut off by LIMIT 50. Newest first within a region, outside India still first."""
import unittest
from datetime import timedelta

from test_backend_helpers import TempData
from jh import db, watch


class QueueNewest(TempData, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.conn = db.connect()

    def tearDown(self):
        self.conn.close()
        super().tearDown()

    def _seen(self, ext, minutes_ago, region="us"):
        first = (db.now() - timedelta(minutes=minutes_ago)).replace(microsecond=0).isoformat()
        self.conn.execute("INSERT INTO watch_seen (ext_id, title, company, region, url, status, first_seen)"
                          " VALUES (?,?,?,?,?,?,?)", (ext, "Salesforce Developer", "Co", region,
                          "https://www.linkedin.com/jobs/view/%s/" % ext, "queued", first))

    def test_newest_first_within_region_outside_india_first(self):
        self._seen("old_us", 600)
        self._seen("new_us", 10)
        self._seen("new_in", 5, region="india")
        self._seen("mid_world", 100, region="world")
        got = [q["ext_id"] for q in watch.fresh_queue(self.conn, 4)]
        self.assertEqual(got, ["new_us", "old_us", "mid_world", "new_in"])

    def test_newest_not_cut_off_when_many_queued(self):
        for i in range(60):
            self._seen("o%02d" % i, 1000 + i)
        self._seen("newest", 1)
        got = [q["ext_id"] for q in watch.fresh_queue(self.conn, 5)]
        self.assertEqual(got[0], "newest")

    def test_queued_default_order_unchanged(self):
        self._seen("a", 300)
        self._seen("b", 10)
        self.assertEqual([q["ext_id"] for q in watch.queued(self.conn)], ["a", "b"])


if __name__ == "__main__":
    unittest.main()
