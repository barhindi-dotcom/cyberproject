import unittest
import sqlite3
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from database import Database
from protocol import LEAGUE_PAGE_SIZE


class PrivateLeagueTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.sqlite3"
        self.db = Database(self.path)
        self.season = "2026/2027"
        self.users = {}
        for name in ("alpha", "beta", "gamma"):
            self.db.create_user(name, b"salt", b"hash")
            self.users[name] = self.db.find_user(name)[0]

    def test_membership_and_rankings_after_corrections(self):
        alpha, beta, gamma = self.users.values()
        league = self.db.create_league(alpha, "Friends", self.season)
        code = league["invite_code"]
        self.assertEqual(self.db.list_leagues(alpha)["leagues"], [league])
        with self.assertRaisesRegex(ValueError, "Join this private league"):
            self.db.league_table(beta, code)
        with self.assertRaisesRegex(ValueError, "Invalid invitation"):
            self.db.join_league(beta, "NOT-THE-CODE")
        self.assertEqual(self.db.join_league(beta, code), league)
        self.db.join_league(beta, code)

        players = [f"p{i}" for i in range(11)]
        self.db.save_team(alpha, players, "p0")
        self.db.save_team(beta, players, "p1")
        self.db.lock_round(self.season, 1)
        self.db.record_fixture("match1", self.season, 1, {"p0": -5, "p1": 3})
        self.db.save_team(alpha, players, "p1")
        self.db.lock_round(self.season, 2)
        self.db.record_fixture("match2", self.season, 2, {"p1": 4})
        reopened = Database(self.path)
        self.assertEqual(self.ranks(reopened.league_table(alpha, code)), [
            {"rank": 1, "username": "beta", "points": 9},
            {"rank": 2, "username": "alpha", "points": 1},
        ])
        self.db.record_fixture("match1", self.season, 1, {"p0": 3, "p1": 3})
        self.db.join_league(gamma, code)
        self.assertEqual(reopened.league_table(gamma, code)["total_points"], 34)
        statistics = reopened.league_table(gamma, code)["statistics"]
        self.assertEqual(statistics["founder"], "alpha")
        self.assertEqual([(row["round"], row["total"], row["leader_points"]) for row in statistics["rounds"]],
                         [(1, 18, 9), (2, 16, 8)])
        self.assertEqual({row["username"] for row in statistics["rounds"][0]["leaders"]}, {"alpha", "beta"})
        self.db.lock_round("2027/2028", 1)
        self.db.record_fixture("future", "2027/2028", 1, {"p0": 100})
        self.assertEqual(self.ranks(reopened.league_table(gamma, code)), [
            {"rank": 1, "username": "alpha", "points": 17},
            {"rank": 1, "username": "beta", "points": 17},
            {"rank": 3, "username": "gamma", "points": 0},
        ])
        other = self.db.create_league(gamma, "Other league", self.season)
        self.assertNotEqual(code, other["invite_code"])
        with self.assertRaises(ValueError):
            self.db.league_table(alpha, other["invite_code"])

    def test_manager_permissions_cooldowns_and_reusable_names(self):
        alpha, beta, gamma = self.users.values()
        code = self.db.create_league(alpha, "Friends", self.season)["invite_code"]
        self.db.join_league(beta, code)
        self.db.create_league(gamma, "Taken", self.season)
        member_view = self.db.league_table(beta, code)
        self.assertFalse(member_view["can_manage"])
        self.assertTrue(next(row for row in member_view["standings"] if row["username"] == "alpha")["is_manager"])
        self.assertTrue(self.db.league_table(alpha, code)["can_manage"])
        for action, args in ((self.db.rename_league, ("New",)),
                             (self.db.remove_league_member, ("alpha", "")), (self.db.delete_league, ())):
            with self.assertRaises(ValueError):
                action(beta, code, *args)
        with self.assertRaises(ValueError):
            self.db.rename_league(alpha, code, " TAKEN ", now=100)
        self.db.rename_league(alpha, code, "New", now=100)
        self.db.create_league(gamma, "Friends", self.season)
        with self.assertRaises(ValueError):
            self.db.rename_league(alpha, code, "Next", now=86499)
        self.db.rename_league(alpha, code, "Next", now=86500)
        with self.assertRaises(ValueError):
            self.db.remove_league_member(alpha, code, "alpha", "")
        self.db.remove_league_member(alpha, code, "beta", "", now=100000)
        with self.assertRaises(ValueError):
            self.db.league_table(beta, code)
        with self.assertRaises(ValueError):
            self.db.join_league(beta, code, now=186399)
        reopened = Database(self.path)
        reopened.join_league(beta, code, now=186400)
        self.assertEqual(reopened.league_table(beta, code)["member_count"], 2)
        reopened.delete_league(alpha, code)
        self.assertEqual(reopened.list_leagues(beta)["leagues"], [])
        with self.assertRaises(ValueError):
            reopened.join_league(beta, code)
        self.assertEqual(reopened.create_league(beta, "Next", self.season)["name"], "Next")

    def test_concurrent_joins_share_the_ten_member_limit(self):
        alpha = self.users["alpha"]
        code = self.db.create_league(alpha, "Limited", self.season)["invite_code"]
        users = []
        for number in range(12):
            name = f"entrant{number:02}"
            self.db.create_user(name, b"salt", b"hash")
            users.append(self.db.find_user(name)[0])

        def join(user):
            try:
                self.db.join_league(user, code)
            except ValueError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=6) as workers:
            self.assertEqual(sum(workers.map(join, users)), 9)
        table = self.db.league_table(alpha, code)
        self.assertEqual(table["member_count"], 10)
        self.assertEqual(len(table["removable_members"]), 9)

    def test_shared_management_and_persistent_removal_notice(self):
        alpha, beta, gamma = self.users.values()
        code = self.db.create_league(alpha, "Friends", self.season)["invite_code"]
        self.db.join_league(beta, code)
        with self.assertRaises(ValueError):
            self.db.set_league_manager(beta, code, "beta", True)
        self.db.set_league_manager(alpha, code, "beta", True)
        self.db.set_league_manager(beta, code, "alpha", False)
        with self.assertRaises(ValueError):
            self.db.set_league_manager(beta, code, "beta", False)
        self.db.rename_league(beta, code, "Renamed", now=100)
        with self.assertRaises(ValueError):
            self.db.delete_league(alpha, code)
        self.db.remove_league_member(beta, code, "alpha", "Optional reason", now=200)
        reopened = Database(self.path)
        self.assertEqual(reopened.league_table(beta, code)["statistics"]["founder"], "alpha")
        notice, = reopened.league_notices(alpha)
        self.assertEqual((notice["league_name"], notice["reason"], notice["rejoin_at"]),
                         ("Renamed", "Optional reason", 86600))
        self.assertEqual(reopened.league_notices(gamma, notice["id"]), [])
        self.assertEqual(reopened.league_notices(alpha), [notice])
        reopened.join_league(alpha, code, now=86600)
        self.assertFalse(reopened.league_table(alpha, code)["can_manage"])
        reopened.delete_league(beta, code)
        self.assertEqual(reopened.league_notices(alpha), [notice])
        self.assertEqual(reopened.league_notices(alpha, notice["id"]), [])

    def test_global_standings_include_all_accounts_and_only_current_season(self):
        alpha, beta, gamma = self.users.values()
        self.db.create_league(alpha, "Private", self.season)
        players = [f"p{i}" for i in range(11)]
        self.db.save_team(alpha, players, "p0")
        self.db.save_team(beta, players, "p1")
        self.db.lock_round(self.season, 1)
        self.db.record_fixture("match1", self.season, 1, {"p0": 3, "p1": -2})
        self.db.lock_round("2027/2028", 1)
        self.db.record_fixture("future", "2027/2028", 1, {"p1": 100})
        table = Database(self.path).league_table(gamma, None, season=self.season)
        self.assertEqual(self.ranks(table), [
            {"rank": 1, "username": "alpha", "points": 4},
            {"rank": 2, "username": "gamma", "points": 0},
            {"rank": 3, "username": "beta", "points": -1},
        ])
        self.assertEqual(table["viewer"]["username"], "gamma")
        self.assertEqual(table["leader_points"], 4)
        for i in range(25):
            self.db.create_user(f"user{i:02}", b"salt", b"hash")
        first = self.db.league_table(alpha, None, season=self.season)
        second = self.db.league_table(alpha, None, first["next_offset"], self.season)
        third = self.db.league_table(alpha, None, second["next_offset"], self.season)
        self.assertEqual(len(first["standings"]), LEAGUE_PAGE_SIZE)
        self.assertEqual(len(second["standings"]), LEAGUE_PAGE_SIZE)
        self.assertEqual(len(third["standings"]), 8)
        self.assertEqual(second["leader_points"], 4)
        self.assertIsNone(third["next_offset"])

    @staticmethod
    def ranks(table):
        return [{key: row[key] for key in ("rank", "username", "points")} for row in table["standings"]]

    def test_team_names_and_round_statistics(self):
        alpha, beta, gamma = self.users.values()
        self.assertIsNone(self.db.get_team_name(alpha))
        with self.assertRaises(ValueError):
            self.db.set_team_name(alpha, " ")
        with self.assertRaises(ValueError):
            self.db.set_team_name(alpha, "x" * 31)
        self.assertEqual(self.db.set_team_name(alpha, "  מכבי אלופים  "), "מכבי אלופים")
        self.assertEqual(self.db.set_team_name(alpha, "Other"), "מכבי אלופים")
        self.assertIsNone(self.db.get_team_name(beta))
        league = self.db.create_league(alpha, "Friends", self.season)
        self.db.join_league(beta, league["invite_code"])
        players = [f"p{i}" for i in range(11)]
        self.db.save_team(alpha, players, "p0")
        self.db.lock_round(self.season, 1)
        self.db.record_fixture("match1", self.season, 1, {"p0": -2})
        self.db.save_team(beta, players, "p1")
        self.db.lock_round(self.season, 2)
        self.db.record_fixture("match2", self.season, 2, {"p0": 3, "p1": 1})
        self.db.lock_round(self.season, 3)
        reopened = Database(self.path)
        self.assertEqual(reopened.get_team_name(alpha), "מכבי אלופים")
        table = reopened.league_table(alpha, league["invite_code"])
        self.assertEqual(table["latest_round"], 2)
        rows = {row["username"]: row for row in table["standings"]}
        self.assertEqual(rows["alpha"]["team_name"], "מכבי אלופים")
        self.assertEqual(rows["alpha"]["round_points"], 7)
        self.assertEqual(rows["alpha"]["average_points"], 1.5)
        self.assertEqual(rows["alpha"]["rounds_counted"], 2)
        self.assertEqual(rows["beta"]["average_points"], 5)
        self.assertEqual(rows["beta"]["rounds_counted"], 1)
        global_rows = {row["username"]: row for row in reopened.league_table(alpha, None, season=self.season)["standings"]}
        self.assertIsNone(global_rows["gamma"]["average_points"])
        self.assertIsNone(global_rows["gamma"]["round_points"])

    def test_existing_database_migration(self):
        old_path = self.path.with_name("old.sqlite3")
        with closing(sqlite3.connect(old_path)) as connection, connection:
            connection.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, salt BLOB NOT NULL, password_hash BLOB NOT NULL)")
            connection.execute("INSERT INTO users VALUES (1, 'legacy', ?, ?)", (b"salt", b"hash"))
        old = Database(old_path)
        self.assertEqual(old.find_user("legacy"), (1, b"salt", b"hash"))
        self.assertIsNone(old.get_team_name(1))
        self.assertEqual(old.set_team_name(1, "Legacy FC"), "Legacy FC")
        self.assertEqual(Database(old_path).get_team_name(1), "Legacy FC")

    def test_account_roles_default_to_user_for_existing_and_new_accounts(self):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("ALTER TABLE users DROP COLUMN role")
        migrated = Database(self.path)
        migrated.create_user("new", b"salt", b"hash")
        migrated.create_google_user("google", "subject", "google@example.com")
        with closing(sqlite3.connect(self.path)) as connection, connection:
            self.assertEqual(connection.execute("SELECT DISTINCT role FROM users").fetchall(), [("user",)])
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("UPDATE users SET role='invalid' WHERE username='alpha'")
            connection.execute("UPDATE users SET role='admin' WHERE username='alpha'")
        Database(self.path)
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(connection.execute("SELECT role FROM users WHERE username='alpha'").fetchone(),
                             ("admin",))
