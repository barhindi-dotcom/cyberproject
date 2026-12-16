import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path


def validate_round(season, round_number):
    if not isinstance(season, str) or not re.fullmatch(r"\d{4}/\d{4}", season):
        raise ValueError("Use a season in YYYY/YYYY format.")
    if int(season[:4]) + 1 != int(season[5:]):
        raise ValueError("The season must span consecutive years.")
    if type(round_number) is not int or round_number < 1:
        raise ValueError("The round number must be a positive integer.")
    if round_number > 999:
        raise ValueError("The round number must be at most 999.")


class Database:
    """Store accounts and their lineups."""

    def __init__(self, path=None):
        self.path = Path(__file__).with_name("fantasy.sqlite3") if path is None else path
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE,
                    salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS user_teams (
                    user_id INTEGER PRIMARY KEY REFERENCES users(id),
                    player_ids TEXT NOT NULL,
                    captain_id TEXT NOT NULL
                )
            """)
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS scoring_rounds (
                    season TEXT NOT NULL,
                    round_number INTEGER NOT NULL,
                    PRIMARY KEY (season, round_number)
                );
                CREATE TABLE IF NOT EXISTS round_teams (
                    season TEXT NOT NULL,
                    round_number INTEGER NOT NULL,
                    user_id INTEGER NOT NULL REFERENCES users(id),
                    player_ids TEXT NOT NULL,
                    captain_id TEXT NOT NULL,
                    PRIMARY KEY (season, round_number, user_id),
                    FOREIGN KEY (season, round_number) REFERENCES scoring_rounds(season, round_number)
                );
                CREATE TABLE IF NOT EXISTS scored_fixtures (
                    fixture_id TEXT PRIMARY KEY,
                    season TEXT NOT NULL,
                    round_number INTEGER NOT NULL,
                    player_points TEXT NOT NULL,
                    FOREIGN KEY (season, round_number) REFERENCES scoring_rounds(season, round_number)
                );
            """)

    def create_user(self, username, salt, password_hash):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            result = connection.execute(
                "INSERT INTO users (username, salt, password_hash) VALUES (?, ?, ?) "
                "ON CONFLICT(username) DO NOTHING",
                (username, salt, password_hash),
            )
            return result.rowcount == 1

    def find_user(self, username):
        with closing(sqlite3.connect(self.path)) as connection:
            return connection.execute(
                "SELECT id, salt, password_hash FROM users WHERE username = ?", (username,)
            ).fetchone()

    def save_team(self, user_id, player_ids, captain_id):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("""
                INSERT INTO user_teams (user_id, player_ids, captain_id)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    player_ids = excluded.player_ids,
                    captain_id = excluded.captain_id
            """, (user_id, json.dumps(player_ids), captain_id))

    def load_team(self, user_id):
        with closing(sqlite3.connect(self.path)) as connection:
            row = connection.execute(
                "SELECT player_ids, captain_id FROM user_teams WHERE user_id = ?", (user_id,)
            ).fetchone()
        if row is None:
            return None
        return {"player_ids": json.loads(row[0]), "captain_id": row[1]}

    def lock_round(self, season, round_number):
        """Freeze all current lineups once for this round."""
        validate_round(season, round_number)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            result = connection.execute(
                "INSERT INTO scoring_rounds VALUES (?, ?) ON CONFLICT DO NOTHING",
                (season, round_number),
            )
            if result.rowcount == 0:
                return None
            result = connection.execute("""
                INSERT INTO round_teams (season, round_number, user_id, player_ids, captain_id)
                SELECT ?, ?, user_id, player_ids, captain_id FROM user_teams
            """, (season, round_number))
            return result.rowcount

    def record_fixture(self, fixture_id, season, round_number, player_points):
        validate_round(season, round_number)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute(
                "SELECT 1 FROM scoring_rounds WHERE season = ? AND round_number = ?",
                (season, round_number),
            ).fetchone() is None:
                raise ValueError("Lock the round before importing its matches.")
            connection.execute("""
                INSERT INTO scored_fixtures (fixture_id, season, round_number, player_points)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(fixture_id) DO UPDATE SET season = excluded.season,
                    round_number = excluded.round_number, player_points = excluded.player_points
            """, (fixture_id, season, round_number, json.dumps(player_points)))

    def round_score(self, user_id, season, round_number):
        validate_round(season, round_number)
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("BEGIN")
            team = connection.execute("""
                SELECT player_ids, captain_id FROM round_teams
                WHERE season = ? AND round_number = ? AND user_id = ?
            """, (season, round_number, user_id)).fetchone()
            if team is None:
                return None
            fixtures = connection.execute("""
                SELECT player_points FROM scored_fixtures
                WHERE season = ? AND round_number = ?
            """, (season, round_number)).fetchall()

        player_ids, captain_id = team
        points = dict.fromkeys(json.loads(player_ids), 0)
        for (fixture_points,) in fixtures:
            match = json.loads(fixture_points)
            for player in points:
                points[player] += match.get(player, 0)
        points[captain_id] *= 2
        return {
            "captain_id": captain_id,
            "player_points": points,
            "matches_imported": len(fixtures),
            "total_points": sum(points.values()),
        }
