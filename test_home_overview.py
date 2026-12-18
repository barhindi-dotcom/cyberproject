import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from database import Database


class HomeOverviewTests(unittest.TestCase):
    def test_home_data_is_account_specific_and_handles_empty_states(self):
        with TemporaryDirectory() as folder:
            db = Database(Path(folder) / "test.sqlite3")
            for username in ("alpha", "beta"):
                db.create_user(username, b"salt", b"hash")
            alpha = db.find_user("alpha")[0]
            beta = db.find_user("beta")[0]
            season = "2026/2027"
            self.assertIsNone(db.home_overview(alpha, season, 100)["round_points"])
            players = [f"p{i}" for i in range(11)]
            db.save_team(alpha, players, "p0")
            db.lock_round(season, 14)
            db.record_fixture("fixture", season, 14, {"p0": 5, "p1": 7})
            db.record_fixture("fixture", season, 14, {"p0": 5, "p1": 7})
            db.update_transfer_windows(season, [(15, 200, False, None)], 100, fixtures=[
                ("next", season, 15, 300, "Home", "Away", "SCHEDULED"),
            ])
            overview = db.home_overview(alpha, season, 101)
            self.assertEqual(overview["round_points"], 17)
            self.assertEqual(overview["season_points"], 17)
            self.assertEqual(overview["matches_imported"], 1)
            self.assertEqual(overview["top_players"][0], {"player_id": "p0", "points": 10})
            self.assertEqual(overview["upcoming"][0]["home"], "Home")
            self.assertFalse(overview["transfers_locked"])
            self.assertTrue(db.home_overview(alpha, season, 200)["transfers_locked"])
            other = db.home_overview(beta, season, 101)
            self.assertIsNone(other["team"])
            self.assertIsNone(other["round_points"])
            self.assertEqual(other["top_players"], [])
