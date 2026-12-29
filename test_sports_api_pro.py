import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from sports_api_pro import SportsAPIPro, SportsAPIProError, normalize_league_standings


class SportsAPIProTests(unittest.TestCase):
    def test_tiberias_deduction_updates_rank_once_and_only_for_2026_27(self):
        rows = [dict(position=i, teamId=i, played=15, won=4, drawn=0, goalsFor=15,
                     goalsAgainst=20, points=25-i) for i in range(1, 15)]
        rows[9].update(teamId=61702, won=3, drawn=6, points=15)
        self.open.return_value = io.BytesIO(json.dumps(
            {"success": True, "seasonId": "96740", "standings": rows}).encode())
        corrected = self.api.league_standings()
        self.assertEqual((corrected[-1]["teamId"], corrected[-1]["points"]), (61702, 6))
        self.assertEqual(corrected[9]["teamId"], 11)
        self.assertEqual(normalize_league_standings(corrected, 96740), corrected)
        self.assertEqual(normalize_league_standings(rows, 12345)[9]["points"], 15)

    def setUp(self):
        self.api = SportsAPIPro(timeout=3)
        key = patch.dict("os.environ", {"SPORTSAPIPRO_API_KEY": "test-placeholder"})
        key.start()
        self.addCleanup(key.stop)
        opener = patch.object(self.api._opener, "open")
        self.open = opener.start()
        self.addCleanup(opener.stop)

    def test_season_statistics(self):
        statistics = {"minutesPlayed": 90, "rating": 7.4, "goals": 1}
        self.open.return_value = io.BytesIO(json.dumps({"success": True, "data": {"statistics": statistics}}).encode())
        self.assertEqual(self.api.player_statistics(123), statistics)
        request = self.open.call_args.args[0]
        self.assertEqual(request.full_url, self.api.BASE_URL + "/players/123/tournament/266/season/96740/statistics")
        self.assertEqual(request.get_header("X-api-key"), "test-placeholder")
        self.assertEqual(self.open.call_args.kwargs["timeout"], 3)

    def test_invalid_id_does_not_request(self):
        for player_id in (0, True, "../live"):
            with self.assertRaises(ValueError):
                self.api.player_statistics(player_id)
        self.open.assert_not_called()

    def test_provider_failures_hide_credentials(self):
        for code in (401, 403, 429, 500):
            with self.subTest(code=code):
                self.open.side_effect = HTTPError(None, code, "test-placeholder", None, io.BytesIO(b"test-placeholder"))
                with self.assertRaises(SportsAPIProError) as error:
                    self.api.player_statistics(123)
                self.assertNotIn("test-placeholder", str(error.exception))
        self.open.side_effect = URLError(TimeoutError())
        with self.assertRaisesRegex(SportsAPIProError, "timed out"):
            self.api.player_statistics(123)

    def test_missing_statistics(self):
        self.open.return_value = io.BytesIO(b'{"success":true,"data":{}}')
        with self.assertRaises(SportsAPIProError):
            self.api.player_statistics(123)
