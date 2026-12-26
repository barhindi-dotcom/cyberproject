"""Build season opening prices from recorded fantasy points and appearances."""

import argparse
import json
import sqlite3
from contextlib import closing
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory


BASE_PRICE = {"GK": 4.0, "DEF": 4.5, "MID": 5.0, "FWD": 5.5}
MAX_PRICE = 20.0


def calculate_initial_prices(players, exponent=1.15):
    if not isfinite(exponent) or exponent <= 0:
        raise ValueError("The pricing exponent must be positive and finite.")
    inputs = {}
    for player_id, position, total_points, games_played in players:
        if position not in BASE_PRICE:
            raise ValueError(f"Missing or invalid position for {player_id}.")
        inputs[player_id] = (BASE_PRICE[position], max(0.0, total_points / max(games_played, 3)))
    max_ppg = max((ppg for _, ppg in inputs.values()), default=0)
    denominator = max_ppg or 1.0
    prices = {}
    for player_id, (base, ppg) in inputs.items():
        raw = base + (ppg / denominator) ** exponent * (MAX_PRICE - base)
        prices[player_id] = round(min(MAX_PRICE, max(4.0, raw)) * 2) / 2
    if (max_ppg > 0 and max(prices.values()) != MAX_PRICE) or any(price * 2 % 1 for price in prices.values()):
        raise ValueError("Initial prices failed range or precision validation.")
    return prices


def main():
    from server import Server

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exponent", type=float, default=1.15)
    parser.add_argument("--database", type=Path, default=Path(__file__).with_name("fantasy.sqlite3"))
    parser.add_argument("--write", action="store_true", help="Apply the computed prices to players.json.")
    args = parser.parse_args()
    path = Path(__file__).with_name("players.json")
    catalog = json.loads(path.read_text(encoding="utf-8"))
    with TemporaryDirectory() as folder:
        backup = Path(folder) / "pricing.sqlite3"
        source = args.database.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(source, uri=True)) as original, closing(sqlite3.connect(backup)) as snapshot:
            original.backup(snapshot)
        server = Server(database_path=backup)
        try:
            inputs, missing = season_price_inputs(server, catalog)
        finally:
            server.security_log.close()
    prices = calculate_initial_prices(inputs, args.exponent)
    print(f"{len(prices)} players; {len(set(prices.values()))} prices; range {min(prices.values())}–{max(prices.values())}M.")
    print(f"{missing} recorded appearances without verified points; unverified points excluded.")
    if args.write:
        catalog["initial_price_model"] = "season-ppg-v1"
        for player in catalog["players"]:
            player["price_millions"] = prices[player["player_id"]]
        path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def season_price_inputs(server, catalog):
    inputs = []
    missing = 0
    for player in catalog["players"]:
        player_id = player["player_id"]
        chart = server.player_profile(player_id, queue_refresh=False)["round_chart"]
        games = {game["fixture_id"]: game for row in chart for game in row["games"]}
        played = [game for game in games.values() if game["role"] in ("starter", "substitute", "played")]
        scored = [game["points"] for game in played if game["points"] is not None]
        missing += len(played) - len(scored)
        inputs.append((player_id, player["position"], sum(scored), len(played)))
    return inputs, missing


if __name__ == "__main__":
    main()
