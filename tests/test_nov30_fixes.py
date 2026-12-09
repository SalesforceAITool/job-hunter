"""30 Nov fixes, from the laptop's morning:
* posts rode along every 10-min li_fast cycle: 32 runs, $18.59, 0 emails by 11:40 IST (its budget share gone
  before US hours) -> posts keep watch.posts_interval_min inside li_fast too;
* the public Easy Apply list queued architect / manager / analyst / admin / onsite titles and the AI paid to skip
  all 29 since 29 Nov -> developer titles only for the no-AI Easy Apply queue;
* agencies (outside-India pitches) found no free Gmail slot for 3 days -> posts keep a few slots free for them.
"""
import time
import unittest

from test_backend_helpers import TempData
from jh import config, db, sendguard, watch


class PostsIntervalTests(TempData, unittest.TestCase):
    def setUp(self):
        super().setUp()
        cfg = config.load()
        cfg["li_fast"] = dict(cfg["li_fast"], every_min=10, lanes=["easy_apply", "posts"], start_hour=0, end_hour=24)
        cfg["watch"] = dict(cfg.get("watch") or {}, posts_interval_min=30)
        config.save(cfg)
        self.calls = []
        self.w = watch.Watcher(None, start_run=lambda trig, **k: self.calls.append(k) or len(self.calls),
                               probe_fetch=lambda u: (200, ""), sleep=lambda s: None)
        self.w.can_send = lambda conn, cfg, reserve=0: True
        self.conn = db.connect()

    def tearDown(self):
        self.conn.close()
        super().tearDown()

    def tick(self, t):
        self.w.state["next_li_fast"] = 0
        return self.w.li_fast_tick(self.conn, t, local_hour=12)

    def test_posts_only_every_posts_interval(self):
        t = time.time()
        self.assertIsNotNone(self.tick(t))
        self.assertEqual(self.calls[-1]["lanes"], ["posts"])
        self.assertIsNone(self.tick(t + 600))          # 10 min later, nothing new for Easy Apply: no AI run
        self.assertIsNone(self.tick(t + 1200))
        self.assertIsNotNone(self.tick(t + 1801))
        self.assertEqual(len(self.calls), 2)


class EasyApplyTitleTests(unittest.TestCase):
    def test_developer_titles_pass(self):
        for t in ("Salesforce Developer", "Senior Salesforce Engineer", "Sr/Lead Mulesoft Developer@ Remote",
                  "Salesforce nCino Consultant / Developer", "Senior Salesforce Dev (R$ 14K/month CLT)",
                  "Salesforce Technical Lead", "Senior Salesforce Developer - Agentforce"):
            self.assertTrue(watch.ea_title_ok(t), t)

    def test_titles_the_ai_always_skipped_are_dropped_free(self):
        for t in ("Salesforce Architect", "Salesforce Solutions Architect(FSC)", "Lead Product Manager, Salesforce",
                  "Vice President Head of Salesforce Practice", "Business Analyst / Project Manager - Salesforce",
                  "Senior Salesforce Administrator", "Sr Salesforce Developer - Onsite", "Salesforce Consultant",
                  "Salesforce Business Partner, Customer Ops", "Salesforce Development Manager",
                  "Salesforce Developer (Hybrid)", "Account Executive"):
            self.assertFalse(watch.ea_title_ok(t), t)


class AgencyReserveTests(TempData, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.conn = db.connect()
        self.cfg = config.load()
        self.cfg["email"] = dict(self.cfg.get("email") or {}, backend="smtp", address="me@example.com", app_password="test-only",
                                 daily_cap=12)

    def tearDown(self):
        self.conn.close()
        super().tearDown()

    def test_reserve_keeps_slots(self):
        orig = sendguard.sent_today
        try:
            sendguard.sent_today = lambda conn, addr: 9
            accts = sendguard.accounts(self.cfg)
            if not accts:
                self.skipTest("no account in test config")
            self.assertTrue(sendguard.any_account_free(self.conn, self.cfg))
            self.assertFalse(sendguard.any_account_free(self.conn, self.cfg, reserve=4))
            self.assertTrue(sendguard.any_account_free(self.conn, self.cfg, reserve=2))
        finally:
            sendguard.sent_today = orig

    def test_posts_reserve_only_while_agencies_have_work(self):
        w = watch.Watcher(None, start_run=lambda trig, **k: 1, probe_fetch=lambda u: (200, ""), sleep=lambda s: None)
        cfg = dict(self.cfg, agencies=dict(self.cfg.get("agencies") or {}, auto=True, daily_cap=15, reserve=4))
        self.assertEqual(w.agency_reserve(self.conn, cfg), 4)
        cfg["agencies"]["auto"] = False
        self.assertEqual(w.agency_reserve(self.conn, cfg), 0)


if __name__ == "__main__":
    unittest.main()
