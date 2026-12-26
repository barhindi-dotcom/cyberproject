import unittest

from scoring_rules import rescore_player


class ScoringRulesTests(unittest.TestCase):
    def test_goalkeeper_bonuses_stack_and_rescoring_is_idempotent(self):
        event = {"total_points": 16, "clean_sheet_bonus": 5, "goals": 2, "assists": 1,
                 "minutes": 90, "appeared": True, "goals_conceded_on_pitch": 0}
        stats = {"saves": 6, "penaltyWon": 1, "rating": 9.1}
        result = rescore_player(event, "GK", 3, 0, stats)
        self.assertEqual(result["total_points"], 27)
        self.assertEqual(rescore_player(result, "GK", 3, 0, stats), result)

    def test_minutes_thresholds_and_on_pitch_concessions(self):
        event = {"total_points": 0, "minutes": 44, "appeared": True, "goals_conceded_on_pitch": 2}
        self.assertEqual(rescore_player(event, "DEF", 5, 4, {"rating": 5.7})["total_points"], -1)
        event["minutes"] = 45
        self.assertEqual(rescore_player(event, "DEF", 5, 4, {"rating": 5.7})["total_points"], -3)
        event["minutes"] = 60
        self.assertEqual(rescore_player(event, "DEF", 5, 4, {"rating": 5.7})["total_points"], -2)
        self.assertEqual(rescore_player(event, "FWD", 5, 4, {})["total_points"], 1)
