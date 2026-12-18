"""18 Dec: IDR's screening mail (idr-inc.com, "take the next step") was filed under the Next Ventures agency job."""
import os
import shutil
import sqlite3
import tempfile
import unittest

from jh import replies

IDR_MAIL = {"from_addr": "idrrecruiting@idr-inc.com",
            "subject": "Request for Screening | Senior Salesforce Developer  | idr",
            "text": "Hello Akshay Kumar! We received your application for the Senior Salesforce Developer position. "
                    "Thank you for your interest with us here at IDR! We invite you to take the next step"}


class MatchCompany(unittest.TestCase):
    def test_short_name_matches_domain_label(self):
        comps = [(2349, "IDR, Inc."), (1603, "Next Ventures")]
        self.assertEqual(replies.match_company(IDR_MAIL, comps), 2349)

    def test_generic_word_needs_the_phrase(self):
        self.assertIsNone(replies.match_company(IDR_MAIL, [(1603, "Next Ventures")]))
        mail = {"from_addr": "a@gmail.com", "subject": "Re: roles at Next Ventures", "text": ""}
        self.assertEqual(replies.match_company(mail, [(1603, "Next Ventures")]), 1603)

    def test_long_single_token_still_matches_alone(self):
        mail = {"from_addr": "no-reply@ats.io", "subject": "Thanks for applying at Tanisha", "text": ""}
        self.assertEqual(replies.match_company(mail, [(5, "Tanisha Systems")]), 5)

    def test_generic_compact_name_not_a_domain_match(self):
        mail = {"from_addr": "news@salesforce.com", "subject": "Trailhead", "text": ""}
        self.assertIsNone(replies.match_company(mail, [(6, "Salesforce")]))

    def test_old_behaviour_kept(self):
        comps = [(1, "NeuraFlash, an Accenture company"), (2, "Acme Health Inc"), (3, "Capgemini (via Vloforce)")]
        self.assertEqual(replies.match_company({"from_addr": "t@neuraflash.com", "subject": "x", "text": ""}, comps), 1)
        self.assertEqual(replies.match_company({"from_addr": "no-reply@greenhouse-mail.io",
                                                "subject": "Interview with Acme Health", "text": ""}, comps), 2)
        self.assertEqual(replies.match_company({"from_addr": "hr@capgemini.com", "subject": "x", "text": ""}, comps), 3)
        self.assertIsNone(replies.match_company({"from_addr": "a@b.io", "subject": "Hello", "text": ""}, comps))
        # a 3-letter name must equal a whole domain label, not a substring
        self.assertIsNone(replies.match_company({"from_addr": "x@idreams.com", "subject": "", "text": ""},
                                                [(9, "IDR, Inc.")]))


class Rematch(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.environ["JOBHUNTER_DATA"] = self.d
        from jh import db
        self.db = db
        self.conn = db.connect(os.path.join(self.d, "t.db")) if hasattr(db, "connect") else None
        if self.conn is None:
            self.skipTest("no db.connect")
        today = db.today_ist().isoformat()
        c = self.conn
        c.execute("INSERT INTO jobs (id, company, role, status, created_at, updated_at) VALUES"
                  " (1603,'Next Ventures','agency','replied',?,?)", (today, today))
        c.execute("INSERT INTO jobs (id, company, role, status, created_at, updated_at) VALUES"
                  " (2349,'IDR, Inc.','Senior Salesforce Developer','qualified',?,?)", (today, today))
        c.execute("INSERT INTO emails (job_id, kind, status) VALUES (1603,'initial','bounced')")
        c.execute("INSERT INTO portal_apps (job_id, status) VALUES (2349,'submitted')")
        c.execute("INSERT INTO replies (job_id, from_addr, subject, kind) VALUES (1603,'mailer-daemon','x','bounce')")
        c.execute("INSERT INTO replies (job_id, from_addr, subject, snippet, received_at, kind, category) VALUES"
                  " (1603,?,?,?,?,'inbound','call_request')",
                  (IDR_MAIL["from_addr"], IDR_MAIL["subject"], IDR_MAIL["text"], today + "T22:07:46+05:30"))
        c.execute("DELETE FROM app_meta WHERE k=?", (replies.REMATCH_KEY,))
        c.commit()

    def tearDown(self):
        self.conn.close()
        os.environ.pop("JOBHUNTER_DATA", None)
        shutil.rmtree(self.d, ignore_errors=True)

    def test_moves_reply_once(self):
        moved = replies.rematch_inbound(self.conn)
        self.assertEqual([(m["old_job"], m["new_job"]) for m in moved], [(1603, 2349)])
        st = dict(self.conn.execute("SELECT id, status FROM jobs").fetchall())
        self.assertEqual(st, {1603: "bounced", 2349: "replied"})
        self.assertEqual(self.conn.execute("SELECT job_id FROM replies WHERE kind='inbound'").fetchone()[0], 2349)
        self.assertEqual(replies.rematch_inbound(self.conn), [])


if __name__ == "__main__":
    unittest.main()
