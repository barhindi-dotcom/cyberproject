import unittest

from match_minutes import MatchMinutesError, minutes_bonus, reconstruct_minutes


def lineup(side):
    players = [
        {"playerKey": f"{side}{number}", "playerId": f"{side}-player-{number}"}
        for number in range(14)
    ]
    return {"startingLineups": players[:11], "substitutes": players[11:]}


class MatchMinutesTests(unittest.TestCase):
    def setUp(self):
        self.lineups = {side: lineup(side) for side in ("home", "away")}

    def test_half_time_substitution_and_substitute_replaced_later(self):
        substitutions = [
            {"team": "home", "time": "60", "substitutionPlayerId": "home11 | home12"},
            {"team": "home", "time": "46", "substitutionPlayerId": "home0 | home11"},
        ]
        minutes = reconstruct_minutes(self.lineups, substitutions, [])
        self.assertEqual([minutes[f"home-player-{i}"] for i in (0, 11, 12, 13)], [45, 15, 30, 0])

    def test_added_time_dismissals_use_base_minute(self):
        cards = [
            {"card": "red card", "time": "45+2", "awayPlayerId": "away0"},
            {"card": "red card", "time": "90+4", "homePlayerId": "home0"},
        ]
        minutes = reconstruct_minutes(self.lineups, [], cards)
        self.assertEqual(minutes["away-player-0"], 45)
        self.assertEqual(minutes["home-player-0"], 90)
        self.assertEqual(minutes["home-player-1"], 90)

    def test_missing_or_unusable_data_has_no_score(self):
        with self.assertRaises(MatchMinutesError):
            reconstruct_minutes(self.lineups, None, [])
        with self.assertRaises(MatchMinutesError):
            reconstruct_minutes(self.lineups, [], None)
        with self.assertRaises(MatchMinutesError):
            reconstruct_minutes(self.lineups, [], [{"card": "unverified card", "time": "61"}])
        with self.assertRaises(MatchMinutesError):
            reconstruct_minutes(
                self.lineups, [{"team": "home", "time": "60", "substitutionPlayerId": "home0 | absent"}], []
            )
        self.lineups["home"]["startingLineups"].pop()
        with self.assertRaises(MatchMinutesError):
            reconstruct_minutes(self.lineups, [], [])

    def test_bonus_thresholds(self):
        self.assertEqual([minutes_bonus(value) for value in (0, 59, 60, 89, 90)], [0, 0, 1, 1, 2])
