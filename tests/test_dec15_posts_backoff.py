"""15 Dec: posts back off after empty runs (13 in a row found nobody overnight, about $6.5)."""
import json
import sqlite3
import unittest

from jh import watch


def stats(contacts=None, status="done"):
    lanes = {"easy_apply": {"status": "skipped", "counts": {}}}
    if contacts is not None:
        lanes["posts"] = {"status": status, "counts": {"found": 0, "contacts": contacts}, "cost_usd": 0.6}
    return json.dumps({"lanes": lanes})


class PostsBackoff(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, started_at TEXT, finished_at TEXT, status TEXT,"
                          " trigger TEXT, stats_json TEXT)")

    def add(self, *runs):
        for s in runs:
            self.conn.execute("INSERT INTO runs(status, stats_json) VALUES('done', ?)", (s,))

    def test_no_history_keeps_interval(self):
        self.assertEqual(watch.posts_interval_s(self.conn, 30), 1800)

    def test_backoff_steps(self):
        self.add(stats(1), stats(0), stats(0))
        self.assertEqual(watch.posts_interval_s(self.conn, 30), 1800)     # 2 empty: unchanged
        self.add(stats(0))
        self.assertEqual(watch.posts_interval_s(self.conn, 30), 3600)     # 3 empty: doubled
        self.add(stats(None), stats(0))          # a run without posts does not break the streak
        self.assertEqual(watch.posts_empty_streak(self.conn), 4)
        self.assertEqual(watch.posts_interval_s(self.conn, 30), 7200)
        self.add(stats(0), stats(0), stats(0), stats(0))
        self.assertEqual(watch.posts_interval_s(self.conn, 30), 7200)   # capped at 4x

    def test_contact_resets(self):
        self.add(stats(0), stats(0), stats(0), stats(0), stats(2))
        self.assertEqual(watch.posts_empty_streak(self.conn), 0)
        self.assertEqual(watch.posts_interval_s(self.conn, 30), 1800)

    def test_skipped_posts_lane_ignored(self):
        self.add(stats(1), stats(0, status="skipped"), stats(0, status="skipped"), stats(0, status="skipped"))
        self.assertEqual(watch.posts_empty_streak(self.conn), 0)


if __name__ == "__main__":
    unittest.main()
