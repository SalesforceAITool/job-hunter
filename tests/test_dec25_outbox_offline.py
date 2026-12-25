"""25 Dec: '[Errno 11001] getaddrinfo failed' (laptop offline) counted as a failed try for every queued nudge; 5 of
those and the follow-up was dropped. Not reaching Gmail now just waits."""
import smtplib
import socket
import time
import unittest
from unittest import mock

from test_backend_helpers import TempData
from jh import db, mailer, outbox

ACC = "jobs.one@example.com"


class OfflineOutbox(TempData, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.cfg = dict(self.cfg, email={"backend": "smtp", "address": ACC, "app_password": "a" * 16,
                                         "verify_recipients": False, "daily_cap": 12})
        jid = self.conn.execute("INSERT INTO jobs (company, role, status) VALUES ('Co','Salesforce Developer','contacted')"
                                ).lastrowid
        cid = self.conn.execute("INSERT INTO contacts (job_id, email) VALUES (?, 'r@co.example')", (jid,)).lastrowid
        self.eid = self.conn.execute("INSERT INTO emails (job_id, contact_id, kind, status, sender, queued, subject, body)"
                                     " VALUES (?,?,'initial','sending',?,1,'s','b')", (jid, cid, ACC)).lastrowid

    def _offline(self, *a, **k):
        raise mailer.MailError("SMTP send failed: [Errno 11001] getaddrinfo failed", network=True)

    def test_offline_does_not_use_a_try(self):
        now = time.time()
        res = outbox.tick(self.conn, self.cfg, now=now, send_fn=self._offline)
        self.assertIn("no network", res["waiting"])
        row = self.conn.execute("SELECT status, queued, attempts FROM emails WHERE id=?", (self.eid,)).fetchone()
        self.assertEqual((row["status"], row["queued"], row["attempts"] or 0), ("sending", 1, 0))
        # while the network is down the outbox does not even try (no burst of attempts)
        calls = []
        self.conn.execute("UPDATE emails SET next_try=NULL WHERE id=?", (self.eid,))
        res = outbox.tick(self.conn, self.cfg, now=now + 60, send_fn=lambda *a, **k: calls.append(1) or "<m@x>")
        self.assertEqual(calls, [])
        self.assertIn("no network", res["waiting"])
        # back online after the wait: it goes
        self.assertEqual(outbox.tick(self.conn, self.cfg, now=now + 400, send_fn=lambda *a, **k: "<m@x>"),
                         {"sent": self.eid})

    def test_mailer_flags_dns_failure_as_network(self):
        with mock.patch.object(smtplib, "SMTP_SSL", side_effect=socket.gaierror(11001, "getaddrinfo failed")):
            with self.assertRaises(mailer.MailError) as cm:
                mailer.send(self.cfg, "r@co.example", "s", "b")
        self.assertTrue(cm.exception.network)
        self.assertFalse(cm.exception.maybe_sent)

    def test_gmail_refusal_is_not_network(self):
        class S:
            def __init__(self, *a, **k): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def login(self, *a): pass
            def send_message(self, m): raise smtplib.SMTPDataError(550, b"5.4.5 Daily user sending limit exceeded")
        with mock.patch.object(smtplib, "SMTP_SSL", S):
            with self.assertRaises(mailer.MailError) as cm:
                mailer.send(self.cfg, "r@co.example", "s", "b")
        self.assertFalse(cm.exception.network)


if __name__ == "__main__":
    unittest.main()
