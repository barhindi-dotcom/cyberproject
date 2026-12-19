import json
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from protocol import MAX_MESSAGE_BYTES, validate_request
from database import Database
from server import Server


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.server = Server.__new__(Server)
        self.server.database = Mock()
        self.server.security_log = Mock()

    def test_malformed_frames_are_rejected(self):
        for request in (
            b"\xff\n", b"{not-json}\n", b'{"action":"login","action":"register"}\n',
            b'{"action":"login","password":NaN}\n', b'{"action":"load_team"}',
            b"x" * MAX_MESSAGE_BYTES + b"\n",
        ):
            with self.subTest(request=request[:40]):
                self.assertEqual(self.server._reply(request), b"ERROR\n")
        nested = self.server._reply(b"[" * 1200 + b"]" * 1200 + b"\n")
        if nested != b"ERROR\n":
            self.assertFalse(json.loads(nested)["ok"])
        self.assertEqual(self.server._reply(b"PING\n"), b"PONG\n")

    def test_invalid_fields_are_rejected_before_database_access(self):
        messages = [
            [], {"action": []}, {"action": "unknown"},
            {"action": "login", "username": "alpha"},
            {"action": "login", "username": "alpha", "password": []},
            {"action": "register", "username": "alpha", "password": "Good1234", "email": "old@example.com"},
            {"action": "google_begin", "port": True},
            {"action": "google_create", "ticket": {}, "username": "alpha"},
            {"action": "validate_team", "player_ids": ["\ud800"] + [f"p{i}" for i in range(10)], "captain_id": "\ud800"},
            {"action": "load_team", "token": {}},
            {"action": "load_team", "token": "abc", "user_id": 2},
            {"action": "list_leagues", "token": "abc", "offset": True},
            {"action": "round_score", "token": "abc", "season": "2026/2027", "round": "14"},
            {"action": "save_team", "token": "abc", "player_ids": [{}] * 11, "captain_id": "p0"},
        ]
        for message in messages:
            with self.subTest(message=message):
                result = json.loads(self.server._reply((json.dumps(message) + "\n").encode()))
                self.assertFalse(result["ok"])
        self.assertEqual(self.server.database.mock_calls, [])

    def test_normal_requests_validate(self):
        players = [f"p{i}" for i in range(11)]
        validate_request({"action": "register", "username": "alpha", "password": "Good1234"})
        validate_request({"action": "save_team", "token": "abc", "player_ids": players, "captain_id": "p0"})
        validate_request({"action": "league_table", "token": "abc", "code": "ABCDEF123456", "offset": 0})

    def test_concurrent_case_insensitive_username_registration(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "test.sqlite3"
            self.server.database = Database(path)

            def register(username):
                request = {"action": "register", "username": username, "password": "Test1234"}
                return json.loads(self.server._reply((json.dumps(request) + "\n").encode()))

            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(register, ("Example", "example")))
            self.assertEqual(sum(result["ok"] for result in results), 1)
            self.assertIn({"ok": False, "error": "Username already exists."}, results)
            with closing(sqlite3.connect(path)) as connection:
                self.assertEqual(connection.execute("SELECT username FROM users").fetchall(), [("example",)])
