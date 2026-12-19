import json
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from unittest.mock import Mock, patch

from database import Database, hash_password
from email_service import EmailDeliveryError, GmailSender, normalize_email
from server import Server


class VerificationTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.sqlite3"
        self.server = Server.__new__(Server)
        self.server.database = Database(self.path)
        self.server._mail_sender = Mock()
        self.server.security_log = Mock()
        self.server.sessions = {}
        self.server._sessions_lock = Lock()
        self.season = "2026/2027"

    def request(self, action, username="alpha", password="Good1234", **fields):
        message = {"action": action, "username": username, "password": password, **fields}
        return json.loads(self.server._reply((json.dumps(message) + "\n").encode()))

    def register(self, username="alpha", email="Alpha@example.com"):
        return self.request("register", username, email=email)

    def code(self):
        return self.server._mail_sender.send_code.call_args.args[1]

    def test_registration_verification_and_both_login_identifiers(self):
        self.assertTrue(self.register()["email_sent"])
        code = self.code()
        self.assertEqual(len(code), 6)
        self.assertFalse(self.request("login")["ok"])
        self.assertTrue(self.request("login")["verification_required"])
        self.assertFalse(self.request("login", "alpha@example.com")["ok"])
        self.assertEqual(self.server.sessions, {})
        self.assertEqual(self.server.database.league_table(1, None, season=self.season)["standings"], [])
        self.assertFalse(self.register("beta", "ALPHA@EXAMPLE.COM")["ok"])
        self.assertFalse(self.request("verify_email", code="not-a-code")["ok"])
        wrong = f"{(int(code) + 1) % 1000000:06d}"
        self.assertFalse(self.request("verify_email", code=wrong)["ok"])
        # The code and reservation survive a server/database restart.
        self.server.database = Database(self.path)
        self.assertTrue(self.request("verify_email", code=code)["ok"])
        self.assertFalse(self.request("verify_email", code=code)["ok"])
        self.assertFalse(self.register("beta", "alpha@example.com")["ok"])
        for identifier in ("ALPHA", "ALPHA@EXAMPLE.COM"):
            response = self.request("login", identifier)
            self.assertTrue(response["ok"])
            self.assertEqual(response["username"], "alpha")
        self.assertEqual(self.server.database.league_table(1, None, season=self.season)["standings"][0]["username"], "alpha")
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(connection.execute("SELECT email, registration_pending FROM users").fetchone(), ("Alpha@example.com", 0))
            self.assertEqual(connection.execute("SELECT count(*) FROM email_verifications").fetchone()[0], 0)

    def test_code_expiry_attempt_limit_resend_and_old_code_invalidated(self):
        db = self.server.database
        salt = b"password-salt"
        code_salt = b"code-salt"
        digest = hash_password(b"Good1234", salt)
        user = db.register_pending("alpha", "alpha@example.com", salt, digest,
                                   code_salt, hash_password(b"123456", code_salt), now=100)
        with self.assertRaisesRegex(ValueError, "Wait one minute"):
            db.issue_email_code(user, code_salt, hash_password(b"654321", code_salt), now=159)
        for _ in range(5):
            self.assertEqual(db.verify_email_code(user, "000000", now=150), "Incorrect verification code.")
        self.assertIn("Too many", db.verify_email_code(user, "123456", now=151))
        db.issue_email_code(user, code_salt, hash_password(b"654321", code_salt), now=160)
        self.assertEqual(db.verify_email_code(user, "123456", now=161), "Incorrect verification code.")
        self.assertIn("expired", db.verify_email_code(user, "654321", now=760))
        db.issue_email_code(user, code_salt, hash_password(b"111111", code_salt), now=761)
        self.assertIsNone(db.verify_email_code(user, "111111", now=762))
        self.assertIsNotNone(db.verify_email_code(user, "111111", now=763))

    def test_duplicate_email_is_atomic_under_concurrent_registration(self):
        with ThreadPoolExecutor(max_workers=2) as threads:
            results = list(threads.map(lambda name: self.register(name, "same@example.com"), ("alpha", "beta")))
        self.assertEqual(sum(result["ok"] for result in results), 1)
        self.assertTrue(any("Email is already" in result.get("error", "") for result in results))
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM users").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM email_verifications").fetchone()[0], 1)

    def test_link_existing_account_and_shared_login_lock(self):
        db = self.server.database
        salt = b"password-salt"
        db.create_user("legacy", salt, hash_password(b"Good1234", salt))
        user_id = db.find_user("legacy")[0]
        db.save_team(user_id, [f"p{i}" for i in range(11)], "p0")
        self.assertTrue(self.request("login", "legacy")["ok"])
        self.assertTrue(self.request("request_email", "legacy", email="legacy@example.com")["email_sent"])
        self.assertTrue(self.request("login", "legacy")["ok"])
        self.assertFalse(self.request("login", "legacy@example.com")["ok"])
        self.assertTrue(self.request("verify_email", "legacy", code=self.code())["ok"])
        self.assertTrue(self.request("login", "legacy@example.com")["ok"])
        self.assertEqual(db.load_team(user_id)["captain_id"], "p0")
        for identifier in ("legacy", "LEGACY@EXAMPLE.COM", "legacy", "legacy@example.com", "LEGACY"):
            self.assertFalse(self.request("login", identifier, "Wrong123")["ok"])
        self.assertIn("5 minutes", self.request("login", "legacy@example.com")["error"])
        self.assertFalse(self.request("request_email", "legacy", email="other@example.com")["ok"])

    def test_missing_or_failed_delivery_does_not_enable_account(self):
        self.server._mail_sender = None
        with patch("server.GmailSender.configured", return_value=None):
            self.assertFalse(self.register()["ok"])
        self.assertIsNone(self.server.database.find_user("alpha"))
        self.server._mail_sender = Mock()
        self.server._mail_sender.send_code.side_effect = EmailDeliveryError("Cannot deliver")
        response = self.register()
        self.assertTrue(response["ok"])
        self.assertFalse(response["email_sent"])
        self.assertFalse(self.request("login")["ok"])
        self.assertFalse(self.request("resend_email")["ok"])
        self.assertEqual(self.server.sessions, {})

    def test_email_format_and_encrypted_smtp_message(self):
        for malformed in ("", "x", "a..b@example.com", "a@example", "a@exam_ple.com", "a@example.com\nBcc:x@example.com"):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                normalize_email(malformed)
        self.assertEqual(normalize_email("A+tag@EXAMPLE.COM"), "A+tag@example.com")
        sender = GmailSender("sender@gmail.com", "app-password")
        with patch("email_service.smtplib.SMTP_SSL") as smtp_factory:
            smtp = smtp_factory.return_value.__enter__.return_value
            sender.send_code("recipient@example.com", "123456")
            smtp.login.assert_called_once_with("sender@gmail.com", "app-password")
            message = smtp.send_message.call_args.args[0]
            self.assertEqual(message["To"], "recipient@example.com")
            self.assertIn("123456", message.get_content())
            self.assertEqual(smtp_factory.call_args.args, ("smtp.gmail.com", 465))
            self.assertTrue(smtp_factory.call_args.kwargs["context"].check_hostname)
