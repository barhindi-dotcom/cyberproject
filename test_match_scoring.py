import unittest

from match_scoring import MatchScoringError, score_match
from test_match_minutes import lineup


def card(kind, key, time):
    return {"card": kind, "homePlayerId": key, "time": time}


class MatchScoringTests(unittest.TestCase):
    def setUp(self):
        self.details = {"matchStatus": "FINISHED", "homeTeamFtScore": "1", "awayTeamFtScore": "0"}
        self.lineups = {side: lineup(side) for side in ("home", "away")}
        for side in self.lineups.values():
            for row in side["startingLineups"] + side["substitutes"]:
                row["playerPosition"] = "Midfielders"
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

    def test_concessions_follow_substitutions_red_cards_and_added_time(self):
        details = dict(self.details, homeTeamFtScore='0', awayTeamFtScore='4')
        events = [{'id': t, 'type': 'GOAL', 'awayScorerId': 'away0', 'time': t}
                  for t in ('20', '65', '90+1', '90+4')]
        subs = [{'team': 'home', 'time': '60', 'substitutionPlayerId': 'home0 | home11'},
                {'team': 'home', 'time': '90+2', 'exitPlayerId': 'home11'}]
        rows = score_match(details, self.lineups, subs, [card('red card', 'home1', '70')], events)
        self.assertEqual(rows['home-player-0']['goals_conceded_on_pitch'], 1)
        self.assertEqual(rows['home-player-11']['goals_conceded_on_pitch'], 2)
        self.assertEqual(rows['home-player-1']['goals_conceded_on_pitch'], 2)
        self.assertEqual(rows['home-player-2']['goals_conceded_on_pitch'], 4)
        self.assertNotIn('goals_conceded_on_pitch', rows['home-player-12'])
        events[1]['time'] = '60'
        tied = score_match(details, self.lineups, subs, [], events)
        self.assertNotIn('goals_conceded_on_pitch', tied['home-player-0'])
        self.assertNotIn('goals_conceded_on_pitch', tied['home-player-11'])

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

    def test_hat_trick_bonus_awarded_once_for_three_or_more_goals(self):
        for count, expected_bonus in ((2, 0), (3, 3), (4, 3)):
            with self.subTest(goals=count):
                details = dict(self.details, homeTeamFtScore=str(count))
                events = [dict(self.goal, id=f"goal{n}") for n in range(count)]
                row = score_match(details, self.lineups, [], [], events)["home-player-0"]
                self.assertEqual(row["hat_trick_bonus"], expected_bonus)
                self.assertEqual(row["total_points"], 2 + count * 3 + expected_bonus)

    def test_clean_sheet_depends_on_full_time_score_position_and_minutes(self):
        home = self.lineups["home"]["startingLineups"]
        for index, position in enumerate(("Goalkeepers", "Defenders", "Defenders", "Forwards")):
            home[index]["playerPosition"] = position
        self.lineups["away"]["startingLineups"][0]["playerPosition"] = "Goalkeepers"
        substitutions = [
            {"team": "home", "time": "59", "substitutionPlayerId": "home1 | home11"},
            {"team": "home", "time": "60", "substitutionPlayerId": "home2 | home12"},
        ]
        rows = score_match(self.details, self.lineups, substitutions, [], [self.goal])
        self.assertEqual([rows[f"home-player-{i}"]["clean_sheet_bonus"] for i in range(5)], [5, 0, 3, 0, 0])
        self.assertEqual(rows["home-player-2"]["total_points"], 4)
        self.assertEqual(rows["away-player-0"]["clean_sheet_bonus"], 0)
        conceded = dict(self.goal, id="late", time="90+3", homeScorerId=None,
                        homeAssistId=None, awayScorerId="away0")
        draw = dict(self.details, awayTeamFtScore="1")
        rows = score_match(draw, self.lineups, substitutions, [], [self.goal, conceded])
        self.assertTrue(all(row["clean_sheet_bonus"] == 0 for row in rows.values()))

    def test_missing_position_blocks_unverified_clean_sheet_score(self):
        del self.lineups["home"]["startingLineups"][0]["playerPosition"]
        with self.assertRaisesRegex(MatchScoringError, "position"):
            score_match(self.details, self.lineups, [], [], [self.goal])

    def test_own_goal_credits_opposition_and_penalizes_the_player_once(self):
        self.lineups["home"]["startingLineups"][0]["playerPosition"] = "Goalkeepers"
        self.lineups["away"]["startingLineups"][0]["playerPosition"] = "Defenders"
        own_goal = dict(self.goal, homeScorer="Example (o.g.)", homeScorerId="away0", info=None)
        rows = score_match(self.details, self.lineups, [], [], [own_goal, own_goal])
        player = rows["away-player-0"]
        self.assertEqual(
            (player["goals"], player["own_goals"], player["own_goal_points"], player["total_points"]),
            (0, 1, -2, 0),
        )
        self.assertEqual(player["clean_sheet_bonus"], 0)
        self.assertEqual(rows["home-player-0"]["clean_sheet_bonus"], 5)
        self.assertEqual(rows["home-player-1"]["assists"], 0)

    def test_own_goal_does_not_count_towards_a_hat_trick(self):
        details = dict(self.details, homeTeamFtScore="2", awayTeamFtScore="1")
        own_goal = {"id": "own", "type": "GOAL", "awayScorer": "Example (o.g.)", "awayScorerId": "home0"}
        ordinary_goals = [self.goal, dict(self.goal, id="goal2")]
        rows = score_match(details, self.lineups, [], [], ordinary_goals + [own_goal])
        scorer = rows["home-player-0"]
        self.assertEqual((scorer["goals"], scorer["own_goals"], scorer["hat_trick_bonus"]), (2, 1, 0))
