"""7 Dec daily review:
* The Easy Apply searches used `/jobs/search/?...`; LinkedIn 302s that to `/jobs/search-results/` and in the process
  dropped f_WT=2 / sortBy=DD and added a salary filter saved on Akshay's account (f_SAL), so every hourly fallback run
  landed on the same two already-handled jobs (20 runs, ~$8.5, 0 qualified). The URLs now use the search-results path
  with origin=..., the lane re-checks the URL that really loaded, reads the whole first screen (then &start=25), and
  each run also searches one rotating keyword/geo variant.
* Queued nudges never expired: 38 nudge-1s and 14 nudge-2s from 1-3 Dec sat in the outbox while Gmail accepts ~8 a
  day, and nudges may take half of that, which kept the agency lane from ever starting. A queued nudge older than
  7 days is now marked failed.
"""
import unittest
from datetime import timedelta
from pathlib import Path

from test_backend_helpers import TempData
from jh import db, engine, outbox

PROMPTS = Path(__file__).resolve().parents[1] / "engine" / "prompts"


class SearchUrlTests(unittest.TestCase):
    def prompt(self, name):
        return (PROMPTS / name).read_text(encoding="utf-8")

    def test_prompts_use_the_search_results_path_with_origin(self):
        for name in ("easy_apply.md", "linkedin_jobs.md"):
            text = self.prompt(name)
            self.assertNotIn("linkedin.com/jobs/search/?", text, name)
            self.assertEqual(text.count("linkedin.com/jobs/search-results/?"), 3, name)
            self.assertEqual(text.count("origin=JOB_SEARCH_PAGE_LOCATION_HISTORY"), 3, name)
            self.assertIn("f_WT=2", text, name)

    def test_prompts_tell_the_ai_to_check_the_url_that_loaded(self):
        for name in ("easy_apply.md", "linkedin_jobs.md"):
            text = self.prompt(name)
            self.assertIn("f_SAL", text, name)
            self.assertIn("location.href", text, name)
            self.assertIn("Never change a LinkedIn setting", text, name)


class FastApplyVariantTests(unittest.TestCase):
    def test_variants_rotate_by_run_id(self):
        first = engine.li_fast_variant(1)
        self.assertNotEqual(first, engine.li_fast_variant(2))
        self.assertEqual(first, engine.li_fast_variant(1 + len(engine.LI_FAST_VARIANTS)))
        self.assertEqual(engine.li_fast_variant(None), engine.li_fast_variant(0))
        self.assertEqual(engine.li_fast_variant("x"), engine.li_fast_variant(0))

    def test_every_variant_is_remote_and_not_architect_only(self):
        for kw, geo, label in engine.LI_FAST_VARIANTS:
            self.assertIn("salesforce", kw.lower())
            self.assertTrue(geo.isdigit(), geo)
            self.assertTrue(label)

    def test_fast_apply_block_carries_the_variant_and_the_paging_rule(self):
        a = engine.compose_system_prompt("easy_apply", PROMPTS / "easy_apply.md", run_id=1, li_fast=5)
        b = engine.compose_system_prompt("easy_apply", PROMPTS / "easy_apply.md", run_id=2, li_fast=5)
        self.assertIn("one extra search this run", a)
        self.assertIn("&start=25", a)
        self.assertIn("do not stop at the first already-handled card", a)
        kw1, geo1, _ = engine.li_fast_variant(1)
        self.assertIn("geoId=%s" % geo1, a)
        self.assertNotIn("geoId=%s" % geo1, b.split("one extra search this run")[1])

    def test_no_extra_search_when_the_app_pre_screened_the_jobs(self):
        targets = [{"job_id": 1, "company": "X", "role": "Salesforce Developer",
                    "url": "https://www.linkedin.com/jobs/view/4497794803/"}]
        text = engine.compose_system_prompt("easy_apply", PROMPTS / "easy_apply.md", run_id=1, li_fast=5,
                                            targets=targets)
        self.assertNotIn("one extra search this run", text)


class NudgeExpiryTests(TempData, unittest.TestCase):
    def row(self, kind, days, status="sending", queued=1):
        when = (db.now() - timedelta(days=days)).replace(microsecond=0).isoformat()
        cur = self.conn.execute("INSERT INTO emails (kind, status, queued, sent_at, subject, body)"
                                " VALUES (?,?,?,?,'s','b')", (kind, status, queued, when))
        return cur.lastrowid

    def status_of(self, eid):
        r = self.conn.execute("SELECT status, queued, error FROM emails WHERE id=?", (eid,)).fetchone()
        return r["status"], r["queued"], r["error"]

    def test_an_old_queued_nudge_expires(self):
        old = self.row("nudge1", 8)
        self.assertEqual(outbox.expire_nudges(self.conn), 1)
        status, queued, error = self.status_of(old)
        self.assertEqual((status, queued), ("failed", 0))
        self.assertIn("7 days", error)

    def test_a_fresh_nudge_and_a_first_email_stay(self):
        fresh, initial = self.row("nudge1", 2), self.row("initial", 30)
        self.assertEqual(outbox.expire_nudges(self.conn), 0)
        self.assertEqual(self.status_of(fresh)[0], "sending")
        self.assertEqual(self.status_of(initial)[0], "sending")

    def test_a_nudge_that_already_went_out_is_untouched(self):
        sent = self.row("nudge2", 30, status="sent", queued=0)
        self.assertEqual(outbox.expire_nudges(self.conn), 0)
        self.assertEqual(self.status_of(sent)[0], "sent")

    def test_tick_expires_before_it_picks_a_row(self):
        old = self.row("nudge1", 9)
        outbox.tick(self.conn, {}, send_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not send")))
        self.assertEqual(self.status_of(old)[0], "failed")


if __name__ == "__main__":
    unittest.main()


class RemoteStatedTests(unittest.TestCase):
    SAILPOINT = ("Business Title: Salesforce & AI Platform Engineer\n This is an India-based remote role."
                 " You will be required to interview in person.\n About SailPoint ... Our teams work a hybrid"
                 " schedule from our offices.\n")

    def test_a_stated_remote_role_beats_a_later_hybrid_phrase(self):
        from jh import screen
        ok, why = screen.screen("Salesforce and AI Developer", self.SAILPOINT, "Remote (India)", india_role=True)
        self.assertTrue(ok, why)

    def test_a_plain_hybrid_job_is_still_blocked(self):
        from jh import screen
        body = "Salesforce Developer. This is a hybrid role, 3 days a week in the office in Pune."
        ok, why = screen.screen("Salesforce Developer", body, "Pune, India", india_role=True)
        self.assertFalse(ok)
        self.assertEqual(why, "onsite/hybrid")

    def test_remote_stated_patterns(self):
        from jh import screen
        for text in ("This is a fully remote role.", "this is an India-based remote role",
                     "We are remote-first.", "a US-based remote position", "100% remote"):
            self.assertTrue(screen.REMOTE_STATED.search(text), text)
        for text in ("remote islands", "the team is distributed", "we hire remotely sometimes"):
            self.assertIsNone(screen.REMOTE_STATED.search(text), text)


class RecheckOnsiteTests(TempData, unittest.TestCase):
    def listing(self, title, location, text, reason="onsite/hybrid"):
        cur = self.conn.execute(
            "INSERT INTO listings (norm_key, source, platform, company, title, location, region, url, elig, reason,"
            " jd_text, jd_checked, status, first_seen, last_seen, posted_at)"
            " VALUES (?,?,?,?,?,?,?,?,'blocked',?,?,1,'new',?,?,?)",
            (title.lower(), "himalayas", "himalayas", "SailPoint", title, location, "India",
             "https://himalayas.app/x", reason, text, db.now_iso(), db.now_iso(), db.now_iso()))
        return cur.lastrowid

    def elig_of(self, lid):
        r = self.conn.execute("SELECT elig, reason FROM listings WHERE id=?", (lid,)).fetchone()
        return r["elig"], r["reason"]

    def test_a_stated_remote_developer_role_comes_back_once(self):
        from jh import jobboard
        good = self.listing("Salesforce and AI Developer", "Remote (India)",
                            "This is an India-based remote role. You will be required to interview in person."
                            " Our teams work a hybrid schedule.")
        still = self.listing("Salesforce Developer", "Pune, India",
                             "This is a hybrid role, 3 days a week in the office.")
        self.assertEqual(jobboard.recheck_onsite(self.conn), 1)
        self.assertNotEqual(self.elig_of(good)[0], "blocked")
        self.assertEqual(self.elig_of(still), ("blocked", "onsite/hybrid"))
        self.assertEqual(jobboard.recheck_onsite(self.conn), 0)        # runs only once

    def test_other_block_reasons_are_left_alone(self):
        from jh import jobboard
        arch = self.listing("Salesforce Technical Architect", "Remote (India)",
                            "This is an India-based remote role.", reason="not a fit: architect level (Akshay)")
        self.assertEqual(jobboard.recheck_onsite(self.conn), 0)
        self.assertEqual(self.elig_of(arch)[0], "blocked")
