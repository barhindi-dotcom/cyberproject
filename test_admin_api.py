import json
import unittest
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from database import Database
from gemini_api import GeminiAPI
from load_limits import RateLimiter
from server import Server
from sports_api_pro import SportsAPIPro, SportsAPIProReserved, scoring_priority


class AdminApiTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Database(Path(folder.name) / "test.sqlite3")
        for name, role in (("manager", "admin"), ("player", "user")):
            self.db.create_user(name, b"salt", b"hash", role=role)
        self.user = self.db.find_user("player")[0]
        self.server = Server.__new__(Server)
        self.server.database = self.db
        self.server.season = "2026/2027"
        self.server._account_limits = RateLimiter(50, 2)
        self.server._sessions_lock = Lock()
        self.server.security_log = Mock()
        self.server.sessions = {name: (self.db.find_user(name)[0], monotonic() + 120)
                                for name in ("manager", "player")}
        self.server.gemini = GeminiAPI()
        self.server.gemini.observer = self.server._provider_observer("gemini")
        self.server.sports_api = SportsAPIPro()
        self.server.sports_api.observer = self.server._provider_observer("sports")

    def request(self, action, token="manager", **fields):
        payload = (json.dumps({"action": action, "token": token, **fields}) + "\n").encode()
        return json.loads(self.server._reply(payload))

    def test_settings_are_admin_only_validated_and_applied_to_chat_immediately(self):
        settings = dict(gemini_daily=2, gemini_interval=30, sports_match_reserve=35, sports_no_match_reserve=10)
        self.assertFalse(self.request("admin_api_overview", token="player")["ok"])
        self.assertFalse(self.request("admin_api_check", token="unknown", provider="sports")["ok"])
        self.assertFalse(self.request("admin_api_settings", **{**settings, "sports_match_reserve": 101})["ok"])
        result = self.request("admin_api_settings", **settings)
        self.assertTrue(result["ok"])
        self.assertEqual(result["settings"], settings)
        self.assertEqual(Database(self.db.path).api_settings(), settings)
        now = datetime(2026, 12, 30, 12).timestamp()
        self.assertTrue(self.db.reserve_gemini_request(self.user, now))
        self.assertFalse(self.db.reserve_gemini_request(self.user, now + 29))
        self.assertTrue(self.db.reserve_gemini_request(self.user, now + 30))
        with self.assertRaisesRegex(ValueError, "הגעת למכסה"):
            self.db.reserve_gemini_request(self.user, now + 60)
        self.assertEqual(self.db.api_overview(self.server.season, now)["gemini_local_remaining"], 438)
        self.assertEqual(self.db.sports_request_reserve(self.server.season, now), 10)
        fixture = ("fixture", self.server.season, 17, now + 60, "Home", "Away", "SCHEDULED", None, None)
        self.db.update_transfer_windows(self.server.season, [], now, fixtures=[fixture])
        self.assertEqual(self.db.sports_request_reserve(self.server.season, now), 35)

    def test_sports_reserve_protects_remaining_quota_but_allows_scoring(self):
        api = self.server.sports_api
        api.request_reserve = lambda _now: 25
        reset = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        status = {"success": True, "account": {"email": "private@example.com"},
                  "usage": {"daily_limit": 100, "remaining": 25, "reset_at": reset}}
        metered = BytesIO(b'{"success":true,"data":{"incidents":[]}}')
        metered.headers = {"x-ratelimit-limit": "100", "x-ratelimit-remaining": "24", "x-ratelimit-reset": reset}
        with patch.object(api, "_api_key", return_value="private-key"), patch.object(
            api._opener, "open", side_effect=[BytesIO(json.dumps(status).encode()), metered]
        ) as transport:
            checked = self.request("admin_api_check", provider="sports")
            self.assertEqual(checked["providers"]["sports"]["remaining"], 25)
            self.assertNotIn("private", json.dumps(checked))
            with self.assertRaises(SportsAPIProReserved):
                api.match_incidents(1)
            self.assertEqual(transport.call_count, 1)
            priority = scoring_priority.set(True)
            try:
                self.assertEqual(api.match_incidents(1), [])
            finally:
                scoring_priority.reset(priority)
        result = self.request("admin_api_overview")
        self.assertEqual(result["providers"]["sports"]["remaining"], 24)
        self.assertEqual(result["errors"], [])

    def test_provider_errors_are_sanitized_and_check_time_is_preserved(self):
        model = {"name": f"models/{GeminiAPI.MODEL}", "supportedGenerationMethods": ["generateContent"]}
        error = HTTPError("https://example.invalid/?key=secret", 403, "secret", {}, BytesIO(b"secret"))
        with patch.object(self.server.gemini, "api_key", return_value="secret"), patch(
            "gemini_api.urlopen", side_effect=[BytesIO(json.dumps(model).encode()), error]
        ):
            connected = self.request("admin_api_check", provider="gemini")
            self.assertEqual(connected["providers"]["gemini"]["state"], "connected")
            failed = self.request("admin_api_check", provider="gemini")
        self.assertEqual(failed["providers"]["gemini"]["state"], "failed")
        self.assertIsNotNone(failed["providers"]["gemini"]["checked_at"])
        self.assertEqual(failed["errors"][0]["status_code"], 403)
        self.assertNotIn("secret", json.dumps(failed))
