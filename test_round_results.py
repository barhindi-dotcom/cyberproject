import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from database import Database
from match_scoring import score_match
from round_admin import import_cached_fixture
from test_match_minutes import lineup


class RoundResultsTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.sqlite3"
        self.db = Database(self.path)
        self.season = "2026/2027"
        for username in ("alpha", "beta"):
            self.db.create_user(username, b"salt", b"hash")
        self.alpha = self.db.find_user("alpha")[0]
        self.beta = self.db.find_user("beta")[0]
        self.lineups = {side: lineup(side) for side in ("home", "away")}
        for side in self.lineups.values():
            for player in side["startingLineups"] + side["substitutes"]:
                player["playerPosition"] = "Midfielders"
        self.players = ["home-player-0", "home-player-11", "home-player-12"] + [
            f"p{i}" for i in range(8)
        ]
        self.db.save_team(self.alpha, self.players, self.players[0])
        self.db.save_team(self.beta, [f"other{i}" for i in range(11)], "other0")
        self.db.lock_round(self.season, 14)
        self.db.update_transfer_windows(self.season, [], 200000, fixtures=[
            ("match", self.season, 14, 100000, "Home", "Away", "FINISHED", 1, 0),
            ("pending", self.season, 14, 150000, "Other", "Away 2", "FINISHED", 0, 0),
            ("postponed", self.season, 14, None, "Other 2", "Other 3", "POSTPONED", None, None),
            ("next", self.season, 15, 400000, "Home", "Away", "SCHEDULED", None, None),
            ("historical", self.season, 13, 50000, "Home", "Away", "FINISHED", 2, 1),
        ])

    def test_frozen_squad_active_substitute_and_pending_data(self):
        details = {"matchStatus": "FINISHED", "homeTeamFtScore": 1, "awayTeamFtScore": 0}
        substitutions = [{"team": "home", "time": "90+2", "substitutionPlayerId": "home0 | home11"}]
        cards = [{"card": "yellow card", "time": "20", "homePlayerId": "home0"}]
        events = [{"type": "GOAL", "id": "one", "homeScorerId": "home0"}]
        scores = score_match(details, self.lineups, substitutions, cards, events)
        self.assertEqual(scores["home-player-11"]["minutes"], 0)
        self.assertTrue(scores["home-player-11"]["appeared"])
        self.assertFalse(scores["home-player-12"]["appeared"])
        self.assertEqual(self.db.pending_score_fixtures(self.season), ["match", "pending"])
        self.db.record_fixture("match", self.season, 14,
                               {player: row["total_points"] for player, row in scores.items()}, scores)
        self.assertEqual(self.db.pending_score_fixtures(self.season), ["pending"])
        self.db.save_team(self.alpha, [f"new{i}" for i in range(11)], "new0")
        reopened = Database(self.path)
        result = reopened.round_results(self.alpha, self.season, now=200000)
        self.assertEqual(result["round"], 14)
        self.assertEqual(result["rounds"], [13, 14, 15])
        self.assertEqual([match["active"] for match in result["matches"]], [2, None, None])
        self.assertEqual(result["matches"][0]["score"], [1, 0])
        self.assertEqual(result["details_count"], 1)
        players = {row["id"]: row for row in result["players"]}
        self.assertEqual(players["home-player-0"]["stats"], {
            "appearances": 1, "minutes": 90, "bonus_90": 1, "goals": 1, "yellow_cards": 1
        })
        self.assertEqual(players["home-player-0"]["points"], 8)
        self.assertEqual(players["home-player-11"]["stats"]["appearances"], 1)
        self.assertEqual(players["home-player-12"]["stats"], {})
        self.assertEqual(result["total_points"], reopened.round_score(self.alpha, self.season, 14)["total_points"])
        other = reopened.round_results(self.beta, self.season, 14)
        self.assertEqual(other["matches"][0]["active"], 0)
        self.assertNotIn("home-player-0", {row["id"] for row in other["players"]})

    def test_verified_profile_import_counts_in_results_and_league_only_once(self):
        self.db.save_profile_scores("match", {
            self.players[0]: {"total_points": 4, "minutes": 90, "appeared": True},
        })
        self.db.queue_score_verification(self.players[0], ["match"], 100)
        self.assertFalse(import_cached_fixture(self.db, "match", "league"))
        self.db.clear_official_score_verifications({"match": {self.players[0]: {}}})
        self.db.save_team(self.alpha, [f"new{i}" for i in range(11)], "new0")
        self.assertTrue(import_cached_fixture(self.db, "match", "league"))
        self.assertTrue(import_cached_fixture(self.db, "match", "league"))
        results = self.db.round_results(self.alpha, self.season, 14)
        self.assertEqual(results["total_points"], 8)
        self.assertEqual(results["matches"][0]["active"], 1)
        self.assertEqual(results["players"][0]["points"], 8)
        self.assertEqual(self.db.round_score(self.alpha, self.season, 14)["total_points"], 8)
        self.assertEqual(self.db.pending_score_fixtures(self.season), ["pending"])

    def test_full_match_minutes_and_win_bonus_are_separate(self):
        player = self.players[1]
        self.db.record_fixture("match", self.season, 14, {player: 3}, {
            player: {"appeared": True, "minutes": 90, "minutes_bonus": 2, "win_points": 1},
        })
        row = self.db.round_results(self.alpha, self.season, 14)["players"][1]
        self.assertEqual(row["points"], 3)
        self.assertEqual(row["stats"], {"appearances": 1, "minutes": 90, "bonus_90": 1, "win_points": 1})

    def test_default_round_switches_at_lock_before_kickoff(self):
        fixtures = [
            ("previous", self.season, 13, 100, "Home", "Away", "FINISHED", 1, 0),
            ("upcoming", self.season, 14, 11000, "Home", "Away", "SCHEDULED", None, None),
        ]
        self.db.update_transfer_windows(self.season, [(13, 50, True, 100), (14, 10000, False, None)],
                                        9000, fixtures=fixtures)
        self.assertEqual(self.db.round_results(self.alpha, self.season, now=9999)["round"], 13)
        self.assertEqual(self.db.round_results(self.alpha, self.season, now=10000)["round"], 14)
        self.assertEqual(self.db.round_player_points(self.season, now=9999)["round"], 13)
        self.assertEqual(self.db.round_player_points(self.season, now=10000)["round"], 14)
        self.assertEqual(self.db.round_results(self.alpha, self.season, 13, now=10000)["round"], 13)
        fixtures[1] = ("upcoming", self.season, 14, 11000, "Home", "Away", "FINISHED", 2, 0)
        self.db.update_transfer_windows(self.season, [(14, 10000, True, 15000), (15, 30000, False, None)],
                                        15000, fixtures=fixtures)
        self.assertEqual(self.db.round_results(self.alpha, self.season, now=22200)["round"], 14)

    def test_round_points_show_actual_awards_before_captain_multiplier(self):
        player = self.players[0]
        self.db.record_fixture("match", self.season, 14, {player: 7}, {
            player: {"position": "DEF", "legacy_total_points": 5, "minutes": 90,
                     "minutes_bonus": 2, "goals": 1, "win_points": 1, "total_points": 7},
        })
        self.assertEqual(self.db.round_player_points(self.season, now=200000)["points"], {player: 7})
        detail = self.db.round_player_points(self.season, player, now=200000)
        self.assertEqual(detail["total"], 7)
        self.assertEqual(sum(row["points"] for row in detail["rows"]), 7)
        self.assertEqual([row["points"] for row in detail["rows"][:3]], [0, 2, 4])
        self.assertEqual(self.db.round_results(self.alpha, self.season, 14)["players"][0]["points"], 14)

    def test_imported_round_before_schedule_sync_is_visible_and_consistent(self):
        self.db.lock_round(self.season, 16)
        self.db.record_fixture("missing-schedule", self.season, 16, {self.players[0]: 5}, {
            self.players[0]: {"appeared": True, "minutes": 90, "minutes_bonus": 2, "goals": 1}
        })
        data = self.db.round_results(self.alpha, self.season, now=200000)
        self.assertEqual(data["round"], 16)
        self.assertIn(16, data["rounds"])
        self.assertEqual(data["total_points"], self.db.round_score(self.alpha, self.season, 16)["total_points"])
        self.assertEqual(data["total_points"], 10)
        self.assertEqual(data["players"][0]["stats"]["goals"], 1)
        self.assertEqual(data["details_count"], 1)
        self.assertEqual(data["scheduled_details_count"], 0)
        self.assertEqual(data["matches"], [])

    def test_team_statistics_keep_the_locked_squad_for_each_round(self):
        old_player = self.players[0]
        self.db.update_transfer_windows(self.season, [], 500000, fixtures=[
            ("match", self.season, 14, 100000, "Home", "Away", "FINISHED", 1, 2),
            ("next", self.season, 15, 400000, "Home", "Away", "FINISHED", 2, 0),
        ])
        self.db.save_team(self.alpha, ["new-player", *self.players[1:]], "new-player")
        self.db.lock_round(self.season, 15)
        self.db.save_team(self.alpha, ["later-player", *self.players[1:]], "later-player")
        for fixture, number, old_goals, new_goals, clean in (
            ("match", 14, 1, 0, 0), ("next", 15, 0, 2, 3)
        ):
            self.db.record_fixture(fixture, self.season, number, {old_player: 3, "new-player": -7}, {
                old_player: {"appeared": True, "team_side": "home", "goals": old_goals, "goals_conceded_on_pitch": 1},
                "new-player": {"appeared": True, "team_side": "home", "goals": new_goals, "clean_sheet_bonus": clean,
                               "goals_conceded_on_pitch": 0},
            })
        statistics = Database(self.path).team_statistics(self.alpha, self.season)
        self.assertEqual(
            [(r["round"], r["points"], r["goals"], r["conceded"], r["clean_sheets"]) for r in statistics["rounds"]],
            [(14, 6, 1, 2, 0), (15, -14, 2, 0, 1)],
        )
        self.assertEqual(self.db.team_statistics_round(self.alpha, self.season, 14), {
            "locked": True, "players": [{"id": old_player, "goals": 1, "conceded": 1, "clean_sheet": False}],
            "captain_id": old_player, "player_points": {old_player: 6, **dict.fromkeys(self.players[1:], 0)},
        })
        self.assertEqual(self.db.team_statistics_round(self.alpha, self.season, 15), {
            "locked": True, "players": [{"id": "new-player", "goals": 2, "conceded": 0, "clean_sheet": True}],
            "captain_id": "new-player", "player_points": {"new-player": -14, **dict.fromkeys(self.players[1:], 0)},
        })
        self.assertEqual(self.db.team_statistics_round(self.alpha, self.season, 13), {"locked": False, "players": []})

    def test_future_preview_and_legacy_results(self):
        future = self.db.round_results(self.alpha, self.season, 15, now=200000)
        self.assertFalse(future["frozen"])
        self.assertEqual(len(future["players"]), 11)
        self.assertIsNone(future["total_points"])
        self.assertEqual(self.db.round_results(self.alpha, self.season, 13)["players"], [])
        self.db.lock_round(self.season, 15)
        self.db.create_user("late", b"salt", b"hash")
        late = self.db.find_user("late")[0]
        self.db.save_team(late, self.players, self.players[0])
        self.assertEqual(self.db.round_results(late, self.season, 15, now=200000)["players"], [])
        self.db.record_fixture("match", self.season, 14, {"home-player-0": -2})
        result = self.db.round_results(self.alpha, self.season, 14)
        self.assertEqual(result["total_points"], -4)
        self.assertIsNone(result["matches"][0]["active"])
        self.assertIn("match", self.db.pending_score_fixtures(self.season))
