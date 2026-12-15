"""15 Dec: stored replies re-read once with today's classifier; the Xoriant row stops being a call request."""
import tempfile
import unittest
from pathlib import Path

from jh import db, replies

XORIANT = ("Hi Akshay, Candidate should be based within USA which is mandatory. Thanks Get Outlook for Android "
           "________________________________ From: Akshay Verma Sent: Monday Subject: CPQ + SAP integration "
           "Happy to jump on a short call this week.")


class ReplyReclass(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "jh.db"
        self.conn = db.connect(self.path)
        self.conn.execute("DELETE FROM app_meta WHERE k=?", (replies.RECLASS_KEY,))
        ins = "INSERT INTO replies(id, from_addr, subject, snippet, kind, category, draft) VALUES(?,?,?,?,?,?,?)"
        self.conn.execute(ins, (1, "sameer@xoriant.com", "Re: CPQ + SAP", XORIANT, "reply", "call_request", 1))
        self.conn.execute(ins, (2, "a@b.com", "Interview", "Can we schedule an interview on Teams tomorrow at 10",
                                "reply", "interview", 0))
        self.conn.execute(ins, (3, "c@d.com", "Re: role", "Please send me your updated resume", "reply",
                                "info_request", 1))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def cat(self, i):
        return tuple(self.conn.execute("SELECT category, draft FROM replies WHERE id=?", (i,)).fetchone())

    def test_one_line_outlook_snippet_is_cut(self):
        self.assertNotIn("short call", replies.own_text(XORIANT))
        self.assertEqual(replies.classify("Re: CPQ", XORIANT), "rejection")

    def test_only_rejections_change_and_draft_dropped(self):
        changed = replies.reclassify_stored(self.conn)
        self.assertEqual([c["id"] for c in changed], [1])
        self.assertTrue(changed[0]["had_draft"])
        self.assertEqual(self.cat(1), ("rejection", 0))
        self.assertEqual(self.cat(2), ("interview", 0))
        self.assertEqual(self.cat(3), ("info_request", 1))

    def test_runs_once(self):
        replies.reclassify_stored(self.conn)
        self.conn.execute("UPDATE replies SET category='call_request' WHERE id=1")
        self.assertEqual(replies.reclassify_stored(self.conn), [])
        self.assertEqual(self.cat(1)[0], "call_request")

    def test_runs_on_connect(self):
        self.conn.close()
        self.conn = db.connect(self.path)
        self.assertEqual(self.cat(1), ("rejection", 0))


if __name__ == "__main__":
    unittest.main()
