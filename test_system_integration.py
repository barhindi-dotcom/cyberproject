import ast
import json
import random
import ssl
import subprocess
import sys
import time
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import Mock

from client import Client, read_players
from database import Database
from fantasy_team import FantasyTeam
from generate_tls_certificate import generate_certificate
from match_scoring import score_match
from round_admin import import_fixture


class SystemIntegrationTests(unittest.TestCase):
    """Exercise the real socket/TLS server with isolated accounts and a controlled match clock."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.database = Database(self.folder / "test.sqlite3")
        self.cert_dir = self.folder / "certs"
        generate_certificate(self.cert_dir)
        self.clock_file = self.folder / "clock.txt"
        self.now = time.time()
        self.set_clock(self.now)
        self.season = "2026/2027"
        self.catalog = read_players()
        self.players = {player["player_id"]: player for player in self.catalog}
        self.validator = FantasyTeam()
        self.names = ("alice", "bob", "charlie")
        self.teams = {name: self.make_team(index) for index, name in enumerate(self.names)}
        self.transfers = {name: self.make_team(index + 30) for index, name in enumerate(self.names)}
        self.captains = {name: team[0] for name, team in self.teams.items()}
        self.captains["bob"] = next(player for player in self.teams["bob"]
                                    if self.players[player]["club_id"] != self.players[self.captains["alice"]]["club_id"])
        self.league_id = json.loads(Path(__file__).with_name("players.json").read_text(encoding="utf-8"))["league_id"]
        self.server = None
        self.addCleanup(self.stop_server)
        self.start_server()

    def set_clock(self, value):
        self.now = value
        # Replace atomically: the subprocess always sees a complete timestamp.
        temporary = self.clock_file.with_suffix(".new")
        temporary.write_text(str(value), encoding="ascii")
        temporary.replace(self.clock_file)

    def make_team(self, seed):
        candidates = self.catalog.copy()
        random.Random(seed).shuffle(candidates)
        remaining = {"GK": 1, "DEF": 4, "MID": 4, "FWD": 2}
        clubs = Counter()
        result = []
        for player in candidates:
            position, club = player["position"], player["club_id"]
            if remaining[position] and clubs[club] < 2:
                result.append(player["player_id"])
                remaining[position] -= 1
                clubs[club] += 1
        self.validator.validate(result, result[0])
        return result

    def start_server(self):
        code = """
import sys
from pathlib import Path
from threading import Thread
import database
from server import Server
database.time = lambda: float(Path(sys.argv[3]).read_text(encoding='ascii'))
server = Server(port=0, database_path=sys.argv[1], cert_directory=sys.argv[2])
server._schedule_loop = lambda: None
server._score_loop = lambda: None
server._statistics_loop = lambda: None
Thread(target=server.serve_forever, daemon=True).start()
sys.stdin.readline()
server.security_log.close()
"""
        self.server = subprocess.Popen(
            [sys.executable, "-u", "-c", code, str(self.database.path), str(self.cert_dir), str(self.clock_file)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        queue = Queue()
        Thread(target=lambda: queue.put(self.server.stdout.readline()), daemon=True).start()
        line = queue.get(timeout=15)
        self.assertTrue(line.startswith("Listening on "), line)
        address = ast.literal_eval(line.split("Listening on ", 1)[1])
        self.clients = {name: Client(*address, trusted_certificate=self.cert_dir / "server-cert.pem")
                        for name in self.names}

    def stop_server(self):
        if self.server is not None:
            try:
                if self.server.poll() is None:
                    self.server.stdin.write("\n")
                    self.server.stdin.flush()
                    self.server.wait(timeout=10)
            finally:
                self.server.stdin.close()
                self.server.stdout.close()
                self.server = None

    def parallel(self, operation):
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda name: operation(name, self.clients[name]), self.names))
        # Exercise normal usage without tripping the documented per-account/IP request allowance.
        time.sleep(.55)
        return dict(zip(self.names, results))

    def all_ok(self, results):
        for name, response in results.items():
            self.assertTrue(response["ok"], (name, response.get("error")))

    def register_and_login(self):
        self.all_ok(self.parallel(lambda name, client: client.register(name, "Good1234")))
        for name, result in self.parallel(lambda name, client: client.login(name, "Good1234")).items():
            self.assertTrue(result[0], (name, result[1]))
        self.all_ok(self.parallel(lambda name, client: client.set_team_name(name + " XI")))

    def test_player_profile_over_tls_uses_cache_and_requires_login(self):
        mapping = json.loads(Path(__file__).with_name("sports_player_mapping.json").read_text(encoding="utf-8"))
        verified = [r for r in mapping["players"] if r["status"] == "verified"]
        first, second, pending = verified[:3]
        unknown = next(r for r in mapping["players"] if r["status"] != "verified")
        season_id = mapping["season_id"]
        self.database.save_player_season_statistics(season_id, first["sports_player_id"], {
            "appearances": 13, "minutesPlayed": 900, "goals": 0, "rating": 7.23, "provider_private": "hidden",
        })
        self.database.save_player_match_statistics(season_id, 12345, {
            second["sports_player_id"]: {"minutesPlayed": 90, "goals": 2, "goalAssist": 1, "rating": 8.1},
        })
        client = self.clients["alice"]
        self.assertFalse(client._team_request("player_profile", token="invalid", player_id=first["goal_player_id"])["ok"])
        self.register_and_login()
        profile = client.player_profile(first["goal_player_id"])["profile"]
        self.assertEqual(profile["status"], "season")
        self.assertEqual(profile["statistics"]["goals"], 0)
        self.assertNotIn("provider_private", profile["statistics"])
        partial = client.player_profile(second["goal_player_id"])["profile"]
        self.assertEqual((partial["status"], partial["statistics"]["appearances"], partial["statistics"]["assists"]), ("partial", 1, 1))
        self.assertEqual(partial["matches"][0]["match_id"], 12345)
        self.assertEqual(client.player_profile(pending["goal_player_id"])["profile"]["status"], "pending")
        bench = client.player_profile(unknown["goal_player_id"])["profile"]
        self.assertEqual(bench["status"], "bench_only")
        self.assertEqual(bench["statistics"], {})
        self.assertFalse(client.player_profile("invalid-player")["ok"])

    def test_discovered_player_is_available_to_running_clients_and_after_restart(self):
        self.register_and_login()
        self.schedule(self.now + 600)
        alice = self.clients["alice"]
        original = self.teams["alice"][0]
        player = {**self.players[original], "player_id": "new-season-player", "name": "New Player"}
        self.assertFalse(alice.player_profile(player["player_id"])["ok"])
        self.database.record_catalog_lineup(self.season, "new-fixture", "FINISHED", {}, [player], {})
        self.assertEqual(alice.load_team()["catalog_updates"][0]["player_id"], player["player_id"])
        self.assertEqual(alice.player_profile(player["player_id"])["profile"]["status"], "bench_only")
        team = [player["player_id"] if key == original else key for key in self.teams["alice"]]
        self.assertTrue(alice.save_team(team, player["player_id"])["ok"])
        self.stop_server()
        self.start_server()
        alice = self.clients["alice"]
        self.assertTrue(alice.login("alice", "Good1234")[0])
        self.assertEqual(alice.load_team()["team"]["player_ids"], team)

    def schedule(self, deadline, complete=False, postponed=False, score=0):
        kickoff = deadline + 86400
        home = self.players[self.captains["alice"]]["club"]
        away = self.players[self.captains["bob"]]["club"]
        status = "FINISHED" if score else "SCHEDULED"
        fixtures = [
            ("match", self.season, 14, kickoff, home, away, status, 0 if score else None, score or None),
            ("delayed", self.season, 14, None if postponed else kickoff + 3600, "Other", "Other 2",
             "FINISHED" if complete else "POSTPONED" if postponed else "SCHEDULED", 0 if complete else None, 0 if complete else None),
            ("next", self.season, 15, kickoff + 604800, "Next home", "Next away", "SCHEDULED", None, None),
        ]
        self.database.update_transfer_windows(
            self.season,
            [(14, deadline, complete, self.now if complete else None), (15, deadline + 604800, False, None)],
            self.now, fixtures=fixtures,
        )

    def match_scores(self, goals):
        positions = {"GK": "Goalkeepers", "DEF": "Defenders", "MID": "Midfielders", "FWD": "Forwards"}
        lineups = {}
        keys = {}
        for side, captain in (("home", self.captains["alice"]), ("away", self.captains["bob"])):
            club = self.players[captain]["club_id"]
            selected = list(dict.fromkeys(player for team in self.teams.values() for player in team
                                          if self.players[player]["club_id"] == club))
            selected += [p["player_id"] for p in self.catalog if p["club_id"] == club and p["player_id"] not in selected]
            rows = []
            for i, player in enumerate(selected[:14]):
                key = f"{side}{i}"
                keys[player] = key
                rows.append({"playerKey": key, "playerId": player, "playerPosition": positions[self.players[player]["position"]]})
            lineups[side] = {"startingLineups": rows[:11], "substitutes": rows[11:]}
        details = {"id": "match", "leagueId": self.league_id, "leagueYear": self.season,
                   "matchRound": 14, "matchStatus": "FINISHED", "homeTeamFtScore": 0, "awayTeamFtScore": goals}
        cards = [{"card": "red card", "time": "30", "homePlayerId": keys[self.captains["alice"]]}]
        events = [{"id": f"goal{i}", "type": "GOAL", "awayScorerId": keys[self.captains["bob"]]} for i in range(goals)]
        return details, score_match(details, lineups, [], cards, events)

    def expected_points(self, scores):
        return {name: sum(scores.get(player, {}).get("total_points", 0) *
                          (2 if player == self.captains[name] else 1)
                          for player in self.teams[name]) for name in self.names}

    def test_concurrent_season_flow_and_restart(self):
        self.register_and_login()
        deadline = self.now + 600
        self.schedule(deadline)
        self.all_ok(self.parallel(lambda name, client: client.save_team(self.teams[name], self.captains[name])))
        rejected = self.parallel(lambda name, client: client.save_team([self.teams[name][0]] * 11, self.captains[name]))
        self.assertTrue(all(not result["ok"] for result in rejected.values()))
        for name, result in self.parallel(lambda name, client: client.load_team()).items():
            self.assertEqual(result["team"], {"player_ids": self.teams[name], "captain_id": self.captains[name]})

        private = self.clients["alice"].create_league("Friends")["league"]["invite_code"]
        other = self.clients["charlie"].create_league("Separate")["league"]["invite_code"]
        self.assertTrue(self.clients["bob"].join_league(private)["ok"])
        self.assertTrue(self.clients["bob"].join_league(private)["ok"])
        self.assertFalse(self.clients["charlie"].league_table(private)["ok"])
        self.assertFalse(self.clients["alice"].league_table(other)["ok"])
        unknown = "000000000000"
        if unknown in (private, other):
            unknown = "FFFFFFFFFFFF" if "FFFFFFFFFFFF" not in (private, other) else "111111111111"
        self.assertFalse(self.clients["bob"].join_league(unknown)["ok"])
        self.assertEqual(len(self.clients["bob"].list_leagues()["leagues"]), 1)

        # All three accounts try to transfer after the deadline.
        self.set_clock(deadline + 1)
        self.schedule(deadline)
        rejected = self.parallel(lambda name, client: client.save_team(self.transfers[name], self.transfers[name][0]))
        self.assertTrue(all(not result["ok"] and "closed" in result["error"] for result in rejected.values()))
        self.schedule(deadline, postponed=True, score=3)
        details, scores = self.match_scores(3)
        self.assertEqual(scores[self.captains["alice"]]["total_points"], -5)
        self.assertGreaterEqual(scores[self.captains["bob"]]["total_points"], 14)
        api = Mock()
        api.fixture_scoring_data.return_value = (details, scores)
        import_fixture(self.database, api, "match", self.league_id)
        import_fixture(self.database, api, "match", self.league_id)
        expected = self.expected_points(scores)
        for name, result in self.parallel(lambda name, client: client.round_score(self.season, 14)).items():
            self.assertEqual(result["score"]["total_points"], expected[name])
            self.assertEqual(result["score"]["matches_imported"], 1)
        for name, result in self.parallel(lambda name, client: client.round_results(14)).items():
            data = result["results"]
            self.assertTrue(data["frozen"])
            self.assertEqual(data["total_points"], expected[name])
            self.assertEqual(data["matches"][0]["active"], sum(
                scores.get(player, {}).get("appeared", False) for player in self.teams[name]))
        # Provider correction replaces the previous scoring rather than adding it.
        self.schedule(deadline, postponed=True, score=2)
        details, scores = self.match_scores(2)
        api.fixture_scoring_data.return_value = (details, scores)
        import_fixture(self.database, api, "match", self.league_id)
        expected = self.expected_points(scores)
        for name, result in self.parallel(lambda name, client: client.home_overview()).items():
            self.assertTrue(result["overview"]["transfers_locked"])
            self.assertEqual(result["overview"]["season_points"], expected[name])
        for name, result in self.parallel(lambda name, client: client.global_table()).items():
            self.assertEqual({row["username"]: row["points"] for row in result["standings"]}, expected)
            self.assertEqual(result["viewer"]["username"], name)
        table = self.clients["bob"].league_table(private)
        self.assertEqual({row["username"] for row in table["standings"]}, {"alice", "bob"})
        self.assertEqual({row["username"]: row["points"] for row in table["standings"]},
                         {name: expected[name] for name in ("alice", "bob")})

        # One delayed game keeps the window closed even after the regular match ends.
        self.set_clock(self.now + 100000)
        self.schedule(deadline, postponed=True, score=2)
        self.assertFalse(self.clients["alice"].save_team(self.transfers["alice"], self.transfers["alice"][0])["ok"])
        self.schedule(deadline, complete=True, score=2)
        completion = self.now
        self.set_clock(completion + 7199)
        self.schedule(deadline, complete=True, score=2)
        self.assertFalse(self.clients["bob"].save_team(self.transfers["bob"], self.transfers["bob"][0])["ok"])
        self.set_clock(completion + 7200)
        self.schedule(deadline, complete=True, score=2)
        self.all_ok(self.parallel(lambda name, client: client.save_team(self.transfers[name], self.transfers[name][0])))
        # New transfers must never change the scoring snapshot for the previous round.
        for name, result in self.parallel(lambda name, client: client.round_score(self.season, 14)).items():
            self.assertEqual(result["score"]["total_points"], expected[name])
            self.assertEqual(result["score"]["captain_id"], self.captains[name])

        tokens = {name: client._token for name, client in self.clients.items()}
        self.stop_server()
        self.start_server()
        for name, client in self.clients.items():
            client._token = tokens[name]
        self.assertTrue(all(not result["ok"] for result in self.parallel(lambda name, client: client.load_team()).values()))
        self.assertTrue(all(result[0] for result in self.parallel(lambda name, client: client.login(name, "Good1234")).values()))
        for name, result in self.parallel(lambda name, client: client.load_team()).items():
            self.assertEqual(result["team"], {"player_ids": self.transfers[name], "captain_id": self.transfers[name][0]})
        self.assertEqual({row["username"]: row["points"] for row in self.clients["bob"].league_table(private)["standings"]},
                         {name: expected[name] for name in ("alice", "bob")})
        self.assertFalse(self.clients["charlie"].league_table(private)["ok"])
        self.all_ok(self.parallel(lambda name, client: client.logout()))

    def test_login_lockout_isolated_and_expires(self):
        self.register_and_login()
        alice, bob = self.clients["alice"], self.clients["bob"]
        self.assertTrue(alice.logout()["ok"])
        for _ in range(5):
            self.assertFalse(alice.login("ALICE", "Wrong123")[0])
        ok, error = alice.login("alice", "Good1234")
        self.assertFalse(ok)
        self.assertIn("5 minutes", error)
        self.assertTrue(bob.load_team()["ok"])
        self.set_clock(self.now + 300)
        self.assertTrue(alice.login("alice", "Good1234")[0])
        self.assertTrue(alice.logout()["ok"])

    def test_actual_tls_rejection_bad_requests_and_account_throttle(self):
        self.register_and_login()
        alice = self.clients["alice"]
        bob = self.clients["bob"]
        untrusted = self.folder / "other-certs"
        generate_certificate(untrusted)
        with self.assertRaises(ssl.SSLCertVerificationError):
            Client(*alice.address, trusted_certificate=untrusted / "server-cert.pem").ping()
        malformed = {"action": "validate_team", "player_ids": ["\ud800"] + self.teams["alice"][:10],
                     "captain_id": "\ud800"}
        reply = json.loads(alice._exchange((json.dumps(malformed) + "\n").encode("ascii")))
        self.assertFalse(reply["ok"])
        self.assertEqual(alice._exchange(b"{broken\n"), b"ERROR\n")
        bad = alice._team_request("load_team", token=alice._token, user_id=123)
        self.assertFalse(bad["ok"])
        self.assertEqual(bob.ping(), "PONG")
        with ThreadPoolExecutor(max_workers=2) as pool:
            flood = pool.submit(lambda: [alice.load_team() for _ in range(22)])
            other = pool.submit(bob.load_team)
            self.assertTrue(other.result()["ok"])
            denied = flood.result()
        self.assertTrue(any(not row["ok"] and "Too many requests" in row["error"] for row in denied))
        time.sleep(.65)
        self.assertTrue(alice.load_team()["ok"])
        token = bob._token
        self.assertTrue(bob.logout()["ok"])
        self.assertFalse(bob._team_request("load_team", token=token)["ok"])


if __name__ == "__main__":
    unittest.main()
