import json
import unittest
from threading import Lock
from time import monotonic
from unittest.mock import Mock

from client import Client
from load_limits import RateLimiter
from server import Server


class LogoutTests(unittest.TestCase):
    def test_revokes_only_the_presented_token(self):
        server = Server.__new__(Server)
        server._sessions_lock = Lock()
        server._account_limits = RateLimiter(12, 2)
        server.database = Mock()
        server.season = "2026/2027"
        server.database.catalog_players.return_value = []
        server.database.round_player_points.return_value = {"round": 1, "points": {}, "window_check_at": None}
        server.security_log = Mock()
        server.database.load_team.return_value = None
        server.fantasy_team = Mock()
        server.database.market_state.return_value = {"team": None, "price_units": {}, "cash_units": 1000, "team_value_units": 1000}
        expiry = monotonic() + 900
        server.sessions = {"first": (1, expiry), "second": (2, expiry)}

        def request(action, token):
            return json.loads(server._reply((json.dumps({"action": action, "token": token}) + "\n").encode()))

        client = Client.__new__(Client)
        client._token = "first"
        client._team_request = request
        self.assertTrue(client.load_team()["ok"])
        self.assertTrue(client.logout()["ok"])
        self.assertIsNone(client._token)
        self.assertFalse(request("load_team", "first")["ok"])
        self.assertFalse(request("list_leagues", "first")["ok"])
        self.assertTrue(request("load_team", "second")["ok"])
        self.assertTrue(request("logout", "first")["ok"])

    def test_retries_logout_after_network_failure(self):
        client = Client.__new__(Client)
        client._token = "first"
        client._team_request = Mock(side_effect=OSError)
        with self.assertRaises(OSError):
            client.logout()
        self.assertEqual(client._token, "first")
        client._team_request = Mock(return_value={"ok": True})
        self.assertTrue(client.logout()["ok"])
        self.assertIsNone(client._token)
