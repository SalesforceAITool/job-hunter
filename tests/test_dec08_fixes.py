"""8 Dec daily review: jobs of a run that could not work were lost; expired Claude login; Chrome strikes reset too early."""
import json
import threading
import time
import unittest

from test_backend_helpers import TempData
from jh import actions, chromegate, db, enginegate, liprefetch, runner, watch

AUTH = "Engine error: Failed to authenticate: this login reached its time limit and cannot be renewed."
DOWN = "Akshay's Chrome on this laptop is not connected / not signed in to his LinkedIn"


class Emit:
    def __init__(self, conn):
        self.c, self.out = conn, []

    def __call__(self, lane, typ, msg, level="info", data=None):
        self.out.append((lane, typ, msg))

    def conn(self):
        return self.c

    def for_engine(self, lane):
        return lambda *a, **k: None


class Engine:
    def __init__(self, **res):
        self.res = res

    def run_lane(self, *a, **k):
        return self.res


class Fixes(TempData, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.conn = db.connect()

    def tearDown(self):
        self.conn.close()
        super().tearDown()

    def _seen(self, ext, run_id=815, region="us", first=None, status="sent"):
        self.conn.execute("INSERT INTO watch_seen (ext_id, title, company, location, region, url, status, run_id, first_seen)"
                          " VALUES (?,?,?,?,?,?,?,?,?)", (ext, "Salesforce Developer", "Co" + ext, "United States", region,
                          "https://www.linkedin.com/jobs/view/%s/" % ext, status, run_id, first or db.now_iso()))

    def _job(self, ext, **k):
        return actions.save_job(self.conn, 815, "easy_apply", "linkedin_us", "Co" + ext, "Salesforce Developer",
                                location="United States", url="https://www.linkedin.com/jobs/view/%s/" % ext, **k)["job_id"]

    def _status(self, ext):
        return self.conn.execute("SELECT status FROM watch_seen WHERE ext_id=?", (ext,)).fetchone()[0]

    def _event(self, run_id, lane, level, typ, msg, data=None):
        self.conn.execute("INSERT INTO events (ts, run_id, lane, level, type, message, data_json) VALUES (?,?,?,?,?,?,?)",
                          (db.now_iso(), run_id, lane, level, typ, msg, json.dumps(data or {})))

    def _lane(self, run_id, lane="easy_apply", **res):
        runner._run_ai_lane(Engine(**res), lane, run_id, {}, Emit(self.conn), threading.Event(), None, {}, started=True)

    def test_untouched_jobs_go_back_and_reach_the_ai_again(self):
        for e in ("4490000001", "4490000002", "4490000003"):
            self._seen(e)
        j1 = self._job("4490000001")
        self.conn.execute("UPDATE jobs SET lookup_tries=1 WHERE id=?", (j1,))
        self._job("4490000002", decision="skipped", skip_reason="onsite/hybrid")
        j3 = self._job("4490000003")
        self.conn.execute("INSERT INTO contacts (job_id, email) VALUES (?, 'a@b.com')", (j3,))
        enginegate.mark_unstarted(self.conn, 815)
        self.assertEqual(enginegate.requeue(self.conn), 1)
        self.assertEqual([self._status("449000000%d" % i) for i in (1, 2, 3)], ["queued", "sent", "sent"])
        self.assertEqual(enginegate.requeue(self.conn), 0)
        cards = watch.fresh_queue(self.conn, 10)
        res = liprefetch.collect(self.conn, 900, "easy_apply", extra_cards=cards, fetcher=lambda u, timeout=20: (429, ""))
        self.assertEqual([t["job_id"] for t in res["targets"]], [j1])
        self.assertFalse(res["targets"][0]["jd"])          # saved without a JD: the AI must read it first

    def test_old_failed_runs_repaired_once(self):
        self.conn.execute("INSERT INTO runs (id, started_at, status) VALUES (815, ?, 'done'), (816, ?, 'done')",
                          (db.now_iso(), db.now_iso()))
        self._event(815, "easy_apply", "error", "step", DOWN)
        self._seen("4490000001")
        self._seen("4490000002", run_id=816)
        self.assertEqual(enginegate.requeue(self.conn), 1)
        self.assertEqual(self._status("4490000002"), "sent")

    def test_login_error_pauses_ai_lanes_not_followups_and_clears(self):
        self._lane(825, status="error", error=AUTH, cost_usd=0)
        self._lane(826, status="error", error=AUTH, cost_usd=0)
        self.assertTrue(enginegate.unstarted(self.conn, 825))
        n = self.conn.execute("SELECT COUNT(*) FROM events WHERE message LIKE 'Claude login on this laptop%'").fetchone()[0]
        self.assertEqual(n, 1)
        calls = []
        w = watch.Watcher(None, start_run=lambda trig, **k: calls.append(k["lanes"]) or 1, sleep=lambda s: None)
        self.assertIsNone(w._start(self.conn, "li_fast", lanes=["easy_apply"]))
        self.assertIsNotNone(w._start(self.conn, "followups", lanes=["followups"]))
        self.assertFalse(enginegate.login_down_until(self.conn, now=time.time() + 1801))   # then one try goes through
        self._lane(827, status="done", cost_usd=0.4)
        self.assertEqual(enginegate.blocked(self.conn), "")
        self.assertFalse(enginegate.login_error("Claude API busy"))

    def test_chrome_strikes_kept_until_a_page_was_opened(self):
        chromegate.mark_down(self.conn, {}, opener=lambda c: "")
        self._event(802, "board_apply", "info", "tool", "Loading browser tools",
                    {"tool": "ToolSearch", "args": {"query": "select:mcp__claude-in-chrome__navigate"}})
        self._lane(802, "board_apply", status="done", cost_usd=0.2)
        self.assertTrue(chromegate.down_until(self.conn))
        self._event(803, "board_apply", "info", "tool", "Opening", {"tool": "mcp__claude-in-chrome__navigate", "args": {}})
        self._lane(803, "board_apply", status="done", cost_usd=0.2)
        self.assertFalse(chromegate.down_until(self.conn))

    def test_queue_in_hand_does_not_wait_for_the_public_list(self):
        self._seen("4490000009", region="india", status="queued")
        self._seen("4490000010", region="us", status="queued")
        for i in range(55):                                  # stale rows must not crowd out new ones
            self._seen("44800000%02d" % i, status="queued", first="2026-11-01T00:00:00+05:30")
        w = watch.Watcher(None, start_run=lambda *a, **k: 1, probe_fetch=lambda u: (429, ""), sleep=lambda s: None)
        tg, lanes = w.easy_apply_targets(self.conn, {"per_run": 10}, ["us"], ["easy_apply"], time.time())
        self.assertEqual([t["ext_id"] for t in tg], ["4490000010", "4490000009"])
        self.assertEqual(lanes, ["easy_apply"])


if __name__ == "__main__":
    unittest.main()
