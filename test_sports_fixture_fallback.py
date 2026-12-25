import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from database import Database
from football_api import FootballAPIError
from match_scoring import MatchScoringError
from round_admin import import_fixture, verified_fixture_scores
from sports_fixture_fallback import SportsFixtureFallback


class SportsFixtureFallbackTests(unittest.TestCase):
    def test_recovers_scoring_and_replaces_fixture_without_duplicates(self):
        with TemporaryDirectory() as directory:
            database = Database(Path(directory) / "test.sqlite3")
            mapping = json.loads(Path(__file__).with_name("sports_player_mapping.json").read_text(encoding="utf-8"))
            players = [r for r in mapping["players"] if r["status"] == "verified"][:22]
            details = {"id": "fixture", "leagueId": "league", "leagueYear": mapping["season"],
                       "matchRound": "1", "matchStatus": "FINISHED", "matchDate": "2026-11-01",
                       "homeTeamName": "Maccabi Tel Aviv", "awayTeamName": "Hapoel Haifa",
                       "homeTeamFtScore": 0, "awayTeamFtScore": 0}
            goal = Mock()
            goal.fixture_scoring_data.side_effect = FootballAPIError("Missing data")
            goal.fixture_details.return_value = {"data": details}
            goal.fixture_lineups.side_effect = FootballAPIError("Missing lineup")
            sports = Mock(SEASON_ID=mapping["season_id"])
            sports.finished_matches.return_value = [{"id": 555, "status": {"type": "finished"},
                "homeTeam": {"id": 5198}, "awayTeam": {"id": 5201}, "startTimestamp": 1793491200,
                "homeScore": {"current": 0}, "awayScore": {"current": 0}}]
            lineups = {"confirmed": True}
            for side, group in (("home", players[:11]), ("away", players[11:])):
                lineups[side] = {"players": [{"player": {"id": r["sports_player_id"], "name": r["name"]},
                    "position": "M", "substitute": False, "statistics": {"minutesPlayed": 90, "goals": 0, "goalAssist": 0}}
                    for r in group]}
            sports.match_lineups.return_value = lineups
            sports.match_incidents.return_value = [{"incidentType": "period", "text": "FT"}]
            fallback = SportsFixtureFallback(sports, database, goal, "league")
            database.lock_round(mapping["season"], 1)
            for _ in range(2):
                self.assertEqual(import_fixture(database, goal, "fixture", "league", fallback)[2], 22)
            self.assertEqual(len(database.get_player_match_statistics(mapping["season_id"], players[0]["sports_player_id"])), 1)
            lineups["home"]["players"][0]["player"]["id"] = 999999999
            with self.assertRaisesRegex(MatchScoringError, "unverified player"):
                import_fixture(database, goal, "fixture", "league", fallback)
            profile_fallback = SportsFixtureFallback(sports, database, goal, "league", profile_only=True)
            _, scores = verified_fixture_scores(goal, "fixture", profile_fallback)
            self.assertEqual(len(scores), 21)
            self.assertNotIn(players[0]["goal_player_id"], scores)
            self.assertEqual(scores[players[1]["goal_player_id"]]["total_points"], 2)
            match = sports.finished_matches.return_value[0]
            sports.finished_matches.return_value = [match, {**match, 'id': 556}]
            with self.assertRaisesRegex(MatchScoringError, 'Ambiguous'):
                SportsFixtureFallback(sports, database, goal, 'league').fixture_scoring_data('fixture')
            sports.finished_matches.return_value = [{**match, 'roundInfo': {'round': 2}}]
            with self.assertRaisesRegex(MatchScoringError, 'not found'):
                SportsFixtureFallback(sports, database, goal, 'league').fixture_scoring_data('fixture')
