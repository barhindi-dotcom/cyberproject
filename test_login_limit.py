import unittest
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from database import Database, hash_password


class LoginLimitTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "login.sqlite3"
        self.db = Database(self.path)
        self.password = b"Good1234"
        salt = b"example-test-salt"
        for username in ("alpha", "beta"):
            self.db.create_user(username, salt, hash_password(self.password, salt))

    def test_fifth_failure_blocks_correct_password_for_five_minutes(self):
        for minute in range(4):
            self.assertEqual(self.db.authenticate_user("alpha", None, now=100 + minute), (None, False))
        self.assertEqual(self.db.authenticate_user("alpha", b"Wrong123", now=104), (None, True))
        self.db = Database(self.path)
        self.assertEqual(self.db.authenticate_user("alpha", self.password, now=403), (None, True))
        self.assertIsNotNone(self.db.authenticate_user("beta", self.password, now=403)[0])
        self.assertIsNotNone(self.db.authenticate_user("alpha", self.password, now=404)[0])

    def test_only_one_authenticated_local_account_can_become_first_admin(self):
        with self.assertRaisesRegex(ValueError, "Could not verify"):
            self.db.bootstrap_admin("alpha", b"Wrong123")
        self.db.create_google_user("google", "subject", "google@example.com")
        with self.assertRaisesRegex(ValueError, "Could not verify"):
            self.db.bootstrap_admin("google", self.password)
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(connection.execute("SELECT DISTINCT role FROM users").fetchall(), [("user",)])

        def attempt(username):
            try:
                self.db.bootstrap_admin(username, self.password)
            except ValueError as error:
                self.assertIn("already exists", str(error))
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertEqual(sum(workers.map(attempt, ("alpha", "beta"))), 1)
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone(), (1,))

    def test_success_clears_counter_and_unknown_username_has_same_limit(self):
        for _ in range(4):
            self.assertEqual(self.db.authenticate_user("alpha", None, now=100), (None, False))
        self.assertIsNotNone(self.db.authenticate_user("alpha", self.password, now=101)[0])
        for _ in range(4):
            self.assertEqual(self.db.authenticate_user("alpha", None, now=102), (None, False))
        for number in range(5):
            self.assertEqual(
                self.db.authenticate_user("unknown", self.password, now=103), (None, number == 4)
            )

    def test_concurrent_failures_cannot_bypass_limit(self):
        with ThreadPoolExecutor(max_workers=6) as threads:
            results = list(threads.map(
                lambda _: self.db.authenticate_user("alpha", b"Wrong123", now=100), range(6)
            ))
        self.assertEqual(results.count((None, False)), 4)
        self.assertEqual(results.count((None, True)), 2)
        self.assertEqual(self.db.authenticate_user("alpha", self.password, now=101), (None, True))
