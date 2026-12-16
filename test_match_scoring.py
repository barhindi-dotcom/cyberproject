import unittest

from match_scoring import MatchScoringError, score_match
from test_match_minutes import lineup


def card(kind, key, time):
    return {"card": kind, "homePlayerId": key, "time": time}


class MatchScoringTests(unittest.TestCase):
    def setUp(self):
        self.details = {"matchStatus": "FINISHED", "homeTeamFtScore": "1", "awayTeamFtScore": "0"}
        self.lineups = {side: lineup(side) for side in ("home", "away")}
        self.goal = {"id": "goal1", "type": "GOAL", "homeScorerId": "home0", "homeAssistId": "home1"}

    def test_total_and_second_yellow(self):
        self.lineups["home"]["coach"] = [{"lineupPlayer": "First Coach"}]
        cards = [
            card("yellow card", "home0", "35"),
            card("yellow card", "home0", "45+2"),
            card("red card", "home0", "45+2"),
            {"card": "yellow card", "time": "78", "homeFault": "F. Coach"},
        ]
        rows = score_match(self.details, self.lineups, [], cards, [self.goal, self.goal])
        scorer = rows["home-player-0"]
        self.assertEqual((scorer["minutes"], scorer["goals"], scorer["card_points"], scorer["total_points"]),
                         (45, 1, -5, -2))
        self.assertEqual(rows["home-player-1"]["total_points"], 4)

    def test_earlier_yellow_and_direct_red_at_different_minutes(self):
        cards = [card("yellow card", "home0", "35"), card("red card", "home0", "60")]
        scorer = score_match(self.details, self.lineups, [], cards, [self.goal])["home-player-0"]
        self.assertEqual((scorer["minutes_bonus"], scorer["card_points"], scorer["total_points"]), (1, -6, -2))

    def test_goal_without_assist_and_missing_goal_data(self):
        goal = dict(self.goal, homeAssistId=None)
        rows = score_match(self.details, self.lineups, [], [], [goal])
        self.assertEqual(rows["home-player-0"]["total_points"], 5)
        self.assertEqual(rows["home-player-1"]["total_points"], 2)
        with self.assertRaises(MatchScoringError):
            score_match(self.details, self.lineups, [], [], [])
