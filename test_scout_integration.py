import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from client import Client
from gemini_api import GeminiError
from server import Server
from scout_chat import ACCOUNT_DAILY_LIMIT_MESSAGE, SHARED_DAILY_LIMIT_MESSAGE, scout_prompt


class ScoutIntegrationTests(unittest.TestCase):
    def test_named_player_question_excludes_unrelated_market_candidates(self):
        players = [{"player_id": key, "name": name, "position": "MID", "price_millions": 10}
                   for key, name in (("dor", "דור פרץ"), ("james", "ג׳יימס טברנייר"), ("roy", "רועי משפתי"))]
        recommendations = {row["player_id"]: {"score": 8} for row in players}
        prompt = scout_prompt("האם כדאי לי לשים את דור פרץ?", [], {}, None, players, recommendations)
        context = json.loads(prompt.split("\n", 1)[1])
        self.assertIsNone(context["saved_squad"])
        self.assertEqual([(row["player_id"], row["in_saved_squad"]) for row in context["players"]], [("dor", False)])

    def test_scout_uses_project_data_and_rejects_logged_out_requests(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        server = Server(database_path=Path(directory.name) / "scout.sqlite3")
        self.addCleanup(server.security_log.close)
        client = Client()
        client._exchange = lambda request, **kwargs: server._reply(request)
        self.assertTrue(client.register("scouttest", "Testpass123")["ok"])
        ok, _ = client.login("scouttest", "Testpass123")
        self.assertTrue(ok)
        server.gemini.generate = Mock(return_value="אין המלצה זמינה לפי הנתונים הקיימים.")
        response = client.scout_chat("איזה מגן מומלץ עד 8 מיליון?", [])
        self.assertTrue(response["ok"])
        prompt, reserve = server.gemini.generate.call_args.args
        context = json.loads(prompt.split("\n", 1)[1])
        self.assertEqual(context["players"], [])
        self.assertIsNone(context["saved_squad"])
        self.assertEqual(context["rules"]["lineup"]["starting_budget_millions"], 120)
        self.assertTrue(reserve())

        def generate_after_reserving(_prompt, reserve_request):
            reserve_request()
            return "תשובה"

        server.gemini.generate.side_effect = generate_after_reserving
        server.database.reserve_gemini_request = Mock()
        for message in (ACCOUNT_DAILY_LIMIT_MESSAGE, SHARED_DAILY_LIMIT_MESSAGE):
            server.database.reserve_gemini_request.side_effect = ValueError(message)
            response = client.scout_chat("מה התקציב?", [])
            self.assertFalse(response["ok"])
            self.assertEqual(response["error"], message)

        server.gemini.generate.side_effect = GeminiError("Gemini quota or rate limit reached.")
        self.assertFalse(client.scout_chat("מה תקנון המשחק?", [])["ok"])
        token = client._token
        self.assertTrue(client.logout()["ok"])
        client._token = token
        self.assertFalse(client.scout_chat("מה התקציב?", [])["ok"])
