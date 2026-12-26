import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from database import Database
from initial_pricing import calculate_initial_prices
from squad_screen import SquadDraft


class DynamicPricingTests(unittest.TestCase):
    def test_initial_ppg_prices_have_position_floors_and_half_million_steps(self):
        prices = calculate_initial_prices([
            ("leader", "MID", 30, 6), ("limited", "FWD", 5, 1),
            ("negative", "DEF", -3, 2), ("unplayed", "GK", 0, 0),
        ])
        self.assertEqual(prices, {"leader": 20.0, "limited": 9.5, "negative": 4.5, "unplayed": 4.0})
        self.assertEqual(calculate_initial_prices([("zero", "FWD", 0, 0)]), {"zero": 5.5})
        with self.assertRaises(ValueError):
            calculate_initial_prices([("unknown", None, 0, 0)])

    def test_opening_price_rebase_preserves_cash_and_does_not_repeat(self):
        with TemporaryDirectory() as folder:
            db = Database(Path(folder) / "prices.sqlite3")
            old, new = {"p": (9, "club", "MID")}, {"p": (11.5, "club", "MID")}
            db.create_user("owner", b"s", b"h")
            uid = db.find_user("owner")[0]
            db.save_team(uid, ["p"], "p", catalog=old)
            with closing(sqlite3.connect(db.path)) as connection, connection:
                connection.execute("INSERT INTO player_prices VALUES ('p', 92, 1)")
            for _ in range(2):
                db.rebase_opening_prices(new, {"MID": 9}, "season-ppg-v1")
                market = db.market_state(uid, new)
                self.assertEqual((market["cash_units"], market["price_units"]["p"]), (1110, 117))

    def test_nonoverlapping_pairs_and_full_market_value(self):
        with TemporaryDirectory() as folder:
            db = Database(Path(folder) / "prices.sqlite3")
            season = "2026/2027"
            catalog = {"mid": (4, "a", "MID"), "forward": (4, "b", "FWD"),
                       "def": (4, "c", "DEF"), "gk": (4, "d", "GK"),
                       "bad": (4, "e", "MID"), "exact": (4, "f", "MID")}
            db.create_user("owner", b"s", b"h")
            db.create_user("buyer", b"s", b"h")
            owner, buyer = [db.find_user(name)[0] for name in ("owner", "buyer")]
            db.save_team(owner, ["mid"], "mid", catalog=catalog)
            self.assertEqual(db.market_state(owner, catalog)["cash_units"], 1160)
            fixtures = [(f"{number}-{i}", season, number, 100, "Home", "Away", "SCHEDULED", None, None)
                        for number in range(1, 6) for i in range(7)]
            db.update_transfer_windows(season, [], 10, fixtures=fixtures)
            db.update_player_prices(season, catalog)
            for number in range(1, 5):
                db.lock_round(season, number)
                fixtures = [(*row[:6], "FINISHED", 0, 0) if row[2] == number else row for row in fixtures]
                db.update_transfer_windows(season, [], 10, fixtures=fixtures)
                for i in range(7):
                    points = {"mid": 8, "forward": 8, "def": 7, "gk": 7, "bad": -5, "exact": 7} if i == 0 else {}
                    db.record_fixture(f"{number}-{i}", season, number, points)
                db.update_player_prices(season, catalog)
                db.update_player_prices(season, catalog)
                self.assertEqual(db.market_state(owner, catalog)["price_units"].get("mid", 40), 40 + number // 2)
            market = db.market_state(owner, catalog)
            self.assertEqual(market["price_units"], {"mid": 42, "forward": 42, "bad": 38})
            self.assertEqual(market["team_value_units"], 1202)
            self.assertEqual(market["cash_units"], 1160)
            self.assertIsNone(db.save_team(owner, ["exact"], "exact", catalog=catalog))
            self.assertEqual(db.market_state(owner, catalog)["cash_units"], 1162)
            self.assertIsNone(db.save_team(buyer, ["mid"], "mid", catalog=catalog))
            self.assertEqual(db.market_state(buyer, catalog)["cash_units"], 1158)
            self.assertEqual(Database(db.path).market_state(buyer, catalog)["cash_units"], 1158)
            draft = SquadDraft([{"player_id": p, "price_millions": row[0], "club_id": row[1], "position": row[2]}
                                for p, row in catalog.items()])
            draft.apply_market(market)
            draft.add("mid")
            self.assertEqual(draft.available_budget("mid"), 120.2)

    def test_incomplete_round_and_nonconsecutive_qualifying_rounds(self):
        with TemporaryDirectory() as folder:
            db = Database(Path(folder) / "prices.sqlite3")
            season = "2026/2027"
            catalog = {"mid": (4, "a", "MID")}
            db.create_user("owner", b"s", b"h")
            uid = db.find_user("owner")[0]
            db.save_team(uid, ["mid"], "mid")
            fixtures = [(f"{number}-{i}", season, number, 100, "Home", "Away",
                         "FINISHED" if number == 1 else "SCHEDULED", 0, 0)
                        for number in range(1, 6) for i in range(7)]
            db.update_transfer_windows(season, [], 10, fixtures=fixtures)
            db.update_player_prices(season, catalog)
            for number, points in ((2, 8), (3, 7), (4, 8), (5, 8)):
                db.lock_round(season, number)
                fixtures = [(*row[:6], "FINISHED", 0, 0) if row[2] == number else row for row in fixtures]
                db.update_transfer_windows(season, [], 10, fixtures=fixtures)
                for i in range(6):
                    db.record_fixture(f"{number}-{i}", season, number, {"mid": points} if i == 0 else {})
                db.update_player_prices(season, catalog)
                self.assertEqual(db.market_state(uid, catalog)["team_value_units"], 1200 if number <= 4 else 1201)
                db.record_fixture(f"{number}-6", season, number, {})
                db.update_player_prices(season, catalog)
            self.assertEqual(db.market_state(uid, catalog)["team_value_units"], 1201)
            db.record_fixture("5-0", season, 5, {"mid": -5})
            db.update_player_prices(season, catalog)
            self.assertEqual(db.market_state(uid, catalog)["team_value_units"], 1201)

    def test_price_window_boundary_and_used_rounds_in_each_direction(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "prices.sqlite3"
            db = Database(path)
            season = "2026/2027"
            catalog = {"keeper": (8, "a", "GK"), "expired": (8, "b", "DEF")}
            fixtures = [(f"{number}-{i}", season, number, 100, "Home", "Away", "SCHEDULED", None, None)
                        for number in range(1, 12) for i in range(7)]
            db.update_transfer_windows(season, [], 10, fixtures=fixtures)
            db.update_player_prices(season, catalog)
            # Rounds 1 and 5 qualify together. Round 5 then cannot be reused.
            # The negative pair (4, 8) is independent from the positive pair.
            keeper_scores = {1: 8, 4: -5, 5: 8, 6: 8, 8: -5, 9: -6, 10: 8}
            for number in range(1, 12):
                db.lock_round(season, number)
                fixtures = [(*row[:6], "FINISHED", 0, 0) if row[2] == number else row for row in fixtures]
                db.update_transfer_windows(season, [], 10, fixtures=fixtures)
                for i in range(7):
                    points = {"keeper": keeper_scores.get(number, 0), "expired": 8 if number in (1, 6) else 7}
                    db.record_fixture(f"{number}-{i}", season, number, points if i == 0 else {})
                db = Database(path)
                db.update_player_prices(season, catalog)
                prices = db.market_state(None, catalog)["price_units"]
                self.assertNotIn("expired", prices)
                self.assertEqual(prices.get("keeper", 80), 81 if 5 <= number < 8 or number >= 10 else 80)

    def test_insufficient_cash_is_atomic(self):
        with TemporaryDirectory() as folder:
            db = Database(Path(folder) / "prices.sqlite3")
            catalog = {f"p{i}": (20, str(i), "MID") for i in range(7)}
            db.create_user("owner", b"s", b"h")
            uid = db.find_user("owner")[0]
            roster = list(catalog)[:6]
            self.assertIsNone(db.save_team(uid, roster, roster[0], catalog=catalog))
            self.assertIsNotNone(db.save_team(uid, list(catalog), roster[0], catalog=catalog))
            self.assertEqual(db.load_team(uid)["player_ids"], roster)
            self.assertEqual(db.market_state(uid, catalog)["cash_units"], 0)
