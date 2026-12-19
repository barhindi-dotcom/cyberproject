import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from database import Database


class PrivateLeagueTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.sqlite3"
        self.db = Database(self.path)
        self.season = "2026/2027"
        self.users = {}
        for name in ("alpha", "beta", "gamma"):
            self.db.create_user(name, b"salt", b"hash")
            self.users[name] = self.db.find_user(name)[0]

    def test_membership_and_rankings_after_corrections(self):
        alpha, beta, gamma = self.users.values()
        league = self.db.create_league(alpha, "Friends", self.season)
        code = league["invite_code"]
        self.assertEqual(self.db.list_leagues(alpha)["leagues"], [league])
        with self.assertRaisesRegex(ValueError, "Join this private league"):
            self.db.league_table(beta, code)
        with self.assertRaisesRegex(ValueError, "Invalid invitation"):
            self.db.join_league(beta, "NOT-THE-CODE")
        self.assertEqual(self.db.join_league(beta, code), league)
        self.db.join_league(beta, code)

        players = [f"p{i}" for i in range(11)]
        self.db.save_team(alpha, players, "p0")
        self.db.save_team(beta, players, "p1")
        self.db.lock_round(self.season, 1)
        self.db.record_fixture("match1", self.season, 1, {"p0": -5, "p1": 3})
        self.db.save_team(alpha, players, "p1")
        self.db.lock_round(self.season, 2)
        self.db.record_fixture("match2", self.season, 2, {"p1": 4})
        reopened = Database(self.path)
        self.assertEqual(reopened.league_table(alpha, code)["standings"], [
            {"rank": 1, "username": "beta", "points": 9},
            {"rank": 2, "username": "alpha", "points": 1},
        ])
        self.db.record_fixture("match1", self.season, 1, {"p0": 3, "p1": 3})
        self.db.join_league(gamma, code)
        self.db.lock_round("2027/2028", 1)
        self.db.record_fixture("future", "2027/2028", 1, {"p0": 100})
        self.assertEqual(reopened.league_table(gamma, code)["standings"], [
            {"rank": 1, "username": "alpha", "points": 17},
            {"rank": 1, "username": "beta", "points": 17},
            {"rank": 3, "username": "gamma", "points": 0},
        ])
        other = self.db.create_league(gamma, "Other league", self.season)
        self.assertNotEqual(code, other["invite_code"])
        with self.assertRaises(ValueError):
            self.db.league_table(alpha, other["invite_code"])

    def test_global_standings_include_all_accounts_and_only_current_season(self):
        alpha, beta, gamma = self.users.values()
        self.db.create_league(alpha, "Private", self.season)
        players = [f"p{i}" for i in range(11)]
        self.db.save_team(alpha, players, "p0")
        self.db.save_team(beta, players, "p1")
        self.db.lock_round(self.season, 1)
        self.db.record_fixture("match1", self.season, 1, {"p0": 3, "p1": -2})
        self.db.lock_round("2027/2028", 1)
        self.db.record_fixture("future", "2027/2028", 1, {"p1": 100})
        table = Database(self.path).league_table(gamma, None, season=self.season)
        self.assertEqual(table["standings"], [
            {"rank": 1, "username": "alpha", "points": 4},
            {"rank": 2, "username": "gamma", "points": 0},
            {"rank": 3, "username": "beta", "points": -1},
        ])
        self.assertEqual(table["viewer"]["username"], "gamma")
        self.assertEqual(table["leader_points"], 4)
        for i in range(25):
            self.db.create_user(f"user{i:02}", b"salt", b"hash")
        first = self.db.league_table(alpha, None, season=self.season)
        second = self.db.league_table(alpha, None, first["next_offset"], self.season)
        self.assertEqual(len(first["standings"]), 25)
        self.assertEqual(len(second["standings"]), 3)
        self.assertEqual(second["leader_points"], 4)
        self.assertIsNone(second["next_offset"])
