import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from database import Database
from server import Server
from sports_api_pro import SportsAPIProError


class StatisticsStorageTests(unittest.TestCase):
    def test_persistence_updates_and_provider_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.sqlite3"
            provider = Mock(SEASON_ID=96740)
            server = Server(database_path=path, sports_api=provider)
            try:
                provider.player_statistics.return_value = {"goals": 2, "rating": 7.2}
                server.refresh_player_statistics(123)
                provider.player_statistics.return_value = {"goals": 3, "rating": 7.4}
                server.refresh_player_statistics(123)
                provider.player_statistics.side_effect = SportsAPIProError("Unavailable")
                with self.assertRaises(SportsAPIProError):
                    server.refresh_player_statistics(123)
                database = Database(path)
                self.assertEqual(database.get_player_season_statistics(96740, 123)["statistics"], {"goals": 3, "rating": 7.4})
                self.assertIsNone(database.get_player_season_statistics(96740, 124))
                provider.match_lineups.return_value = {"home": {"players": [
                    {"player": {"id": 123}, "statistics": {"minutesPlayed": 90, "goals": 1}},
                    {"player": {"id": 124}, "statistics": {"totalShots": 0}},
                ]}, "away": {"players": []}}
                self.assertEqual(server.refresh_match_statistics(456), 1)
                server.refresh_match_statistics(456)
                self.assertEqual(len(database.get_player_match_statistics(96740, 123)), 1)
                self.assertEqual(database.get_player_match_statistics(96740, 124), [])
                self.assertEqual(database.get_player_match_statistics(96740, 123)[0]["statistics"]["goals"], 1)
            finally:
                server.security_log.close()
