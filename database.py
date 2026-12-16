import json
import sqlite3
from contextlib import closing
from pathlib import Path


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
