import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from database import Database
from round_schedule import apply_confirmed_postponements, round_windows


class TransferWindowTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.sqlite3"
        self.db = Database(self.path)
        self.db.create_user("alpha", b"salt", b"hash")
        self.user_id = self.db.find_user("alpha")[0]
        self.season = "2026/2027"
        self.first = [f"p{i}" for i in range(11)]
        self.changed = self.first[:-1] + ["new"]

    def save(self, now, players, captain):
        return self.db.save_team(self.user_id, players, captain, enforce_window=True, now=now)

    def sync(self, now, deadline, complete=False, reported_finish=None):
        self.db.update_transfer_windows(
            self.season, [(15, deadline, complete, reported_finish)], now
        )

    def test_deadline_and_postponed_game_keep_original_snapshot(self):
        self.assertIsNotNone(self.save(999, self.first, "p0"))
        self.sync(999, 1000)
        self.assertIsNone(self.save(999, self.first, "p0"))
        self.assertIsNotNone(self.save(1000, self.changed, "p1"))
        self.assertEqual(self.db.round_score(self.user_id, self.season, 15)["captain_id"], "p0")
        self.sync(1010, 20000)  # rescheduled after the original deadline
        self.assertIsNotNone(self.save(1010, self.changed, "p1"))
        self.db = Database(self.path)
        self.sync(20000, 20000, complete=False)
        self.assertIsNotNone(self.save(20000, self.changed, "p1"))
        self.sync(22000, 20000, complete=True)
        self.sync(29199, 20000, complete=True)
        self.assertIsNotNone(self.save(29199, self.changed, "p1"))
        self.assertIsNone(self.save(29200, self.changed, "p1"))
        self.assertEqual(self.db.load_team(self.user_id)["captain_id"], "p1")
        self.assertEqual(self.db.round_score(self.user_id, self.season, 15)["captain_id"], "p0")

    def test_old_finished_round_and_stale_schedule(self):
        self.sync(10000, 100, complete=True, reported_finish=1000)
        self.assertIsNone(self.save(10000, self.first, "p0"))
        self.assertIsNone(self.db.round_score(self.user_id, self.season, 15))
        self.assertIsNotNone(self.save(11201, self.changed, "p1"))

    def test_initial_completed_round_without_finish_timestamp_never_gets_current_team(self):
        self.db.save_team(self.user_id, self.first, "p0")
        self.sync(10000, 100, complete=True)
        self.assertIsNone(self.db.round_score(self.user_id, self.season, 15))
        self.assertIsNotNone(self.save(10001, self.changed, "p1"))
        self.sync(17200, 100, complete=True)
        self.assertIsNone(self.save(17200, self.changed, "p1"))
        self.assertIsNone(self.db.round_score(self.user_id, self.season, 15))

    def test_round_with_postponed_fixture_stays_incomplete(self):
        fixtures = [
            {
                "id": f"{number}-{index}", "leagueYear": self.season,
                "matchRound": str(number), "matchStatus": "FINISHED",
                "kickoffUtc": "2026-12-01T18:00:00Z",
                "clockUpdatedAt": "2026-12-01T20:00:00Z",
            }
            for number in range(1, 27) for index in range(7)
        ]
        fixtures[-1]["matchStatus"] = "POSTPONED"
        fixtures[-1]["kickoffUtc"] = None
        now = datetime(2026, 12, 2, tzinfo=timezone.utc).timestamp()
        windows = round_windows(fixtures, self.season, now)
        deadline = datetime(2026, 11, 30, 18, tzinfo=timezone.utc).timestamp()
        self.assertEqual(windows[-1], (26, deadline, False, None))
        with self.assertRaisesRegex(ValueError, "seven fixtures"):
            round_windows(fixtures[:-1], self.season, now)

    def test_full_postponement_reopens_transfers_and_locks_the_new_lineup(self):
        self.sync(999, 1000)
        self.assertIsNone(self.save(999, self.first, "p0"))
        self.db.advance_transfer_windows(1000)
        self.assertIsNotNone(self.save(1000, self.changed, "p1"))
        postponed = [(f"match-{i}", self.season, 15, None, "Home", "Away", "POSTPONED") for i in range(7)]
        self.db.update_transfer_windows(self.season, [], 1100, fixtures=postponed)
        self.assertIsNone(self.db.round_score(self.user_id, self.season, 15))
        self.assertIsNone(self.save(1101, self.changed, "p1"))
        self.assertTrue(all(match["status"] == "POSTPONED"
                            for match in self.db.round_results(self.user_id, self.season, 15)["matches"]))
        self.sync(1200, 2000)
        self.db.advance_transfer_windows(2000)
        self.assertEqual(self.db.round_score(self.user_id, self.season, 15)["captain_id"], "p1")

    def test_confirmed_postponement_ignores_only_the_original_kickoff(self):
        scheduled = {"id": "cmu75jw2v4drdkm08t4akq5xn", "leagueYear": self.season, "matchRound": 17,
                     "matchStatus": "SCHEDULED", "kickoffUtc": "2027-01-02T13:00:00.000Z"}
        updated = {**scheduled, "kickoffUtc": "2027-01-12T13:00:00.000Z"}
        first, second = apply_confirmed_postponements([scheduled, updated])
        self.assertEqual((first["matchStatus"], first["kickoffUtc"]), ("POSTPONED", None))
        self.assertEqual(second, updated)
