import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from ai_recommendations import RecommendationSync, parse_recommendations
from database import Database
from gemini_api import GeminiError


class AIRecommendationTests(unittest.TestCase):
    def test_background_attempts_do_not_consume_chat_quota(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "quota.sqlite3"
            db = Database(path)
            for index in range(10):
                self.assertTrue(db.reserve_gemini_request(100 + 15 * index))
            self.assertFalse(db.reserve_gemini_request(300))
            for index in range(12):
                self.assertTrue(db.reserve_gemini_background_request(300 + 15 * index))
                self.assertFalse(Database(path).reserve_gemini_background_request(301 + 15 * index))
            self.assertFalse(db.reserve_gemini_request(500))

    def test_refresh_persists_and_retries_changes_without_discarding_last_result(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.sqlite3"
            data = {"player_id": "p", "price_millions": 8, "upcoming_fixtures": ["a", "b"],
                    "schedule_updated_at": 1, "latest_finished_fixture_round": 1}
            answer = {"p": {"score": 8, "reason": "מחיר מתאים.", "low_confidence": False}}
            generate = Mock(return_value=answer)
            sync = RecommendationSync(Database(path), "season", lambda ids, now: [data], generate)
            self.assertEqual(sync.step(["p"], 100), 1)
            data["schedule_updated_at"] = 2
            self.assertEqual(sync.step(["p"], 101), 0)
            for now, change in enumerate((
                {"price_millions": 8.1}, {"upcoming_fixtures": ["b"]}, {"latest_finished_fixture_round": 2}
            ), 102):
                data.update(change)
                self.assertEqual(sync.step(["p"], now), 1)
            data["price_millions"] = 9
            generate.side_effect = GeminiError("Quota reached")
            with self.assertRaises(GeminiError):
                sync.step(["p"], 105)
            saved = Database(path).ai_recommendations("season")["p"]
            self.assertEqual((saved["score"], saved["generated_at"]), (8, 104))
            self.assertTrue(saved["stale"])
            generate.side_effect = None
            self.assertEqual(sync.step(["p"], 106), 1)

    def test_valid_hebrew_recommendation(self):
        result = parse_recommendations('[{"player_id":"p","score":8,"reason":"מחיר נמוך ביחס לעמדה."}]', ["p"])
        self.assertEqual(result["p"]["score"], 8)

    def test_rejects_wrong_player_and_invalid_scores(self):
        for payload in (
            '[{"player_id":"other","score":8,"reason":"משפט קצר."}]',
            '[{"player_id":"p","score":11,"reason":"משפט קצר."}]',
            '[{"player_id":"p","score":true,"reason":"משפט קצר."}]',
            '[{"player_id":"p","score":6,"reason":"English only."}]',
        ):
            with self.subTest(payload=payload), self.assertRaises(GeminiError):
                parse_recommendations(payload, ["p"])
