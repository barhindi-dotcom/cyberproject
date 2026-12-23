import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from catalog_sync import CatalogSync
from database import Database
from fantasy_team import FantasyTeam
from football_api import FootballAPIError
from player_profile import read_player_profile
from statistics_sync import StatisticsSync
from squad_screen import SquadDraft


class CatalogSyncTests(unittest.TestCase):
    def test_confirmed_starter_and_bench_are_added_persisted_and_synchronized(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "catalog.sqlite3"
            db = Database(path)
            season, season_id = "2026/2027", 96740
            home_id, away_id = "cmri0gzppbwt7lb0714nsowou", "cmri0gzprbwt9lb07z57wk308"
            kickoff = 1800000000
            clubs = [(home_id, "Beitar Jerusalem"), (away_id, "Hapoel Tel Aviv")]
            static = []
            static_mapping = []
            goal, sports = {"hasLineups": True}, {"confirmed": True}
            for side, (club_id, club) in zip(("home", "away"), clubs):
                goal[side] = {"startingLineups": [], "substitutes": []}
                sports[side] = {"players": []}
                for number in range(1, 12):
                    player_id = f"{side}{number}"
                    sports_id = (100 if side == "home" else 200) + number
                    name = f"Player {side} {number}"
                    if player_id != "home11":
                        static.append({"player_id": player_id, "name": name, "club_id": club_id, "club": club,
                                       "position": "MID", "price_millions": 9})
                        static_mapping.append({"goal_player_id": player_id, "sports_player_id": sports_id, "status": "verified"})
                    goal[side]["startingLineups"].append({"playerId": player_id, "playerKey": player_id,
                        "lineupPlayer": name, "lineupNumber": str(number), "playerPosition": "Midfielders"})
                    sports[side]["players"].append({"player": {"id": sports_id, "name": name}, "shirtNumber": number,
                                                   "substitute": False, "statistics": {"minutesPlayed": 90, "goals": 1}})
            goal["home"]["substitutes"].append({"playerId": "new-bench", "playerKey": "bench",
                "lineupPlayer": "New Reserve", "lineupNumber": "25", "playerPosition": "Goalkeepers"})
            sports["home"]["players"].append({"player": {"id": 888, "name": "New Reserve"}, "shirtNumber": 25,
                                              "substitute": True, "statistics": {}})
            catalog = {"season": season, "league_id": "league", "players": static}
            goal_api = Mock()
            goal_api.fixture_details.return_value = {"data": {"leagueYear": season, "leagueId": "league",
                "matchStatus": "SCHEDULED", "homeTeamId": home_id, "awayTeamId": away_id}}
            goal_api.fixture_lineups.return_value = {"data": goal}
            goal_api.fixture_substitutions.return_value = {"data": []}
            goal_api.team_players.return_value = {"data": [{"id": "new-bench", "name": "New Reserve", "type": "Goalkeepers", "name_he": "שוער חדש"}]}
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.execute("INSERT INTO scheduled_fixtures VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                   ("new-fixture", season, 16, kickoff, clubs[0][1], clubs[1][1], "SCHEDULED", None, None))
            sync = CatalogSync(db, goal_api, catalog, season_id, static_mapping)
            self.assertEqual(sync.step(kickoff-1800), "new-fixture")
            self.assertEqual(len(db.catalog_players(season)), 2)
            self.assertEqual(db.catalog_appearance_counts(season, "home11"), (0, 0))
            goal_api.fixture_details.return_value["data"]["matchStatus"] = "FINISHED"
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.execute("UPDATE scheduled_fixtures SET status='FINISHED', home_score=1, away_score=0 WHERE fixture_id='new-fixture'")
            self.assertEqual(sync.step(kickoff+10000), "new-fixture")
            self.assertIsNone(sync.step(kickoff+10001))
            rows = {row["player_id"]: row for row in db.catalog_players(season)}
            self.assertEqual(set(rows), {"home11", "new-bench"})
            self.assertEqual(rows["new-bench"]["price_millions"], 6)
            self.assertEqual(rows["new-bench"]["name_he"], "שוער חדש")
            self.assertEqual(db.catalog_appearance_counts(season, "home11"), (1, 1))
            self.assertEqual(db.catalog_appearance_counts(season, "new-bench"), (0, 0))
            self.assertEqual(read_player_profile(db, season, season_id, "new-bench", None, "GK", True)["status"], "bench_only")
            sync.refresh("new-fixture")
            self.assertEqual(len(db.catalog_players(season)), 2)
            self.assertEqual(db.catalog_appearance_counts(season, "home11"), (1, 1))

            db.discover_statistics_matches(season_id, [{"id": 910, "startTimestamp": kickoff,
                "homeTeam": {"id": 5204}, "awayTeam": {"id": 5396}}], kickoff)
            db.save_catalog_sports_lineup(season_id, 910, sports)
            sync.reconcile(kickoff)
            rows = {row["player_id"]: row for row in Database(path).catalog_players(season)}
            self.assertEqual(rows["home11"]["sports_id"], 111)
            self.assertEqual(rows["new-bench"]["sports_id"], 888)
            mapping_path = Path(folder) / "mapping.json"
            mapping_path.write_text(json.dumps({"season": season, "season_id": season_id, "players": []}), encoding="utf8")
            api = Mock(SEASON_ID=season_id)
            api.match_lineups.return_value = sports
            api.player_statistics.side_effect = lambda player_id: {"appearances": int(player_id == 111), "goals": int(player_id == 111)}
            statistics = StatisticsSync(Database(path), api, season, mapping_path)
            for tick in range(5):
                statistics.step(kickoff + tick*12)
            self.assertEqual(db.get_player_season_statistics(season_id, 111)["statistics"]["goals"], 1)
            self.assertEqual(read_player_profile(db, season, season_id, "home11", 111, "MID")["statistics"]["appearances"], 1)
            self.assertEqual(read_player_profile(db, season, season_id, "new-bench", 888, "GK", True)["status"], "bench_only")
            # New players can enter an already-open client draft and the server's validator.
            catalog_path = Path(folder) / "players.json"
            catalog_path.write_text(json.dumps(catalog), encoding="utf8")
            validator = FantasyTeam(catalog_path, dynamic_players=lambda: Database(path).catalog_players(season))
            self.assertIn("new-bench", validator.catalog)
            draft = SquadDraft(static)
            draft.apply_market({"team_value_units": 1000, "price_units": {}, "catalog_updates": list(rows.values())})
            self.assertIn("new-bench", draft.players)

            # A second finished match has no GOAL lineup. The Sports lineup confirms
            # the reserve's first appearance and another new bench player.
            second = kickoff + 604800
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.execute("INSERT INTO scheduled_fixtures VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                   ("second-fixture", season, 17, second, clubs[0][1], clubs[1][1], "FINISHED", 1, 0))
            db.discover_statistics_matches(season_id, [{"id": 911, "startTimestamp": second,
                "homeTeam": {"id": 5204}, "awayTeam": {"id": 5396}}], second)
            sports["home"]["players"][-1]["statistics"] = {"minutesPlayed": 12}
            sports["home"]["players"].append({"player": {"id": 889, "name": "New Defender", "position": "D"},
                                             "shirtNumber": 26, "substitute": True, "statistics": {}})
            db.save_catalog_sports_lineup(season_id, 911, sports)
            goal_api.fixture_lineups.side_effect = FootballAPIError("Lineup missing")
            goal_api.team_players.return_value = {"data": [{"id": "new-defender", "name": "New Defender", "number": "26", "type": "Defenders"}]}
            self.assertEqual(sync.step(second+10000), "second-fixture")
            self.assertEqual(db.catalog_appearance_counts(season, "new-bench"), (1, 0))
            self.assertEqual({row["player_id"]: row["sports_id"] for row in db.catalog_players(season)}["new-defender"], 889)


if __name__ == "__main__":
    unittest.main()
