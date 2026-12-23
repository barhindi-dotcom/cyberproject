import unittest

from discipline_sync import sports_discipline
from player_profile import summarize_matches


class ProfileStatisticsTests(unittest.TestCase):
    def test_sparse_key_passes_and_clean_sheets(self):
        matches = [
            {"statistics": {"minutesPlayed": 90, "totalPass": 15, "accuratePass": 10, "keyPass": 2, "goalsConceded": 0, "rating": 8}},
            {"statistics": {"minutesPlayed": 70, "totalPass": 20, "accuratePass": 15, "goalsConceded": 0, "rating": 6}},
            {"statistics": {"minutesPlayed": 45, "totalPass": 5, "accuratePass": 4, "goalsConceded": 0}},
        ]
        stats = summarize_matches(matches)
        self.assertEqual(stats["keyPasses"], 2)
        self.assertEqual(stats["cleanSheet"], 2)
        self.assertEqual(stats["rating"], 7)
        matches.append({"statistics": {"source": "GOAL API", "minutesPlayed": 90}})
        self.assertNotIn("keyPasses", summarize_matches(matches))
        self.assertNotIn("cleanSheet", summarize_matches(matches))

    def test_cards_exclude_staff_rescinded_and_duplicate_incidents(self):
        yellow = {"incidentType": "card", "incidentClass": "yellow", "id": 1, "player": {"id": 12}}
        incidents = [
            yellow, yellow,
            {"incidentType": "card", "incidentClass": "yellowRed", "id": 2, "player": {"id": 12}},
            {"incidentType": "card", "incidentClass": "yellow", "id": 3, "manager": {"id": 8}},
            {"incidentType": "card", "incidentClass": "red", "id": 4, "player": {"id": 13}, "rescinded": True},
            {"incidentType": "period", "text": "FT"},
        ]
        self.assertEqual(sports_discipline(incidents), {"sports:12": [1, 1]})
        with self.assertRaises(ValueError):
            sports_discipline(incidents[:-1])
