import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from ai_recommendations import RecommendationSync, parse_recommendations, recent_match_form
from database import Database
from gemini_api import GeminiError
from scout_chat import ACCOUNT_DAILY_LIMIT_MESSAGE, SHARED_DAILY_LIMIT_MESSAGE
from server import Server


class AIRecommendationTests(unittest.TestCase):
    def test_gemini_scores_respect_confirmed_squad_caps_and_use_last_three_games(self):
        def form(roles, scores):
            return recent_match_form([{"role": role, "points": points, "minutes": 0 if points == 0 else None}
                                      for role, points in zip(roles, scores)])

        cases = [
            (form(["absent"] * 5, [0] * 5), 3, 0),
            (form(["bench"] * 5, [0] * 5), 5, 0),
            (form(["absent"] * 4 + ["conflict"], [0] * 4 + [None]), 9, None),
            (form(["starter"] * 4 + ["absent"], [12, 4, 5, -1, 0]), 9, 4),
        ]
        server = Mock()
        server.gemini.generate.return_value = '[{"player_id":"p","score":9,"reason":"צפי גבוה."}]'
        for data, expected_score, expected_total in cases:
            with self.subTest(roles=data["last_five_squad_roles"]):
                self.assertEqual(data["last_three_fantasy_points"], expected_total)
                inputs = [{"player_id": "p", "upcoming_fixtures": [], **data}]
                result = Server._generate_recommendations(server, inputs)
                self.assertEqual(result["p"]["score"], expected_score)

    def test_background_attempts_do_not_consume_chat_quota(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "quota.sqlite3"
            db = Database(path)
            start = datetime(2025, 1, 1, 12).timestamp()
            for index in range(12):
                self.assertTrue(db.reserve_gemini_background_request(start + 15 * index))
                self.assertFalse(Database(path).reserve_gemini_background_request(start + 1 + 15 * index))
            for index in range(20):
                self.assertTrue(db.reserve_gemini_request(1, start + 15 * index))
            with self.assertRaisesRegex(ValueError, ACCOUNT_DAILY_LIMIT_MESSAGE):
                Database(path).reserve_gemini_request(1, start + 300)
            self.assertTrue(db.reserve_gemini_request(2, start + 300))

    def test_shared_chat_quota_resets_at_local_midnight(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "quota.sqlite3"
            db = Database(path)
            midnight = datetime(2025, 1, 2).timestamp()
            for user_id in range(1, 23):
                for index in range(20):
                    self.assertTrue(db.reserve_gemini_request(user_id, midnight - 286 + 15 * index))
            with self.assertRaisesRegex(ValueError, SHARED_DAILY_LIMIT_MESSAGE):
                Database(path).reserve_gemini_request(23, midnight - 1)
            self.assertTrue(db.reserve_gemini_request(1, midnight))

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
