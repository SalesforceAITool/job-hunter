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
        self.assertEqual(saved["migrations"], ["2026-11-27", "2026-12-09", "2026-12-10"])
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


    def test_unborn_branch_adopts_fetched_commit_without_touching_files(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(os.path.join(d, ".git"))
            seen = []

            def run(argv, **kw):
                seen.append(argv[1:])
                if argv[1] == "pull":
                    return subprocess.CompletedProcess(argv, 1, "", "error: The following untracked working tree"
                                                       " files would be overwritten by merge:\n\tweb/app.js\nAborting")
                if argv[1:] == ["rev-parse", "--verify", "-q", "HEAD"]:
                    return subprocess.CompletedProcess(argv, 1, "", "")
                if argv[1] == "diff":
                    return subprocess.CompletedProcess(argv, 0, "web/app.js\n", "")
                if argv[1:3] == ["rev-parse", "--short=8"]:
                    return subprocess.CompletedProcess(argv, 0, "e3d43fa1\n", "")
                return subprocess.CompletedProcess(argv, 0, "", "")
            changed, note = selfupdate.git_pull(root=d, run=run)
        self.assertFalse(changed)
        self.assertIn("adopted e3d43fa1", note)
        self.assertIn("1 file differ", note)
        self.assertIn(["reset", "-q", "--mixed", "FETCH_HEAD"], seen)
        self.assertFalse(any(a[:1] in (["checkout"], ["clean"]) or "--hard" in a for a in seen))

    def test_unborn_branch_real_git(self):
        import shutil
        import tempfile
        if not shutil.which("git"):
            self.skipTest("no git")
        with tempfile.TemporaryDirectory() as d:
            up, lap = os.path.join(d, "up"), os.path.join(d, "lap")
            g = lambda cwd, *a: subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=cwd,
                                               capture_output=True, text=True, check=True)
            os.mkdir(up)
            g(up, "init", "-q", "-b", "main")
            open(os.path.join(up, "a.txt"), "w").write("new\n")
            g(up, "add", ".")
            g(up, "commit", "-q", "-m", "c1")
            os.mkdir(lap)
            g(lap, "init", "-q", "-b", "main")
            g(lap, "remote", "add", "origin", up)
            open(os.path.join(lap, "a.txt"), "w").write("deployed\n")
            changed, note = selfupdate.git_pull(root=lap)
            self.assertFalse(changed)
            self.assertIn("adopted", note)
            self.assertEqual(open(os.path.join(lap, "a.txt")).read(), "deployed\n")   # never overwritten
            open(os.path.join(up, "b.txt"), "w").write("b\n")
            g(up, "add", ".")
            g(up, "commit", "-q", "-m", "c2")
            changed, note = selfupdate.git_pull(root=lap)
            self.assertTrue(changed)
            self.assertTrue(os.path.exists(os.path.join(lap, "b.txt")))
            self.assertEqual(open(os.path.join(lap, "a.txt")).read(), "deployed\n")


class ReportProblems(TempData, unittest.TestCase):
    def test_problems_grouped_and_health_line(self):
        conn = db.connect()
        try:
            for i in range(3):
                events.emit(conn, 800 + i, "easy_apply", "error",
                            "Akshay's Chrome on this laptop is not connected (run %d)" % i, "error")
            events.emit(conn, None, "report", "warning", "Daily report not sent: no app password", "warn")
            events.emit(conn, None, "watch", "step", "all fine", "info")
            events.emit(conn, None, "agencies", "warning", "agencies skipped: runs by itself in UK/US hours", "info")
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


class Doctor(TempData, unittest.TestCase):
    def setUp(self):
        super().setUp()
        from jh import doctor
        self.d = doctor
        self.conn = db.connect()
        doctor._state["active"] = False

    def tearDown(self):
        self.conn.close()
        self.d._state["active"] = False
        super().tearDown()

    def _now(self, hour):
        return db.now().replace(hour=hour, minute=5, second=0, microsecond=0)

    def test_due_once_a_day_after_the_hour(self):
        self.assertFalse(self.d.due(self.conn, now_dt=self._now(6)))
        self.assertTrue(self.d.due(self.conn, now_dt=self._now(7)))
        self.d._set_meta(self.conn, self.d.META_DATE, self._now(7).date().isoformat())
        self.assertFalse(self.d.due(self.conn, now_dt=self._now(9)))
        raw = config.load()
        raw["doctor"] = {"on": False}
        config.save(raw)
        self.assertFalse(self.d.due(self.conn, now_dt=(self._now(9) + __import__("datetime").timedelta(days=1))))

    def _fake(self, result="Sab theek. Nothing to fix.", cost=0.42):
        seen = {}

        def runner_fn(argv, env, cwd, on_line, stop, timeout, log_path):
            seen["argv"], seen["cwd"] = argv, cwd
            on_line(json.dumps({"type": "result", "result": result, "total_cost_usd": cost}))
            return 0, None, []
        return runner_fn, seen

    def test_run_records_answer_and_context(self):
        fn, seen = self._fake()
        with mock.patch.object(selfupdate, "imports_ok", return_value=(True, None)), \
                mock.patch.object(self.d, "CODE_PARTS", ("app.py",)):
            res = self.d.run(cfg=config.load(), now_dt=self._now(7), runner_fn=fn, claude="claude")
        self.assertTrue(res["ok"])
        self.assertEqual(res["cost_usd"], 0.42)
        self.assertIn("doctor.md", seen["argv"][2])
        self.assertNotIn("WebFetch", seen["argv"][seen["argv"].index("--allowedTools"):seen["argv"].index("--disallowedTools")])
        ctx = (config.data_dir() / "doctor" / res["date"] / "context.md").read_text(encoding="utf-8")
        self.assertIn("JH-HEALTH", ctx)
        self.assertEqual(self.d.last(self.conn)["summary"], "Sab theek. Nothing to fix.")
        self.assertFalse(self.d.due(self.conn, now_dt=self._now(10)))

    def test_context_lists_replies(self):
        # 10-14 Dec: with a reply in the DB, context() crashed on sqlite3.Row.get and no self-check ran
        self.conn.execute("INSERT INTO replies (from_addr, subject, snippet, received_at, kind, category)"
                          " VALUES ('r@x.com', 'Re: role', 'hi', ?, 'reply', 'info_request')", (db.now_iso(),))
        self.conn.commit()
        ctx = self.d.context(self.conn, config.load(), self._now(7))
        self.assertIn("r@x.com", ctx)

    def test_broken_code_is_put_back(self):
        fn, _ = self._fake("changed things")
        with mock.patch.object(selfupdate, "imports_ok", return_value=(False, "SyntaxError")), \
                mock.patch.object(self.d, "restore") as rest, mock.patch.object(self.d, "CODE_PARTS", ("app.py",)):
            res = self.d.run(cfg=config.load(), now_dt=self._now(7), runner_fn=fn, claude="claude")
        rest.assert_called_once()
        self.assertTrue(res["restored"])
        self.assertFalse(res["ok"])
        self.assertIn("put back", res["summary"])

    def test_snapshot_and_restore_roundtrip(self):
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "jh"))
            with open(os.path.join(root, "jh", "a.py"), "w") as f:
                f.write("x = 1\n")
            snap = self.d.snapshot("2026-12-10", None, root=root)
            with open(os.path.join(root, "jh", "a.py"), "w") as f:
                f.write("x = (\n")
            self.d.restore(snap, root=root)
            with open(os.path.join(root, "jh", "a.py")) as f:
                self.assertEqual(f.read(), "x = 1\n")

    def test_no_run_starts_while_check_is_active(self):
        from jh import watch
        self.d._state["active"] = True
        self.assertIsNone(watch.Watcher().tick(now=10 ** 9))

    def test_answer_goes_into_the_report(self):
        res = {"date": db.now().date().isoformat(), "ok": True, "summary": "Fixed the portal lane\nAkshay: nothing",
               "cost_usd": 1.5, "restored": False, "build_before": "a", "build_after": "b"}
        self.d._finish(self.conn, res)
        from datetime import timedelta
        end = db.now() + timedelta(minutes=1)
        s = report.collect(self.conn, end - timedelta(hours=24), end)
        _, text, _ = report.render(s)
        self.assertIn("DAILY SELF-CHECK ON THE LAPTOP", text)
        self.assertIn("Fixed the portal lane", text)


if __name__ == "__main__":
    unittest.main()
