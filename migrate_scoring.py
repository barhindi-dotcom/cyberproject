"""Recalculate stored season points and optionally reset current squads."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from season_scoring import SeasonScoring


def migrate(path, *, reset_teams=False):
    scoring = SeasonScoring()
    counts = {}
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        for table, key, field, join, condition, arg in (
            ("scored_fixtures", "fixture_id", "player_details", "", "t.season=?", scoring.season),
            ("profile_fixture_scores", "fixture_id", "details",
             "JOIN scheduled_fixtures f ON f.fixture_id=t.fixture_id", "f.season=?", scoring.season),
            ("goal_historical_match_statistics", "goal_fixture_id", "player_details", "", "t.season_id=?", scoring.season_id),
        ):
            rows = connection.execute(f"""
                SELECT t.{key}, t.{field} FROM {table} t {join} WHERE {condition} AND t.{field} IS NOT NULL
            """, (arg,)).fetchall()
            for fixture, payload in rows:
                original = json.loads(payload)
                rescored = scoring.apply(connection, fixture, original)
                merged = json.dumps(rescored)
                if table == "scored_fixtures":
                    points = json.loads(connection.execute(
                        "SELECT player_points FROM scored_fixtures WHERE fixture_id=?", (fixture,)
                    ).fetchone()[0])
                    for player in original.keys() - rescored.keys():
                        points.pop(player, None)
                    points.update({player: row["total_points"] for player, row in rescored.items() if "total_points" in row})
                    connection.execute("UPDATE scored_fixtures SET player_points=?, player_details=? WHERE fixture_id=?",
                                       (json.dumps(points), merged, fixture))
                elif table == "goal_historical_match_statistics":
                    connection.execute("UPDATE goal_historical_match_statistics SET player_details=? WHERE season_id=? AND goal_fixture_id=?",
                                       (merged, scoring.season_id, fixture))
                else:
                    connection.execute("UPDATE profile_fixture_scores SET details=? WHERE fixture_id=?", (merged, fixture))
            counts[table] = len(rows)
        if reset_teams:
            counts["current_squads_removed"] = connection.execute("DELETE FROM user_teams").rowcount
            connection.execute("DELETE FROM team_wallets")
            connection.execute("DELETE FROM player_prices")
            connection.execute("DELETE FROM priced_rounds WHERE season=?", (scoring.season,))
            connection.execute("DELETE FROM pricing_start WHERE season=?", (scoring.season,))
            for table in ("pricing_window_start", "price_adjustments"):
                if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    connection.execute(f"DELETE FROM {table} WHERE season=?", (scoring.season,))
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("--reset-current-teams", action="store_true")
    args = parser.parse_args()
    if not args.database.is_file() or args.backup.exists():
        parser.error("Use an existing database and a new backup path.")
    with closing(sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)) as source:
        with closing(sqlite3.connect(args.backup)) as backup:
            source.backup(backup)
    print(migrate(args.database, reset_teams=args.reset_current_teams))


if __name__ == "__main__":
    main()
