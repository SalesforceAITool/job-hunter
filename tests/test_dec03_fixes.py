"""3 Dec fixes, from the laptop's data:
* nudge 1 was queued at 00:14 for first emails sent at 15:52-16:48 the same day (8 h later; "1 business day" was a
  calendar date) -> a nudge waits at least 24 h after our last email in the thread;
* INDI Staffing's automatic "We've received your job application - Next Steps" was stored as a human reply and the
  job set to 'replied' -> it is an acknowledgement ('ack').
"""
import time
import unittest
from datetime import date, datetime, timedelta


from test_backend_helpers import TempData
from jh import db, followups, ligate, replies

INDI = ("Hi, Akshay Kumar, Thank you for submitting your application via LinkedIn. We've forwarded your details to our "
        "clients, who will be in touch with you directly to guide you through the next steps of the process.")


class AckTests(unittest.TestCase):
    def test_ats_acknowledgements_are_ack(self):
        self.assertEqual(replies.classify("We've received your job application - Next Steps", INDI), "ack")
        self.assertEqual(replies.classify("We’ve received your job application", ""), "ack")
        self.assertEqual(replies.classify("Your application", "Thank you for submitting your application."), "ack")

    def test_real_replies_still_win(self):
        self.assertEqual(replies.classify("We've received your application", "Can we schedule an interview tomorrow?"),
                         "interview")
        self.assertEqual(replies.classify("Re: Salesforce", "Please share your updated resume and notice period"),
                         "info_request")


class NudgeGapTests(unittest.TestCase):
    def thread(self, sent_at):
        return {"sent_at": sent_at, "emails": [{"kind": "initial", "status": "sent", "sent_at": sent_at}]}

    def test_eight_hours_is_too_soon(self):
        sent = (db.now() - timedelta(hours=8)).replace(microsecond=0).isoformat()
        self.assertTrue(followups._too_soon(self.thread(sent), db.today_ist()))

    def test_after_a_day_it_is_due(self):
        sent = (db.now() - timedelta(hours=25)).replace(microsecond=0).isoformat()
        self.assertFalse(followups._too_soon(self.thread(sent), db.today_ist()))

    def test_last_email_counts_not_the_first(self):
        t = self.thread((db.now() - timedelta(days=5)).replace(microsecond=0).isoformat())
        t["emails"].append({"kind": "nudge1", "status": "sent",
                            "sent_at": (db.now() - timedelta(hours=3)).replace(microsecond=0).isoformat()})
        self.assertTrue(followups._too_soon(t, db.today_ist()))

    def test_queued_rows_do_not_count(self):
        t = self.thread((db.now() - timedelta(days=3)).replace(microsecond=0).isoformat())
        t["emails"].append({"kind": "nudge1", "status": "sending", "sent_at": db.now_iso()})
        self.assertFalse(followups._too_soon(t, db.today_ist()))

    def test_no_sent_email_is_not_blocked(self):
        self.assertFalse(followups._too_soon({"emails": []}, db.today_ist()))


class LinkedInLadderTests(TempData, unittest.TestCase):
    """The public list answered 429 / 200 / 429 ... for 5 days and the ladder never got past 30 min."""

    def setUp(self):
        super().setUp()
        ligate._st.update(last=0.0, until=None, strikes=0, struck_at=None)

    def tearDown(self):
        ligate._st.update(last=0.0, until=0.0, strikes=0, struck_at=0.0)
        super().tearDown()

    def hit(self, code):
        ligate._st.update(until=0.0, last=0.0)            # the pause is over: the next request goes out
        return ligate.get("https://www.linkedin.com/jobs-guest/x", fetch=lambda u, t: (code, ""))

    def test_good_answer_between_strikes_does_not_reset(self):
        self.hit(429)
        self.hit(200)
        self.hit(429)
        self.assertEqual(ligate._st["strikes"], 2)

    def test_ladder_reaches_four_hours(self):
        for _ in range(6):
            self.hit(429)
        self.assertEqual(ligate._st["strikes"], 5)
        self.assertGreater(ligate.cooling_until() - time.time(), 239 * 60)

    def test_quiet_for_four_hours_clears(self):
        self.hit(429)
        ligate._st["struck_at"] = time.time() - ligate.STRIKE_MEMORY_S - 1
        self.hit(200)
        self.assertEqual(ligate._st["strikes"], 0)


if __name__ == "__main__":
    unittest.main()
