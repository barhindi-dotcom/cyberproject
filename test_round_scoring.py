import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from database import Database
from round_admin import import_fixture, review_fixture


class RoundScoringTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.sqlite3"
        self.db = Database(self.path)
        for name in ("alpha", "beta"):
            self.db.create_user(name, b"test-salt", b"test-hash")
        self.alpha = self.db.find_user("alpha")[0]
        self.beta = self.db.find_user("beta")[0]
        self.players = [f"p{i}" for i in range(11)]
        self.db.save_team(self.alpha, self.players, "p0")
        self.db.save_team(self.beta, self.players, "p1")
        self.season = "2026/2027"

    def test_scores_are_isolated_and_frozen_and_imports_replace(self):
        self.assertEqual(self.db.lock_round(self.season, 14), 2)
        self.db.save_team(self.alpha, self.players, "p1")
        self.assertIsNone(self.db.lock_round(self.season, 14))
        fixture = {"p0": -5, "p1": 3, "p2": 4}
        for _ in range(2):
            self.db.record_fixture("first", self.season, 14, fixture)
        alpha = self.db.round_score(self.alpha, self.season, 14)
        beta = self.db.round_score(self.beta, self.season, 14)
        self.assertEqual((alpha["player_points"]["p0"], alpha["total_points"]), (-10, -3))
        self.assertEqual(beta["total_points"], 5)
        self.assertEqual(alpha["matches_imported"], 1)

        self.db.record_fixture("second", self.season, 14, {"p1": 2})
        self.db.record_fixture("first", self.season, 14, {"p0": -1, "p1": 3})
        reopened = Database(self.path)
        score = reopened.round_score(self.alpha, self.season, 14)
        self.assertEqual((score["matches_imported"], score["total_points"]), (2, 3))
        self.assertEqual(score["player_points"]["p2"], 0)
        self.assertIsNone(reopened.round_score(self.alpha, "2027/2028", 14))
        self.assertIsNone(reopened.round_score(self.alpha, self.season, 15))

    def test_import_uses_canonical_fixture_id_and_requires_locked_round(self):
        api = Mock()
        api.fixture_scoring_data.return_value = (
            {"id": "canonical", "leagueId": "league", "leagueYear": self.season, "matchRound": "14"},
            {"p0": {"total_points": -5}},
        )
        with self.assertRaisesRegex(ValueError, "Lock the round"):
            import_fixture(self.db, api, "external", "league")
        self.db.lock_round(self.season, 14)
        with self.assertRaisesRegex(ValueError, "does not belong"):
            import_fixture(self.db, api, "external", "other-league")
        import_fixture(self.db, api, "external", "league")
        import_fixture(self.db, api, "canonical", "league")
        score = self.db.round_score(self.alpha, self.season, 14)
        self.assertEqual((score["matches_imported"], score["total_points"]), (1, -10))

    def test_verified_correction_replaces_points_and_logs_once(self):
        self.db.lock_round(self.season, 14)
        api = Mock()
        details = {'id': 'first', 'leagueId': 'league', 'leagueYear': self.season, 'matchRound': 14, 'matchStatus': 'FINISHED'}
        for scope in ('league', 'profile'):
            api.fixture_scoring_data.return_value = details, {'p0': {'goals': 0, 'total_points': 2}}
            review_fixture(self.db, api, 'first', 'league', self.season, scope)
            api.fixture_scoring_data.return_value = details, {'p0': {'goals': 1, 'total_points': 5}}
            for _ in range(2):
                review_fixture(self.db, api, 'first', 'league', self.season, scope)
        reopened = Database(self.path)
        score = reopened.round_score(self.alpha, self.season, 14)
        self.assertEqual((score['matches_imported'], score['total_points']), (1, 10))
        history = reopened.fixture_score_history('first')
        self.assertEqual([x['scope'] for x in history], ['league', 'profile'])
        for event in history:
            self.assertEqual(event['players']['p0'], {
                'before': {'goals': 0, 'total_points': 2}, 'after': {'goals': 1, 'total_points': 5}})
        api.fixture_scoring_data.return_value = {**details, 'id': 'another-game'}, {'p0': {'total_points': 99}}
        with self.assertRaisesRegex(ValueError, 'Unverified'):
            review_fixture(reopened, api, 'first', 'league', self.season, 'league')
        self.assertEqual(reopened.fixture_score_history('first'), history)
