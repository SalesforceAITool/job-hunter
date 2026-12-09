"""4 Dec daily review: "job board refresh failed: database is locked" (up to 15 a day) came from
boards.discover_from_db writing inside an open SELECT; discovery is now read-first, new-only and best effort."""
import sqlite3
import unittest

from test_backend_helpers import TempData
from jh import boards


class BoardsLockTests(TempData, unittest.TestCase):
    def test_discovery_reads_first_and_only_writes_new_boards(self):
        self.conn.execute("INSERT INTO jobs (company, role, apply_url) VALUES ('A','Dev','https://jobs.lever.co/acme/1')")
        self.conn.execute("INSERT INTO jobs (company, role, apply_url) VALUES ('B','Dev','https://jobs.lever.co/acme/2')")
        self.assertEqual(boards.discover_from_db(self.conn), 1)
        self.assertEqual(boards.discover_from_db(self.conn), 0)

    def test_locked_database_does_not_fail_active_boards(self):
        self.conn.execute("INSERT INTO jobs (company, role, apply_url) VALUES ('A','Dev','https://jobs.lever.co/newco/1')")

        class Locked:
            def __init__(self, real):
                self.real = real

            def execute(self, sql, *a):
                if sql.lstrip().upper().startswith("INSERT"):
                    raise sqlite3.OperationalError("database is locked")
                return self.real.execute(sql, *a)

        rows = boards.active_boards(Locked(self.conn))
        self.assertIsInstance(rows, list)


if __name__ == "__main__":
    unittest.main()
