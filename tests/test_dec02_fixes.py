"""2 Dec fixes, from the laptop's data:
* Wynwood Tech's "received applications from other candidates which they believe are a better fit" was stored as
  'other', and its nudge stayed queued -> rejection wording + queued nudges leave the outbox after a reply;
* 52 queued rows went out oldest first (India nudges from 27 Nov ahead of US/EU threads) -> first emails, then
  outside-India threads, then India;
* rows 359-361 (10-11 Nov, Gmail 5.4.5, queued=0) were never sent but counted as contacted -> failed.
"""
import unittest
from datetime import timedelta
from unittest import mock

from test_backend_helpers import RESUME, TempData
from test_nov27_outbox import FakeBox, smtp_cfg
from jh import actions, boards, config, db, mailer, outbox, replies


WYNWOOD = ("Hello Akshay, Thanks again for your interest in the following position: 755 - Agentforce Experts At this "
           "point, our team has received applications from other candidates which they believe are a better fit for "
           "this position. Should anything change, we'll circle back to you.")


class RejectionWordingTests(unittest.TestCase):
    def test_better_fit_is_a_rejection(self):
        self.assertEqual(replies.classify("Feedback regarding your application", WYNWOOD), "rejection")
        self.assertEqual(replies.classify("Update", "We have decided not to proceed with your profile."), "rejection")

    def test_positive_fit_stays_positive(self):
        self.assertEqual(replies.classify("Re: role", "You'd be a great fit, can we schedule a time for an interview?"),
                         "interview")
        self.assertEqual(replies.classify("Re", "You look like a strong fit, could we have a quick call?"),
                         "call_request")


class OutboxReplyAndOrderTests(TempData, unittest.TestCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(mailer, "mailbox", FakeBox)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cfg = smtp_cfg(self.cfg)
        config.save(self.cfg)

    def thread(self, company, location, addr, kind="nudge1"):
        job = actions.save_job(self.conn, 1, "posts", "posts", company, "Salesforce Developer")["job_id"]
        self.conn.execute("UPDATE jobs SET location=? WHERE id=?", (location, job))
        cid = actions.save_contact(self.conn, 1, "posts", job, "R", "Recruiter", addr, "post")["contact_id"]
        sender = self.cfg["email"]["address"]
        cur = self.conn.execute("INSERT INTO emails (job_id, contact_id, kind, subject, body, status, sent_at, sender,"
                                " queued) VALUES (?,?,?,?,?,'sending',?,?,1)",
                                (job, cid, kind, "s", "b", db.now_iso(), sender))
        return job, cid, cur.lastrowid

    def test_reply_cancels_a_queued_nudge(self):
        job, cid, eid = self.thread("Wynwood", "Remote (German client)", "rec@wynwd.example")
        self.conn.execute("INSERT INTO replies (contact_id, job_id, from_addr, subject, received_at, kind, category)"
                          " VALUES (?,?,?,?,?,'reply','rejection')", (cid, job, "rec@wynwd.example", "x", db.now_iso()))
        self.assertEqual([r["id"] for r in outbox.pending_rows(self.conn)], [])
        self.assertEqual(outbox.cancel_replied(self.conn), 1)
        row = self.conn.execute("SELECT status, queued FROM emails WHERE id=?", (eid,)).fetchone()
        self.assertEqual((row["status"], row["queued"]), ("cancelled", 0))

    def test_stop_nudges_cancels_too(self):
        job, cid, eid = self.thread("Acme", "Remote", "a@acme.example")
        self.conn.execute("UPDATE contacts SET stop_nudges=1 WHERE id=?", (cid,))
        self.assertEqual(outbox.cancel_replied(self.conn), 1)

    def test_order_initial_then_outside_india_then_india(self):
        _, _, india = self.thread("IndCo", "Remote (India)", "a@ind.example")
        _, _, us = self.thread("UsCo", "United States", "b@us.example")
        _, _, init = self.thread("NewCo", "Remote (India)", "c@new.example", kind="initial")
        self.assertEqual([r["id"] for r in outbox.pending_rows(self.conn)], [init, us, india])

    def test_stranded_limit_rows_become_failed(self):
        job, cid, eid = self.thread("Runmap", "India (Remote)", "hr@runmap.example", kind="initial")
        old = (db.now() - timedelta(days=20)).replace(microsecond=0).isoformat()
        self.conn.execute("UPDATE emails SET queued=0, sent_at=?, error=? WHERE id=?",
                          (old, "SMTP send failed: (550, b'5.4.5 Daily user sending limit exceeded.')", eid))
        self.assertEqual(outbox.fail_stranded(self.conn), 1)
        self.assertEqual(self.conn.execute("SELECT status FROM emails WHERE id=?", (eid,)).fetchone()[0], "failed")


class SeedTests(unittest.TestCase):
    def test_keywords_board_seeded(self):
        self.assertIn(("workable", "keywords-intl1"), boards.SEED_BOARDS)


if __name__ == "__main__":
    unittest.main()
