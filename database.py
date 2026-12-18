import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from time import time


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
                CREATE TABLE IF NOT EXISTS transfer_windows (
                    season TEXT NOT NULL,
                    round_number INTEGER NOT NULL,
                    lock_at REAL NOT NULL,
                    reopen_at REAL,
                    PRIMARY KEY (season, round_number)
                );
                CREATE TABLE IF NOT EXISTS transfer_sync (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    refreshed_at REAL NOT NULL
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

    def save_team(self, user_id, player_ids, captain_id, *, enforce_window=False, now=None):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            if enforce_window:
                current_time = time() if now is None else now
                self._lock_due_rounds(connection, current_time)
                refreshed = connection.execute("SELECT refreshed_at FROM transfer_sync WHERE id = 1").fetchone()
                if refreshed is None or current_time - refreshed[0] > 1200:
                    return "Transfer schedule is unavailable. Try again after synchronization."
                if connection.execute("""
                    SELECT 1 FROM transfer_windows WHERE lock_at <= ?
                    AND (reopen_at IS NULL OR reopen_at > ?)
                """, (current_time, current_time)).fetchone():
                    return "Transfers are closed until two hours after all matches in the round finish."
            connection.execute("""
                INSERT INTO user_teams (user_id, player_ids, captain_id)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    player_ids = excluded.player_ids,
                    captain_id = excluded.captain_id
            """, (user_id, json.dumps(player_ids), captain_id))
        return None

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
            return self._lock_round(connection, season, round_number)

    def _lock_round(self, connection, season, round_number):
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

    def _lock_due_rounds(self, connection, now):
        rounds = connection.execute("""
            SELECT season, round_number FROM transfer_windows
            WHERE lock_at <= ? AND (reopen_at IS NULL OR reopen_at > ?)
        """, (now, now)).fetchall()
        for season, round_number in rounds:
            self._lock_round(connection, season, round_number)

    def advance_transfer_windows(self, now):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            self._lock_due_rounds(connection, now)

    def update_transfer_windows(self, season, rounds, now):
        """Atomically refresh deadlines and freeze any due round."""
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            self._lock_due_rounds(connection, now)
            for number, deadline, complete, reported_finish in rounds:
                existing = connection.execute("""
                    SELECT lock_at, reopen_at FROM transfer_windows
                    WHERE season = ? AND round_number = ?
                """, (season, number)).fetchone()
                reopen_at = None
                if existing:
                    old_deadline, old_reopen = existing
                    if old_deadline <= now:
                        deadline = old_deadline
                    if complete:
                        reopen_at = old_reopen if old_reopen is not None else now + 7200
                elif complete:
                    # On initial synchronization, old completed rounds must not
                    # receive a new historical lineup.
                    reopen_at = (reported_finish if reported_finish is not None else now) + 7200
                connection.execute("""
                    INSERT INTO transfer_windows VALUES (?, ?, ?, ?)
                    ON CONFLICT(season, round_number) DO UPDATE SET
                        lock_at = excluded.lock_at, reopen_at = excluded.reopen_at
                """, (season, number, deadline, reopen_at))
            self._lock_due_rounds(connection, now)
            connection.execute("""
                INSERT INTO transfer_sync VALUES (1, ?)
                ON CONFLICT(id) DO UPDATE SET refreshed_at = excluded.refreshed_at
            """, (now,))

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
