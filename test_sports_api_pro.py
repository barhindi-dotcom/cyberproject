import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from sports_api_pro import SportsAPIPro, SportsAPIProError, normalize_league_standings
from football_api import FootballAPIError
from league_standings import confirmed_advance
from server import Server
from sports_fixture_fallback import TEAM_IDS


class SportsAPIProTests(unittest.TestCase):
    def test_new_result_must_be_confirmed_by_locally_recorded_fixtures(self):
        previous = {5198: {"played": 0}, 5396: {"played": 0}}
        candidate = {
            5198: dict(played=1, wins=1, draws=0, losses=0, scored=2, conceded=0),
            5396: dict(played=1, wins=0, draws=0, losses=1, scored=0, conceded=2),
        }
        self.assertFalse(confirmed_advance(candidate, previous, []))
        self.assertTrue(confirmed_advance(candidate, previous, [("Maccabi Tel Aviv", "Hapoel Tel Aviv", 2, 0)]))

    def test_agreement_is_saved_and_unavailable_or_divergent_sources_are_logged(self):
        teams = list(TEAM_IDS.items())
        goal = [{"rank": rank, "team_id": gid, "team": str(sid), "played": 1, "wins": 0, "draws": 1,
                 "losses": 0, "scored": 0, "conceded": 0, "points": -8 if sid == 61702 else 1,
                 "updated_at": "2026-12-29T12:00:00Z"}
                for rank, (gid, sid) in enumerate(teams, 1)]
        sports = [{"position": row["rank"], "teamId": sid, "teamName": row["team"], "played": 1,
                   "won": 0, "drawn": 1, "lost": 0, "goalsFor": 0, "goalsAgainst": 0, "points": row["points"]}
                  for row, (_, sid) in zip(goal, teams)]
        with TemporaryDirectory() as folder, patch("server.FootballAPI") as goal_api:
            path = Path(folder) / "standings.sqlite3"
            provider = Mock()
            provider.league_standings.return_value = sports
            goal_api.return_value.league_standings.return_value = goal
            server = Server(database_path=path, sports_api=provider)
            try:
                self.assertEqual(server.real_league_table()["verification"], "matched")
            finally:
                server.security_log.close()

            restarted = Server(database_path=path, sports_api=provider)
            try:
                with patch.object(restarted.security_log, "record") as log:
                    goal_api.return_value.league_standings.side_effect = FootballAPIError("Unavailable")
                    fallback = restarted.real_league_table()
                    self.assertEqual((fallback["verification"], fallback["source"]),
                                     ("single_source", "SportsAPIPro"))
                    self.assertEqual([call.args[0] for call in log.call_args_list],
                                     ["standings_source_unusable", "standings_fallback"])
                    restarted._standings_retry_at = 0
                    provider.league_standings.side_effect = SportsAPIProError("Unavailable")
                    saved = restarted.real_league_table()
                    self.assertTrue(saved["stale"])
                    self.assertEqual(len(saved["standings"]), 14)
                    self.assertEqual(saved["standings"][0]["updated_at"], goal[0]["updated_at"])

                    restarted._standings_retry_at = 0
                    goal_api.return_value.league_standings.side_effect = None
                    provider.league_standings.side_effect = None
                    sports[0]["position"], sports[1]["position"] = 2, 1
                    mismatch = restarted.real_league_table()
                    self.assertEqual(mismatch["verification"], "mismatch")
                    self.assertEqual(log.call_args.args[0], "standings_provider_mismatch")
                    self.assertEqual(len(log.call_args.kwargs["details"]["differences"]), 2)
            finally:
                restarted.security_log.close()

    def test_tiberias_deduction_updates_rank_once_and_only_for_2026_27(self):
        rows = [dict(position=i, teamId=i, played=15, won=4, drawn=0, lost=11, goalsFor=15,
                     goalsAgainst=20, points=25-i) for i in range(1, 15)]
        rows[9].update(teamId=61702, won=3, drawn=6, lost=6, points=15)
        self.open.return_value = io.BytesIO(json.dumps(
            {"success": True, "seasonId": "96740", "standings": rows}).encode())
        corrected = self.api.league_standings()
        self.assertEqual(corrected[-1]["lost"], 6)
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
