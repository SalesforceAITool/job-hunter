"""9 Dec: 0031 is the Job Hunter Gmail, Job Hunter runs on the Dell only, the daily report carries the problems
and a machine-readable health line, and fixes from GitHub reach the laptop by themselves."""
import json
import os
import subprocess
import unittest
from unittest import mock

from test_backend_helpers import TempData
from jh import config, db, events, hostlock, report, selfupdate

OLD, NEW = "akshay.verma2784@gmail.com", "akshay.verma0031@gmail.com"


class EmailMigration(TempData, unittest.TestCase):
    def _load(self, raw):
        config.config_path().write_text(json.dumps(raw), encoding="utf-8")
        return config.load(), json.loads(config.config_path().read_text(encoding="utf-8"))

    def test_without_0031_password_2784_keeps_sending_then_switches(self):
        cfg, saved = self._load({"migrations": ["2026-11-27"], "profile": {"email": OLD},
                                 "daily_report": {"to": ""},
                                 "email": {"address": OLD, "app_password": "old-pw"}})
        self.assertEqual(cfg["profile"]["email"], NEW)
        self.assertEqual(cfg["daily_report"]["to"], NEW)
        self.assertEqual((cfg["email"]["address"], cfg["email"]["app_password"]), (OLD, "old-pw"))
        from jh import sendguard
        self.assertEqual([a["address"] for a in sendguard.accounts(cfg)], [OLD])     # never zero accounts
        self.assertIn("2026-12-09", saved["migrations"])
        self.assertNotIn(config.SENDER_STEP, saved["migrations"])
        saved["email"]["accounts"] = [{"address": NEW, "app_password": "new-pw"}]     # Settings, later
        cfg, saved = self._load(saved)
        self.assertEqual((cfg["email"]["address"], cfg["email"]["app_password"]), (NEW, "new-pw"))
        old = [a for a in cfg["email"]["accounts"] if a["address"] == OLD][0]
        self.assertTrue(old["on"])
        self.assertEqual(old["app_password"], "old-pw")
        self.assertIn(OLD, cfg["email"]["own_addresses"])
        self.assertIn(config.SENDER_STEP, saved["migrations"])

    def test_repairs_the_first_version_that_left_no_sender(self):
        cfg, saved = self._load({"migrations": ["2026-11-27", "2026-12-09"], "email": {
            "address": NEW, "app_password": "",
            "accounts": [{"address": OLD, "app_password": "old-pw", "on": False}]}})
        self.assertEqual((cfg["email"]["address"], cfg["email"]["app_password"]), (OLD, "old-pw"))
        self.assertEqual(cfg["email"]["accounts"], [])

    def test_new_mail_only_from_main_account_threads_keep_theirs(self):
        from jh import sendguard
        cfg = {"email": {"address": NEW, "app_password": "n",
                         "accounts": [{"address": OLD, "app_password": "o", "on": True}]}}
        conn = db.connect()
        for _ in range(3):
            acct, _why = sendguard.pick(conn, cfg, ignore_gap=True)
            self.assertEqual(acct["address"], NEW)
        acct, _why = sendguard.pick(conn, cfg, prefer=OLD, ignore_gap=True)
        self.assertEqual(acct["address"], OLD)

    def test_0031_entry_moves_up_with_its_password(self):
        cfg, _ = self._load({"migrations": ["2026-11-27"], "email": {
            "address": OLD, "app_password": "old-pw",
            "accounts": [{"address": NEW, "app_password": "new-pw"}, {"address": "x@gmail.com", "app_password": "x"}]}})
        self.assertEqual((cfg["email"]["address"], cfg["email"]["app_password"]), (NEW, "new-pw"))
        self.assertEqual([a["address"] for a in cfg["email"]["accounts"]], ["x@gmail.com", OLD])
        self.assertTrue(cfg["email"]["accounts"][-1]["on"])

    def test_already_0031_untouched_and_runs_once(self):
        cfg, saved = self._load({"migrations": ["2026-11-27"], "email": {"address": NEW, "app_password": "p"}})
        self.assertEqual(cfg["email"]["app_password"], "p")
        self.assertNotIn("accounts", saved["email"])
        saved["email"]["address"] = OLD                          # a later manual choice is respected
        cfg, _ = self._load(saved)
        self.assertEqual(cfg["email"]["address"], OLD)

    def test_old_config_gets_both_migrations(self):
        cfg, saved = self._load({"email": {"address": OLD}})
        self.assertEqual(saved["migrations"], ["2026-11-27", "2026-12-09"])
        self.assertEqual(cfg["agencies"]["focus"], "outside")
        self.assertEqual(cfg["email"]["address"], OLD)          # no 0031 password yet: 2784 keeps sending


class HostLock(TempData, unittest.TestCase):
    def test_claim_then_other_laptop_is_refused(self):
        with mock.patch.object(hostlock, "this_host", return_value="DELL-LAPTOP"):
            self.assertEqual(hostlock.claim(), "DELL-LAPTOP")
            self.assertEqual(hostlock.check(), (True, None))
        with mock.patch.object(hostlock, "this_host", return_value="KRISHNA-PC"):
            self.assertEqual(hostlock.claim(), "DELL-LAPTOP")     # never re-claimed by another computer
            ok, why = hostlock.check()
        self.assertFalse(ok)
        self.assertIn("DELL-LAPTOP", why)

    def test_watcher_does_nothing_on_other_laptop(self):
        from jh import watch
        raw = config.load()
        raw["run_host"] = "DELL-LAPTOP"
        config.save(raw)
        w = watch.Watcher()
        with mock.patch.object(hostlock, "this_host", return_value="KRISHNA-PC"):
            self.assertFalse(w.host_ok(now=1000))
            self.assertFalse(w.host_ok(now=1100))
        conn = db.connect()
        try:
            n = conn.execute("SELECT COUNT(*) FROM events WHERE message LIKE '%locked to the laptop%'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(n, 1)                                    # warned once an hour, not every 15 s
        with mock.patch.object(hostlock, "this_host", return_value="DELL-LAPTOP"):
            self.assertTrue(w.host_ok())


class GitPull(unittest.TestCase):
    def test_not_a_checkout(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(selfupdate.git_pull(root=d), (False, "not a git checkout"))

    def test_fast_forward_reports_new_commit(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(os.path.join(d, ".git"))
            heads = iter(["aaaaaaaa11", "bbbbbbbb22"])

            def run(argv, **kw):
                out = next(heads) if argv[1] == "rev-parse" else ""
                return subprocess.CompletedProcess(argv, 0, out, "")
            self.assertEqual(selfupdate.git_pull(root=d, run=run), (True, "bbbbbbbb"))
            state = {}
            heads = iter(["c" * 10, "c" * 10])
            self.assertIsNone(selfupdate.git_pull_tick(state, now=5000, root=d, run=run))
            self.assertIsNone(selfupdate.git_pull_tick(state, now=5100, root=d, run=run))   # once an hour

    def test_failed_pull_changes_nothing(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(os.path.join(d, ".git"))

            def run(argv, **kw):
                rc = 1 if argv[1] == "pull" else 0
                return subprocess.CompletedProcess(argv, rc, "abc", "fatal: Not possible to fast-forward")
            changed, note = selfupdate.git_pull(root=d, run=run)
        self.assertFalse(changed)
        self.assertIn("fast-forward", note)


class ReportProblems(TempData, unittest.TestCase):
    def test_problems_grouped_and_health_line(self):
        conn = db.connect()
        try:
            for i in range(3):
                events.emit(conn, 800 + i, "easy_apply", "error",
                            "Akshay's Chrome on this laptop is not connected (run %d)" % i, "error")
            events.emit(conn, None, "report", "warning", "Daily report not sent: no app password", "warn")
            events.emit(conn, None, "watch", "step", "all fine", "info")
            end = db.now()
            from datetime import timedelta
            s = report.collect(conn, end - timedelta(hours=1), end + timedelta(minutes=1))
        finally:
            conn.close()
        probs = s["problems"]
        self.assertEqual(probs[0]["lane"], "easy_apply")
        self.assertEqual(probs[0]["count"], 3)
        self.assertEqual(len(probs), 2)
        subject, text, html_body = report.render(s)
        self.assertIn("PROBLEMS JOB HUNTER HIT", text)
        line = [l for l in text.splitlines() if l.startswith("JH-HEALTH ")][0]
        h = json.loads(line[len("JH-HEALTH "):])
        self.assertEqual(h["problems"][0]["count"], 3)
        self.assertIn("build", h)
        self.assertIn("git_checkout", h)
        self.assertIn("JH-HEALTH", html_body)


if __name__ == "__main__":
    unittest.main()
