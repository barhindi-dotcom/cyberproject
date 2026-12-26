import unittest

from ai_recommendations import parse_recommendations
from gemini_api import GeminiError


class AIRecommendationTests(unittest.TestCase):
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
