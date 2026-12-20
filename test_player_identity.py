import unittest
from player_identity import (apply_lineup_evidence, audit_duplicate_candidates, match_lineup_identities,
                             match_players, match_repeated_lineup_identities)


class PlayerIdentityTests(unittest.TestCase):
    def test_repeated_shirt_and_role_requires_two_consistent_matches(self):
        goal = {"home": {"startingLineups": [{"playerId": str(i), "lineupNumber": str(i)} for i in range(1, 12)],
                         "substitutes": []}, "away": {"startingLineups": [], "substitutes": []}}
        sports = {"confirmed": True, "home": {"players": [{"shirtNumber": 1, "substitute": False,
                                                            "player": {"id": 99}}]}, "away": {"players": []}}
        self.assertEqual(match_repeated_lineup_identities([(1, goal, sports)]), [])
        matches = match_repeated_lineup_identities([(1, goal, sports), (2, goal, sports)], {"1"})
        self.assertEqual(matches, [("1", 99, 1), ("1", 99, 2)])
        changed = {**sports, "home": {"players": [{"shirtNumber": 1, "substitute": False, "player": {"id": 100}}]}}
        self.assertEqual(match_repeated_lineup_identities([(1, goal, sports), (2, goal, sports), (3, goal, changed)]), [])

    def test_lineup_evidence_requires_same_name_and_unique_shirt(self):
        goal = {"home": {"startingLineups": [{"playerId": "a", "lineupPlayer": "D. Peretz", "lineupNumber": "42"}], "substitutes": []},
                "away": {"startingLineups": [], "substitutes": []}}
        sports = {"home": {"players": [{"shirtNumber": 42, "player": {"id": 123, "name": "Dor Peretz", "shortName": "D. Peretz"}}]},
                  "away": {"players": []}}
        self.assertEqual(match_lineup_identities(goal, sports), [("a", 123)])
        rows = [{"goal_player_id": "a", "name": "D. Peretz", "status": "unverified", "sports_player_id": None}]
        apply_lineup_evidence(rows, [("a", 123, 1)])
        self.assertEqual(rows[0]["sports_player_id"], 123)
        self.assertEqual(rows[0]["lineup_match_ids"], [1])
        sports["home"]["players"].append(sports["home"]["players"][0])
        self.assertEqual(match_lineup_identities(goal, sports), [])

    def test_lineup_conflict_remains_unverified(self):
        rows = [{"goal_player_id": "a", "status": "unverified", "sports_player_id": None}]
        apply_lineup_evidence(rows, [("a", 1, 11), ("a", 2, 12)])
        self.assertIsNone(rows[0]["sports_player_id"])

    def test_duplicate_audit_preserves_catalog(self):
        catalog = [{"player_id": "a", "club_id": "club"}, {"player_id": "b", "club_id": "club"}]
        profiles = {key: {"birthdate": "2001-01-01", "number": "10"} for key in ("a", "b")}
        results = [{"goal_player_id": key, "name": key, "sports_player_id": None} for key in ("a", "b")]
        groups = audit_duplicate_candidates(catalog, profiles, results)
        self.assertEqual(groups[0]["goal_player_ids"], ["a", "b"])
        self.assertEqual(len(results), 2)

    def test_requires_matching_birthdate_and_rejects_duplicate_identities(self):
        catalog = [{'player_id': 'a', 'name': 'Silva Miguel', 'club_id': 'club', 'club': 'Club'},
                   {'player_id': 'b', 'name': 'B. Player', 'club_id': 'club', 'club': 'Club'}]
        profiles = {'a': {'name': 'Silva Miguel', 'birthdate': '1995-04-07'},
                    'b': {'name': 'B. Player', 'birthdate': '1995-04-08'}}
        sports = {1: {'id': 1, 'name': 'Miguel Silva', 'shortName': 'M. Silva', 'dateOfBirthTimestamp': 797212800, 'team_id': 10},
                  2: {'id': 2, 'name': 'B. Player', 'dateOfBirthTimestamp': 797212800, 'team_id': 10}}
        results = match_players(catalog, profiles, sports, {'club': 10})
        self.assertEqual(results[0]['sports_player_id'], 1)
        self.assertIsNone(results[1]['sports_player_id'])
        duplicate = dict(catalog[0], player_id='c')
        profiles['c'] = profiles['a']
        results = match_players(catalog + [duplicate], profiles, sports, {'club': 10})
        self.assertEqual(results[0]['status'], 'ambiguous')
        self.assertIsNone(results[2]['sports_player_id'])
