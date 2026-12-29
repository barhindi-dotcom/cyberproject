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
            self.assertEqual(overview["transfer_deadline"], 200)
            closed = db.home_overview(alpha, season, 200)
            self.assertTrue(closed["transfers_locked"])
            self.assertTrue(closed["transfer_deadline_estimated"])
            self.assertEqual(closed["transfer_deadline"], 300 + 225 * 60)
            other = db.home_overview(beta, season, 101)
            self.assertIsNone(other["team"])
            self.assertIsNone(other["round_points"])
            self.assertEqual(other["top_players"], [])

    def test_waits_for_postponed_match_then_reports_confirmed_reopening(self):
        with TemporaryDirectory() as folder:
            db = Database(Path(folder) / "test.sqlite3")
            season = "2026/2027"
            db.update_transfer_windows(season, [(15, 200, False, None)], 205, fixtures=[
                ("next", season, 15, None, "Home", "Away", "POSTPONED"),
            ])
            closed = db.home_overview(0, season, 205)
            self.assertTrue(closed["transfers_locked"])
            self.assertIsNone(closed["transfer_deadline"])
            db.update_transfer_windows(season, [(15, 200, True, 900)], 900, fixtures=[
                ("next", season, 15, 300, "Home", "Away", "FINISHED"),
            ])
            confirmed = db.home_overview(0, season, 900)
            self.assertEqual(confirmed["transfer_deadline"], 8100)
            self.assertFalse(confirmed["transfer_deadline_estimated"])
            self.assertFalse(db.home_overview(0, season, 8100)["transfers_locked"])
