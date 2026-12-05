"""5 Dec daily review: after a reboot the locked Job Hunter Chrome was not open (chrome_profile_dir empty), and every
automatic Chrome lane started a paid AI run only to log "Akshay's Chrome on this laptop is not connected"."""
import json
import os
import tempfile
import time
import unittest

from test_backend_helpers import TempData
from jh import chromegate, config, db, watch

MSG = ("Akshay's Chrome on this laptop is not connected / not signed in to his LinkedIn — open Chrome in the "
       "akshay.verma0031 profile (Claude extension signed in)")


class GateTests(TempData, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.conn = db.connect()
        self.opened = []

    def tearDown(self):
        self.conn.close()
        super().tearDown()

    def _err(self, run_id, lane, msg=MSG):
        self.conn.execute("INSERT INTO events (ts, run_id, lane, level, type, message) VALUES (?,?,?,?,?,?)",
                          (db.now_iso(), run_id, lane, "error", "step", msg))

    def test_detects_not_connected_error(self):
        self._err(7, "posts")
        self._err(8, "agencies", "SalesQL refused the reveal")
        self.assertTrue(chromegate.lane_hit(self.conn, 7, "posts"))
        self.assertFalse(chromegate.lane_hit(self.conn, 8, "agencies"))
        self.assertFalse(chromegate.lane_hit(self.conn, 7, "agencies"))

    def test_ladder_and_reset(self):
        t = time.time()
        u1 = chromegate.mark_down(self.conn, {}, now=t, opener=lambda c: self.opened.append(1) or "")
        self.assertAlmostEqual(u1 - t, 30 * 60)
        u2 = chromegate.mark_down(self.conn, {}, now=t + 1900, opener=lambda c: "")
        self.assertAlmostEqual(u2 - (t + 1900), 60 * 60)
        self.assertEqual(self.opened, [1])
        self.assertTrue(chromegate.down_until(self.conn, now=t + 2000))
        self.assertFalse(chromegate.down_until(self.conn, now=u2 + 1))
        chromegate.mark_ok(self.conn)
        self.assertFalse(chromegate.down_until(self.conn, now=t + 2000))
        u3 = chromegate.mark_down(self.conn, {}, now=t + 3000, opener=lambda c: "")
        self.assertAlmostEqual(u3 - (t + 3000), 30 * 60)     # strikes forgotten after a good run

    def test_watcher_starts_no_chrome_lane_while_down_but_followups_go(self):
        calls = []
        w = watch.Watcher(None, start_run=lambda trig, **k: calls.append(k) or len(calls),
                          probe_fetch=lambda u: (200, ""), sleep=lambda s: None)
        chromegate.mark_down(self.conn, {}, opener=lambda c: "")
        self.assertIsNone(w._start(self.conn, "posts", lanes=["posts"], quick=True))
        self.assertIsNone(w._start(self.conn, "agencies", lanes=["agencies"]))
        self.assertIsNotNone(w._start(self.conn, "followups", lanes=["followups"]))
        self.assertEqual([c["lanes"] for c in calls], [["followups"]])


class ProfileTests(unittest.TestCase):
    def _state(self, cache):
        fd, p = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"profile": {"info_cache": cache}}, f)
        self.addCleanup(os.remove, p)
        return p

    def test_explicit_folder_wins(self):
        self.assertEqual(chromegate.find_profile_dir({"engine": {"chrome_profile_dir": "Profile 2"}}), ("Profile 2", True))

    def test_found_by_name_only_when_single(self):
        p = self._state({"Default": {"name": "Person 1"}, "Profile 3": {"name": "Akshay - Job Hunter"}})
        cfg = {"engine": {"chrome_browser": "Akshay - Job Hunter"}}
        self.assertEqual(chromegate.find_profile_dir(cfg, p), ("Profile 3", False))
        p2 = self._state({"Profile 3": {"name": "Job Hunter"}, "Profile 4": {"name": "job hunter old"}})
        self.assertEqual(chromegate.find_profile_dir({"engine": {}}, p2), ("", False))

    def test_open_never_other_profile_and_no_linkedin_for_guessed(self):
        got = []
        p = self._state({"Default": {"name": "Akshay"}, "Profile 3": {"name": "Akshay - Job Hunter"}})
        cfg = {"engine": {"chrome_browser": "Akshay - Job Hunter"}}
        self.assertEqual(chromegate.open_profile(cfg, popen=lambda a, **k: got.append(a), local_state=p), "Profile 3")
        self.assertEqual(got[0][1:], ["--profile-directory=Profile 3"])
        nobody = self._state({"Default": {"name": "Akshay"}})
        self.assertEqual(chromegate.open_profile({"engine": {}}, popen=lambda a, **k: got.append(a), local_state=nobody), "")
        self.assertEqual(len(got), 1)


if __name__ == "__main__":
    unittest.main()
