"""29 Dec daily review: W2-only and 14+ years titles passed the free Easy Apply title filter."""
import unittest

from test_backend_helpers import TempData
from jh import db, watch


class TitleW2Years(TempData, unittest.TestCase):
    def test_rejected(self):
        for t in ["Senior Salesforce Engineer(w2 only)", "Salesforce Developer-W2 Position",
                  "Senior Salesforce Developer (14+years)", "Salesforce Developer 8-10 Yrs"]:
            self.assertFalse(watch.ea_title_ok(t, "us"), t)

    def test_kept(self):
        for t in ["Salesforce Developer", "Lead Salesforce Developer with Vlocity exp(5-9 Years)",
                  "Salesforce Developer (5-7 years)", "Salesforce Developer - W2 or C2C remote",
                  "Salesforce CPQ Developer with 6+ years"]:
            self.assertTrue(watch.ea_title_ok(t, "us"), t)

    def test_w2_check_skipped_for_india(self):
        self.assertTrue(watch.ea_title_ok("Salesforce Developer W2", "india"))

    def test_record_cards_stores_reason(self):
        conn = db.connect()
        try:
            new = watch.record_cards(conn, "us", [
                {"ext_id": "91", "title": "Senior Salesforce Engineer(w2 only)", "company": "RK", "location": "",
                 "url": "u91", "listed": ""},
                {"ext_id": "92", "title": "Salesforce Developer", "company": "Good Co", "location": "",
                 "url": "u92", "listed": ""}])
            self.assertEqual([c["ext_id"] for c in new], ["92"])
            row = conn.execute("SELECT status, reason FROM watch_seen WHERE ext_id='91'").fetchone()
            self.assertEqual((row[0], row[1]), ("ignored", "W2 only (US employment)"))
        finally:
            conn.close()

    def test_already_queued_w2_card_not_handed_out(self):
        conn = db.connect()
        try:
            now = db.now_iso()
            conn.execute("INSERT INTO watch_seen (ext_id, title, company, region, url, status, first_seen)"
                         " VALUES ('93','Salesforce Developer-W2 Position','B','us','u93','queued',?)", (now,))
            conn.execute("INSERT INTO watch_seen (ext_id, title, company, region, url, status, first_seen)"
                         " VALUES ('94','Salesforce Developer','C','us','u94','queued',?)", (now,))
            self.assertEqual([q["ext_id"] for q in watch.fresh_queue(conn, 5)], ["94"])
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
