import json
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from client import Client
from gemini_api import GeminiAPI, GeminiError, GeminiOutputLimit
from server import Server
from scout_chat import ACCOUNT_DAILY_LIMIT_MESSAGE, SHARED_DAILY_LIMIT_MESSAGE, mentioned_players, scout_prompt


class ScoutIntegrationTests(unittest.TestCase):
    def test_player_links_use_unique_catalog_names_in_order_of_mention(self):
        players = [{"player_id": key, "name": name, "position": "MID", "price_millions": 10, "club": "Club"}
                   for key, name in (("dor", "דור פרץ"), ("james", "ג׳יימס טברנייר"),
                                     ("a", "רועי כהן"), ("b", "רועי כהן"))]
        links = mentioned_players("ל**ג'יימס טברנייר** ולדור פרץ. דור פרץ ורועי כהן.", players)
        self.assertEqual(links, [players[1], players[0]])

    def test_gemini_replaces_truncated_chat_and_only_reserves_one_message(self):
        def candidate(reason, answer):
            return BytesIO(json.dumps({"candidates": [
                {"finishReason": reason, "content": {"parts": [{"text": answer}]}}
            ]}).encode())

        api = GeminiAPI()
        reserve = Mock(return_value=True)
        with patch.object(api, "api_key", return_value="test-key"), patch(
            "gemini_api.urlopen", side_effect=[candidate("MAX_TOKENS", "Partial"),
                                                candidate("STOP", "Complete answer.")]
        ) as send:
            self.assertEqual(api.generate("Original question", reserve), "Complete answer.")
            self.assertEqual(send.call_count, 2)
            retry_prompt = json.loads(send.call_args.args[0].data)["contents"][0]["parts"][0]["text"]
            self.assertIn("Original question", retry_prompt)
            self.assertIn("60", retry_prompt)
            self.assertNotIn("Partial", retry_prompt)
        reserve.assert_called_once_with()

        with patch.object(api, "api_key", return_value="test-key"), patch(
            "gemini_api.urlopen", side_effect=[candidate("MAX_TOKENS", "Partial"),
                                                candidate("MAX_TOKENS", "Still partial")]
        ) as send:
            with self.assertRaises(GeminiOutputLimit):
                api.generate("Original question", reserve)
            self.assertEqual(send.call_count, 2)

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

        server.gemini.generate.side_effect = GeminiOutputLimit("Incomplete")
        response = client.scout_chat("מה התקציב?", [])
        self.assertTrue(response["ok"])
        self.assertIn("נסה לשאול", response["answer"])
        server.gemini.generate.side_effect = GeminiError("Gemini quota or rate limit reached.")
        self.assertFalse(client.scout_chat("מה תקנון המשחק?", [])["ok"])
        token = client._token
        self.assertTrue(client.logout()["ok"])
        client._token = token
        self.assertFalse(client.scout_chat("מה התקציב?", [])["ok"])
