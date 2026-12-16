import json
import sqlite3
from contextlib import closing
from pathlib import Path


class Database:
    """Store the local demo's single lineup."""

    def __init__(self, path=None):
        self.path = Path(__file__).with_name("fantasy.sqlite3") if path is None else path
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS demo_team (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    player_ids TEXT NOT NULL,
                    captain_id TEXT NOT NULL
                )
            """)

    def save_team(self, player_ids, captain_id):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("""
                INSERT INTO demo_team (id, player_ids, captain_id)
                VALUES (1, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    player_ids = excluded.player_ids,
                    captain_id = excluded.captain_id
            """, (json.dumps(player_ids), captain_id))

    def load_team(self):
        with closing(sqlite3.connect(self.path)) as connection:
            row = connection.execute(
                "SELECT player_ids, captain_id FROM demo_team WHERE id = 1"
            ).fetchone()
        if row is None:
            return None
        return {"player_ids": json.loads(row[0]), "captain_id": row[1]}
