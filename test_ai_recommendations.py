import unittest
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from ai_context import game_rules
from ai_recommendations import RecommendationSync, display_opinion, parse_recommendations, recommendation_prompt
from recommendation_rating import calculate_ratings, match_form, opponent_breakdown, opponent_ease
from database import Database
from gemini_api import GeminiError
from scout_chat import ACCOUNT_DAILY_LIMIT_MESSAGE, SHARED_DAILY_LIMIT_MESSAGE, scout_prompt
from server import Server
from sports_fixture_fallback import TEAM_IDS


class AIRecommendationTests(unittest.TestCase):
    def test_opponent_rating_uses_published_places_without_reading_points(self):
        standings = [{"team_id": rank, "rank": rank} for rank in range(1, 15)]
        standings[-1]["team_id"] = 61702
        ease = opponent_ease(standings)
        self.assertEqual(ease[1], 0)
        self.assertAlmostEqual(ease[5], 100 * 4 / 13)
        self.assertEqual(ease[61702], 100)
        self.assertEqual(opponent_ease([]), {})
        games = opponent_breakdown([{"rival_id": 61702, "rival_name": "Ironi Tiberias", "round": 17}],
                                   standings)
        self.assertEqual([(row["rank"], row["ease"], row["weight"]) for row in games],
                         [(14, 100, 3), (None, 50, 2), (None, 50, 1)])

    def test_profile_opinion_distinguishes_weak_component_from_cap(self):
        rating = {"cap": 10, "score": 9, "full_score": 9.4,
                  "weakest_low_component": {"key": "opponents", "normalized": 16.6667}}
        corrected = "נוחות היריבות הקרובות (16.7) הוריד את הציון."
        self.assertEqual(display_opinion("נוחות היריבות הקרובות (16.7) מגביל את הציון.", rating), corrected)
        accurate = "דקות המשחק גבוהות, אבל מדד נוחות היריבות הקרובות (16.7 מתוך 100) הוריד את הציון."
        self.assertEqual(display_opinion(accurate, rating), accurate)
        original = "השחקן צובר נקודות בעקביות ומקבל דקות קבועות."
        self.assertEqual(display_opinion(original, {**rating, "weakest_low_component": None}), original)
        self.assertEqual(display_opinion(original, rating), original +
                         " מדד נוחות היריבות הקרובות היה נמוך (16.7 מתוך 100) והוריד את הציון.")

    def test_chat_and_opinion_share_rating_rules_and_calculated_values(self):
        calculated = {"score": 9, "full_score": 9.4, "components": [
            {"key": "minutes", "value": 270, "weight": 30, "contribution": 30}
        ]}
        player = {"player_id": "p", "name": "דור פרץ", "position": "MID", "rating": calculated}
        opinion = json.loads(recommendation_prompt([player]).split("\n", 1)[1])
        chat = json.loads(scout_prompt("איך חושב הציון של דור פרץ?", [], game_rules(), None,
                                      [player], {}).split("\n", 1)[1])
        self.assertEqual(opinion["rating_rules"], chat["rules"]["recommendation_rating"])
        self.assertEqual([rule["weight_percent"] for rule in opinion["rating_rules"]["components"].values()],
                         [35, 30, 15, 10, 10])
        self.assertEqual(opinion["players"][0]["rating"], chat["players"][0]["rating"])

    def test_simultaneous_finished_fixtures_queue_only_the_four_clubs(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "matches.sqlite3"
            season = "2026/2027"
            db = Database(path)
            db.lock_round(season, 1)
            fixtures = [
                ("game1", season, 1, 100, "Beitar Jerusalem", "Hapoel Tel Aviv", "FINISHED"),
                ("game2", season, 1, 100, "Maccabi Tel Aviv", "Hapoel Be'er Sheva", "FINISHED"),
            ]
            db.update_transfer_windows(season, [], 100, fixtures)
            club_ids = {number: key for key, number in TEAM_IDS.items()}
            catalog = {str(i): (5, club_ids[club], "MID")
                       for i, club in enumerate((5204, 5396, 5198, 5202, 5197, 5204))}
            db.save_ai_recommendations(season, [(player, "old", {"score": 5, "opinion_version": 1}) for player in catalog], 1)

            def import_score(fixture):
                Database(path).record_fixture(fixture, season, 1, {"scorer": 5}, {"scorer": {"total_points": 5}})

            with ThreadPoolExecutor(2) as executor:
                list(executor.map(import_score, ("game1", "game2")))
            import_score("game1")
            server = Mock(database=Database(path), season=season)
            server.fantasy_team.catalog = catalog
            collect = Mock(side_effect=lambda ids, now: [{"player_id": player} for player in ids])
            generate = Mock(side_effect=GeminiError("Temporary error"))
            sync = RecommendationSync(server.database, season, collect, generate)
            with self.assertRaises(GeminiError):
                Server._refresh_recommendation_batch(server, sync)
            generate.reset_mock(side_effect=True)
            generate.side_effect = lambda rows: {row["player_id"]: {"score": 7} for row in rows}
            server.database = sync.database = Database(path)
            Server._refresh_recommendation_batch(server, sync)
            sent = [row["player_id"] for row in generate.call_args.args[0]]
            self.assertCountEqual(sent, ["0", "1", "2", "3", "5"])
            self.assertEqual(server.database.ai_recommendations(season)["4"]["score"], 5)
            Server._refresh_recommendation_batch(server, sync)
            generate.assert_called_once()

    def test_weighted_rating_uses_position_percentiles_and_applies_caps(self):
        base = {"position": "MID", "points": 12, "minutes": 270, "value": .4,
                "opponents": 60, "trend": 5, "cap": 10, "opponents_missing": False}
        ratings = calculate_ratings({
            "p": base, "b": {**base, "points": 0, "cap": 3},
            "g": {**base, "position": "GK", "points": 100},
        })
        self.assertEqual(ratings["p"]["weighted"], 74.75)
        self.assertAlmostEqual(ratings["p"]["full_score"], 1 + 9 * (74.75 - 10) / 85)
        self.assertEqual(ratings["p"]["score"], 8)
        self.assertEqual(ratings["b"]["full_score"], 3)
        self.assertEqual(ratings["g"]["components"][0]["normalized"], 50)

    def test_match_form_uses_confirmed_non_appearances(self):
        fixtures = list(range(5))
        for role, cap in (("absent", 3), ("bench", 5), ("conflict", 10)):
            form = match_form(fixtures, {key: {"role": role, "points": None, "minutes": None} for key in fixtures})
            self.assertEqual(form["cap"], cap)
            self.assertEqual(form["points"], None if role == "conflict" else 0)

    def test_low_component_requires_known_data(self):
        player = {"position": "MID", "points": None, "minutes": 30, "value": None,
                  "opponents": 8, "opponents_missing": True, "trend": None, "cap": 10}
        partial = calculate_ratings({"p": player})["p"]
        self.assertEqual(partial["weakest_low_component"]["key"], "minutes")
        self.assertEqual(calculate_ratings({"p": {**player, "opponents_missing": False}})
                         ["p"]["weakest_low_component"]["key"], "opponents")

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
        self.assertEqual(result["p"]["opinion_version"], 1)
        self.assertNotIn("score", result["p"])

    def test_rejects_wrong_player_and_invalid_opinions(self):
        for payload in (
            '[{"player_id":"other","score":8,"reason":"משפט קצר."}]',
            '[{"player_id":"p","score":6,"reason":"English only."}]',
        ):
            with self.subTest(payload=payload), self.assertRaises(GeminiError):
                parse_recommendations(payload, ["p"])
