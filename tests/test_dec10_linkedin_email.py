"""10 Dec: the 9 Dec move of profile.email to 0031 left all 7 Easy Apply forms not-ready (0031 is not on his LinkedIn
account). LinkedIn's email dropdown now uses profile.linkedin_email (migrated to 2784); portal forms keep 0031, and
the forms that stopped on 0031 go back to the Easy Apply lane once."""
import json
import unittest

from test_backend_helpers import TempData
from jh import actions, config, db, engine, watch

OLD, NEW = "akshay.verma2784@gmail.com", "akshay.verma0031@gmail.com"


class LinkedInEmail(TempData, unittest.TestCase):
    def _load(self, raw):
        config.config_path().write_text(json.dumps(raw), encoding="utf-8")
        return config.load()

    def _laptop_cfg(self):
        # the laptop after build 2026-12-09.2: profile.email already moved to 0031
        return self._load({"migrations": ["2026-11-27", "2026-12-09"], "profile": {"email": NEW},
                           "email": {"address": OLD, "app_password": "pw"}})

    def test_migration_keeps_2784_for_linkedin_only(self):
        cfg = self._laptop_cfg()
        self.assertEqual(cfg["profile"]["email"], NEW)
        self.assertEqual(cfg["profile"]["linkedin_email"], OLD)
        self.assertEqual(engine.linkedin_email(cfg), OLD)
        self.assertEqual(engine.profile_email(cfg), NEW)

    def test_a_manual_choice_is_kept(self):
        cfg = self._load({"migrations": ["2026-11-27", "2026-12-09"],
                          "profile": {"email": NEW, "linkedin_email": NEW}})
        self.assertEqual(cfg["profile"]["linkedin_email"], NEW)

    def test_blank_falls_back_to_profile_email(self):
        cfg = {"profile": {"email": "x@example.com", "linkedin_email": ""}}
        self.assertEqual(engine.linkedin_email(cfg), "x@example.com")

    def test_easy_apply_prompt_picks_2784_in_the_dropdown_portal_keeps_0031(self):
        self._laptop_cfg()
        ea = engine.compose_system_prompt("easy_apply", str(engine.PROMPTS_DIR / "easy_apply.md"), 1, auto_submit=True)
        self.assertIn("select\n  %s there" % OLD, ea)
        self.assertIn("email **%s** (pick it in LinkedIn's email dropdown" % OLD, ea)
        self.assertIn("In portal forms type %s" % NEW, ea)
        self.assertNotIn("email: add %s" % NEW, ea)
        for lane in ("portal", "board_apply"):
            t = engine.compose_system_prompt(lane, str(engine.PROMPTS_DIR / ("%s.md" % lane)), 1, auto_submit=True)
            self.assertIn("In portal forms type %s" % NEW, t)
        sub = engine.compose_system_prompt("submit", str(engine.PROMPTS_DIR / "submit.md"), 1)
        self.assertIn("email is %s in LinkedIn Easy Apply" % OLD, sub)
        self.assertIn("%s in portal forms" % NEW, sub)

    def test_no_placeholder_leaks(self):
        self._laptop_cfg()
        for lane in ("easy_apply", "portal", "board_apply", "submit", "posts", "linkedin_jobs"):
            t = engine.compose_system_prompt(lane, str(engine.PROMPTS_DIR / ("%s.md" % lane)), 1, auto_submit=True)
            self.assertNotIn("{{LINKEDIN_EMAIL}}", t, lane)

    def test_forms_stuck_on_0031_are_redone_once(self):
        self._laptop_cfg()
        ext = 4512345678
        j = actions.save_job(self.conn, 1, "easy_apply", "linkedin_us", "STAFFXPERT", "Salesforce Developer",
                             url="https://www.linkedin.com/jobs/view/%s/" % ext)["job_id"]
        qs = ["email: add %s to your LinkedIn account (Settings > Sign in & security > Email addresses)" % NEW]
        now = db.now_iso()
        self.conn.execute("INSERT INTO portal_apps (job_id, ats, apply_url, status, questions_json, created_at,"
                          " updated_at, ready) VALUES (?,?,?,?,?,?,?,0)",
                          (j, "linkedin_easy_apply", "https://www.linkedin.com/jobs/view/%s/" % ext, "needs_input",
                           json.dumps(qs), now, now))
        redo = watch.email_blocked(self.conn, engine.linkedin_email())
        self.assertEqual([r["job_id"] for r in redo], [j])


if __name__ == "__main__":
    unittest.main()
