"""25 Dec: the daily report names what only Akshay can fix (Claude login expired / Job Hunter Chrome not connected)
in the subject and at the top, even when the 30-min retry timer has run out."""
import time
import unittest
from datetime import datetime

from test_backend_helpers import TempData
from jh import chromegate, db, enginegate, report


def ist(y, mo, d, h):
    return datetime(y, mo, d, h, tzinfo=db.IST)


class ReportAction(TempData, unittest.TestCase):
    def render(self):
        s = report.collect(self.conn, ist(2026, 12, 25, 0), ist(2026, 12, 25, 23))
        return s, report.render(s)

    def test_no_action_when_all_ok(self):
        s, (subject, text, html) = self.render()
        self.assertEqual(s["action"], "")
        self.assertNotIn("ACTION NEEDED", subject + text + html)

    def test_expired_login_shown_after_timer_ran_out(self):
        enginegate.mark_login_down(self.conn, now=time.time() - 7 * 86400)   # timer long over
        self.assertEqual(enginegate.blocked(self.conn), "")
        s, (subject, text, html) = self.render()
        self.assertTrue(subject.startswith("ACTION NEEDED: Claude login expired"))
        self.assertIn("claude auth login", text)
        self.assertIn("ACTION NEEDED", html)
        self.assertIn("claude auth login", report.health(s)["action"])

    def test_login_ok_clears_it(self):
        enginegate.mark_login_down(self.conn)
        enginegate.mark_login_ok(self.conn)
        self.assertEqual(self.render()[0]["action"], "")

    def test_chrome_not_connected(self):
        chromegate._set(self.conn, chromegate.UNTIL_KEY, time.time() - 3600)
        subject = self.render()[1][0]
        self.assertTrue(subject.startswith("ACTION NEEDED: Job Hunter Chrome not connected"))
        chromegate.mark_ok(self.conn)
        self.assertEqual(self.render()[0]["action"], "")


if __name__ == "__main__":
    unittest.main()
