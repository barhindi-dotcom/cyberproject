import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic
from unittest.mock import Mock

from database import Database
from fantasy_team import FantasyTeam
from load_limits import RateLimiter
from season_scoring import SeasonScoring
from server import Server


class AdminGameTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Database(Path(folder.name) / "test.sqlite3")
        for name, role in (("manager", "admin"), ("player", "user"), ("offline", "user")):
            self.db.create_user(name, b"salt", b"hash", role=role)
        self.ids = {name: self.db.find_user(name)[0] for name in ("manager", "player", "offline")}
        self.season = "2026/2027"
        self.server = Server.__new__(Server)
        self.server.database = self.db
        self.server.season = self.season
        self.server._account_limits = RateLimiter(50, 2)
        self.server._sessions_lock = Lock()
        self.server.security_log = Mock()
        self.server.sessions = {name: (user, monotonic() + 120) for name, user in self.ids.items() if name != "offline"}
        self.server._catalog_data = json.loads(Path(__file__).with_name("players.json").read_text(encoding="utf-8"))
        self.server.fantasy_team = FantasyTeam(position_overrides=lambda: self.db.player_position_overrides(self.season))

    def request(self, action, token, **fields):
        payload = (json.dumps({"action": action, "token": token, **fields}) + "\n").encode()
        return json.loads(self.server._reply(payload))

    def test_admin_route_updates_prices_positions_and_notifies_offline_players(self):
        row = self.server._catalog_data["players"][0]
        player = row["player_id"]
        position = "MID" if row["position"] != "MID" else "FWD"
        fields = {"player_id": player, "price_units": 113, "position": position}
        self.assertFalse(self.request("admin_game_update_player", "player", **fields)["ok"])
        self.assertFalse(self.request("admin_game_broadcast", "missing", message="Hello")["ok"])
        self.assertTrue(self.request("admin_game_update_player", "manager", **fields)["ok"])
        self.assertEqual(self.server.fantasy_team.catalog[player][2], position)
        public = self.server._handle_team_request({"action": "catalog_updates"})
        self.assertEqual(next(row for row in public["players"] if row["player_id"] == player)["position"], position)
        market = self.db.market_state(None, self.server.fantasy_team.catalog)
        self.assertEqual(market["price_units"][player], 113)
        self.assertEqual(Database(self.db.path).player_position_overrides(self.season)[player], position)
        self.assertEqual(self.request("admin_game_broadcast", "manager", message="Hello")["recipients"], 2)
        self.assertEqual(self.db.league_notices(self.ids["manager"]), [])
        notice, = self.db.league_notices(self.ids["offline"])
        self.assertEqual(notice["message"], "Hello")
        self.db.league_notices(self.ids["player"], notice["id"])
        self.assertEqual(self.db.league_notices(self.ids["offline"]), [notice])
        self.assertEqual(self.db.league_notices(self.ids["offline"], notice["id"]), [])

    def test_manual_window_survives_sync_and_relocks_before_play(self):
        user = self.ids["player"]
        previous = ["p0", "p1"]
        next_squad = ["p2", "p3"]
        schedule = [("fixture", self.season, 17, 10000, "Home", "Away", "SCHEDULED", None, None)]
        def sync(at):
            self.db.update_transfer_windows(self.season, [(17, 2000, False, None)], at, fixtures=schedule)
        sync(1000)
        self.assertIsNone(self.db.save_team(user, previous, "p0"))
        self.db.admin_set_transfer_window(self.season, 17, "closed", now=1100)
        self.assertTrue(self.db.home_overview(user, self.season, now=1100)["transfers_locked"])
        self.assertEqual(self.db.round_score(user, self.season, 17)["captain_id"], "p0")
        self.assertIsNotNone(self.db.save_team(user, next_squad, "p2", enforce_window=True, now=1100))
        self.db.admin_set_transfer_window(self.season, 17, "open", now=1200)
        sync(2200)
        self.db = Database(self.db.path)
        self.assertFalse(self.db.home_overview(user, self.season, now=2200)["transfers_locked"])
        self.assertIsNone(self.db.save_team(user, next_squad, "p2", enforce_window=True, now=2200))
        self.db.admin_set_transfer_window(self.season, 17, "auto", now=2300)
        self.assertEqual(self.db.round_score(user, self.season, 17)["captain_id"], "p2")
        self.db.record_fixture("fixture", self.season, 17, {"p2": 4})
        self.db.admin_set_transfer_window(self.season, 17, "open", now=2400)
        self.assertEqual(self.db.round_score(user, self.season, 17)["total_points"], 8)

    def test_manual_open_does_not_leave_played_round_without_a_snapshot(self):
        user = self.ids["player"]
        schedule = [("fixture", self.season, 17, 2200, "Home", "Away", "SCHEDULED", None, None)]
        self.db.update_transfer_windows(self.season, [(17, 2000, False, None)], 1800, fixtures=schedule)
        self.db.save_team(user, ["p0"], "p0")
        self.db.admin_set_transfer_window(self.season, 17, "open", now=1900)
        self.assertIsNone(self.db.save_team(user, ["p1"], "p1", enforce_window=True, now=2100))
        self.assertIsNone(self.db.save_team(user, ["p2"], "p2", enforce_window=True, now=2200))
        self.assertEqual(self.db.round_score(user, self.season, 17)["captain_id"], "p1")

    def test_return_to_auto_after_postponement_does_not_restore_stale_deadline(self):
        user = self.ids["player"]
        schedule = [(f"match{i}", self.season, 17, 10000, "Home", "Away", "SCHEDULED") for i in range(7)]
        self.db.update_transfer_windows(self.season, [(17, 2000, False, None)], 1800, fixtures=schedule)
        self.db.save_team(user, ["p0"], "p0")
        self.db.admin_set_transfer_window(self.season, 17, "closed", now=1900)
        postponed = [(row[0], self.season, 17, None, "Home", "Away", "POSTPONED") for row in schedule]
        self.db.update_transfer_windows(self.season, [], 2200, fixtures=postponed)
        self.assertTrue(self.db.home_overview(user, self.season, now=2200)["transfers_locked"])
        self.db.admin_set_transfer_window(self.season, 17, "auto", now=2300)
        self.assertFalse(self.db.home_overview(user, self.season, now=2300)["transfers_locked"])
        self.assertIsNone(self.db.round_score(user, self.season, 17))

    def test_position_change_does_not_rewrite_history_or_break_a_saved_team(self):
        player = "goalkeeper"
        catalog = {player: (5, "club0", "GK")}
        for index, position in enumerate(("DEF",) * 4 + ("MID",) * 4 + ("FWD",) * 2, 1):
            catalog[str(index)] = (5, f"club{index}", position)
        lineup = list(catalog)
        user = self.ids["player"]
        self.db.save_team(user, lineup, player)
        with self.assertRaisesRegex(ValueError, "הרכב לא חוקי"):
            self.db.admin_update_player(self.season, player, 90, "MID", catalog, now=200)
        self.assertNotIn(player, self.db.market_state(None, catalog)["price_units"])
        with closing(sqlite3.connect(self.db.path)) as connection, connection:
            connection.execute("DELETE FROM user_teams WHERE user_id=?", (user,))
            connection.executemany("INSERT INTO scheduled_fixtures VALUES (?,?,?,?,?,?,?,?,?)", [
                ("past", self.season, 16, 100, "Home", "Away", "FINISHED", 1, 0),
                ("future", self.season, 17, 300, "Home", "Away", "FINISHED", 1, 0),
            ])
        self.db.admin_update_player(self.season, player, 90, "MID", catalog, now=200)
        scoring = SeasonScoring()
        event = {player: {"position": "GK", "minutes": 90, "goals": 1, "team_side": "home", "total_points": 5}}
        with closing(sqlite3.connect(self.db.path)) as connection:
            self.assertEqual(scoring.apply(connection, "past", event)[player]["position"], "GK")
            self.assertEqual(scoring.apply(connection, "future", event)[player]["position"], "MID")
