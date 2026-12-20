import unittest
from player_identity import match_players


class PlayerIdentityTests(unittest.TestCase):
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
