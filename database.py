import hashlib
import hmac
import json
import re
import secrets
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from time import time

from protocol import LEAGUE_PAGE_SIZE
from email_service import normalize_email


def hash_password(password_bytes, salt):
    return hashlib.pbkdf2_hmac("sha256", password_bytes, salt, 600_000)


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
                    password_hash BLOB NOT NULL,
                    team_name TEXT,
                    email TEXT COLLATE NOCASE,
                    registration_pending INTEGER NOT NULL DEFAULT 0
                )
            """)
            user_columns = {row[1] for row in connection.execute("PRAGMA table_info(users)")}
            for column, definition in (
                ("team_name", "TEXT"), ("email", "TEXT COLLATE NOCASE"),
                ("registration_pending", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if column not in user_columns:
                    connection.execute(f"ALTER TABLE users ADD COLUMN {column} {definition}")
            connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS unique_user_email ON users(email COLLATE NOCASE)")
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
                    player_details TEXT,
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
                CREATE TABLE IF NOT EXISTS scheduled_fixtures (
                    fixture_id TEXT PRIMARY KEY,
                    season TEXT NOT NULL,
                    round_number INTEGER NOT NULL,
                    kickoff REAL,
                    home TEXT NOT NULL,
                    away TEXT NOT NULL,
                    status TEXT NOT NULL,
                    home_score INTEGER,
                    away_score INTEGER
                );
                CREATE TABLE IF NOT EXISTS private_leagues (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    season TEXT NOT NULL,
                    invite_code TEXT NOT NULL UNIQUE,
                    owner_id INTEGER NOT NULL REFERENCES users(id)
                );
                CREATE TABLE IF NOT EXISTS league_members (
                    league_id INTEGER NOT NULL REFERENCES private_leagues(id),
                    user_id INTEGER NOT NULL REFERENCES users(id),
                    PRIMARY KEY (league_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS email_verifications (
                    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                    email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    salt BLOB NOT NULL,
                    code_hash BLOB NOT NULL,
                    sent_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS login_attempts (
                    username TEXT PRIMARY KEY,
                    failures INTEGER NOT NULL,
                    expires_at REAL NOT NULL
                );
            """)
            for table, columns in (
                ("scored_fixtures", {"player_details": "TEXT"}),
                ("scheduled_fixtures", {"home_score": "INTEGER", "away_score": "INTEGER"}),
            ):
                existing = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
                for column, definition in columns.items():
                    if column not in existing:
                        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def create_user(self, username, salt, password_hash):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            result = connection.execute(
                "INSERT INTO users (username, salt, password_hash) VALUES (?, ?, ?) "
                "ON CONFLICT(username) DO NOTHING",
                (username, salt, password_hash),
            )
            return result.rowcount == 1

    def _expire_email_reservations(self, connection, now):
        """Release email reservations after 24 hours without deleting accounts."""
        connection.execute("DELETE FROM email_verifications WHERE sent_at <= ?", (now - 86400,))

    @staticmethod
    def _check_email_available(connection, email, user_id=None):
        if connection.execute("SELECT 1 FROM users WHERE email = ? COLLATE NOCASE", (email,)).fetchone():
            raise ValueError("Email is already registered.")
        reserved = connection.execute("""
            SELECT user_id FROM email_verifications WHERE email = ? COLLATE NOCASE
        """, (email,)).fetchone()
        if reserved is not None and reserved[0] != user_id:
            raise ValueError("Email is already registered or awaiting verification.")

    def register_pending(self, username, email, password_salt, password_hash, code_salt, code_hash, *, now=None):
        email = normalize_email(email)
        now = time() if now is None else now
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            self._expire_email_reservations(connection, now)
            if connection.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
                raise ValueError("Username already exists. Sign in to continue verification if needed.")
            self._check_email_available(connection, email)
            user_id = connection.execute("""
                INSERT INTO users (username, salt, password_hash, registration_pending)
                VALUES (?, ?, ?, 1)
            """, (username, password_salt, password_hash)).lastrowid
            connection.execute("""
                INSERT INTO email_verifications (user_id, email, salt, code_hash, sent_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (user_id, email, code_salt, code_hash, now, now + 600))
            return user_id

    def issue_email_code(self, user_id, code_salt, code_hash, email=None, *, now=None):
        now = time() if now is None else now
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            self._expire_email_reservations(connection, now)
            account = connection.execute("SELECT email FROM users WHERE id = ?", (user_id,)).fetchone()
            if account is None:
                raise ValueError("Account not found.")
            if account[0] is not None:
                raise ValueError("This account already has a verified email.")
            previous = connection.execute("""
                SELECT email, sent_at FROM email_verifications WHERE user_id = ?
            """, (user_id,)).fetchone()
            if previous and now < previous[1] + 60:
                raise ValueError("Wait one minute before requesting another code.")
            if email is None:
                if previous is None:
                    raise ValueError("No email is awaiting verification. Use Link email to request a new code.")
                email = previous[0]
            email = normalize_email(email)
            self._check_email_available(connection, email, user_id)
            connection.execute("""
                INSERT INTO email_verifications (user_id, email, salt, code_hash, sent_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET email = excluded.email, salt = excluded.salt,
                    code_hash = excluded.code_hash, sent_at = excluded.sent_at,
                    expires_at = excluded.expires_at, attempts = 0
            """, (user_id, email, code_salt, code_hash, now, now + 600))
            return email

    def verify_email_code(self, user_id, code, *, now=None):
        now = time() if now is None else now
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            record = connection.execute("""
                SELECT email, salt, code_hash, expires_at, attempts FROM email_verifications WHERE user_id = ?
            """, (user_id,)).fetchone()
            if record is None:
                return "No email is awaiting verification."
            email, salt, digest, expires_at, attempts = record
            if now >= expires_at:
                return "Verification code expired. Request a new code."
            if attempts >= 5:
                return "Too many incorrect codes. Request a new code."
            if not hmac.compare_digest(hash_password(code.encode("ascii"), salt), digest):
                connection.execute("UPDATE email_verifications SET attempts = attempts + 1 WHERE user_id = ?", (user_id,))
                return "Incorrect verification code."
            connection.execute("""
                UPDATE users SET email = ?, registration_pending = 0 WHERE id = ?
            """, (email, user_id))
            connection.execute("DELETE FROM email_verifications WHERE user_id = ?", (user_id,))
            return None

    def account_identity(self, user_id):
        with closing(sqlite3.connect(self.path)) as connection:
            row = connection.execute("""
                SELECT username, registration_pending FROM users WHERE id = ?
            """, (user_id,)).fetchone()
        if row is None:
            raise ValueError("Account not found.")
        return row

    def find_user(self, username):
        with closing(sqlite3.connect(self.path)) as connection:
            return connection.execute(
                "SELECT id, salt, password_hash FROM users WHERE username = ?", (username,)
            ).fetchone()

    def get_team_name(self, user_id):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            row = connection.execute("SELECT team_name FROM users WHERE id = ?", (user_id,)).fetchone()
        return row[0] if row else None

    def set_team_name(self, user_id, name):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 30 or not name.strip().isprintable():
            raise ValueError("Use a team name with 1 to 30 printable characters.")
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("""
                UPDATE users SET team_name = ? WHERE id = ? AND team_name IS NULL
            """, (name.strip(), user_id))
            row = connection.execute("SELECT team_name FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise ValueError("Account not found.")
        return row[0]

    def authenticate_user(self, username, password_bytes, *, now=None):
        """Check credentials and update the account's attempt counter atomically."""
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            current = time() if now is None else now
            connection.execute("DELETE FROM login_attempts WHERE expires_at <= ?", (current,))
            user = connection.execute("""
                SELECT id, salt, password_hash, username FROM users
                WHERE username = ? OR email = ? COLLATE NOCASE
            """, (username, username)).fetchone()
            # Email aliases and usernames share the same account lockout counter.
            username = user[3] if user else username.casefold()
            attempt = connection.execute(
                "SELECT failures FROM login_attempts WHERE username = ?", (username,)
            ).fetchone()
            failures = attempt[0] if attempt else 0
            if failures >= 5:
                return None, True

            salt = user[1] if user else secrets.token_bytes(16)
            candidate = hash_password(password_bytes if password_bytes is not None else b"", salt)
            if user is not None and password_bytes is not None and hmac.compare_digest(candidate, user[2]):
                connection.execute("DELETE FROM login_attempts WHERE username = ?", (username,))
                return user[0], False

            failures += 1
            current = time() if now is None else now
            connection.execute("""
                INSERT INTO login_attempts VALUES (?, ?, ?)
                ON CONFLICT(username) DO UPDATE SET
                    failures = excluded.failures, expires_at = excluded.expires_at
            """, (username, failures, current + 300))
            return None, failures >= 5

    def create_league(self, user_id, name, season):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            for _ in range(5):
                code = secrets.token_hex(6).upper()
                result = connection.execute("""
                    INSERT INTO private_leagues (name, season, invite_code, owner_id)
                    VALUES (?, ?, ?, ?) ON CONFLICT(invite_code) DO NOTHING
                """, (name, season, code, user_id))
                if result.rowcount:
                    connection.execute(
                        "INSERT INTO league_members VALUES (?, ?)", (result.lastrowid, user_id)
                    )
                    return {"name": name, "season": season, "invite_code": code}
            raise ValueError("Could not generate a unique invitation code. Try again.")

    def join_league(self, user_id, code):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            league = connection.execute("""
                SELECT id, name, season FROM private_leagues WHERE invite_code = ?
            """, (code,)).fetchone()
            if league is None:
                raise ValueError("Invalid invitation code.")
            league_id, name, season = league
            connection.execute("""
                INSERT INTO league_members VALUES (?, ?) ON CONFLICT DO NOTHING
            """, (league_id, user_id))
            return {"name": name, "season": season, "invite_code": code}

    def list_leagues(self, user_id, offset=0):
        with closing(sqlite3.connect(self.path)) as connection:
            rows = connection.execute("""
                SELECT name, season, invite_code FROM private_leagues AS league
                JOIN league_members AS member ON league.id = member.league_id
                WHERE member.user_id = ? ORDER BY league.id LIMIT 6 OFFSET ?
            """, (user_id, offset)).fetchall()
        return {
            "leagues": [{"name": name, "season": season, "invite_code": code} for name, season, code in rows[:5]],
            "next_offset": offset + 5 if len(rows) > 5 else None,
        }

    def league_table(self, user_id, code, offset=0, season=None):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN")
            if code is None:
                name = "הליגה הכללית"
                members = connection.execute("SELECT id, username, team_name FROM users WHERE registration_pending = 0").fetchall()
                teams = connection.execute("""
                    SELECT user_id, round_number, player_ids, captain_id
                    FROM round_teams WHERE season = ?
                """, (season,)).fetchall()
            else:
                league = connection.execute("""
                    SELECT league.id, league.name, league.season FROM private_leagues AS league
                    JOIN league_members AS member ON league.id = member.league_id
                    WHERE league.invite_code = ? AND member.user_id = ?
                """, (code, user_id)).fetchone()
                if league is None:
                    raise ValueError("Join this private league before viewing its standings.")
                league_id, name, season = league
                members = connection.execute("""
                    SELECT users.id, users.username, users.team_name FROM league_members AS member
                    JOIN users ON users.id = member.user_id WHERE member.league_id = ?
                """, (league_id,)).fetchall()
                teams = connection.execute("""
                    SELECT team.user_id, team.round_number, team.player_ids, team.captain_id
                    FROM round_teams AS team
                    JOIN league_members AS member ON member.user_id = team.user_id
                    WHERE member.league_id = ? AND team.season = ?
                """, (league_id, season)).fetchall()
            fixtures = connection.execute("""
                SELECT round_number, player_points FROM scored_fixtures WHERE season = ?
            """, (season,)).fetchall()

        round_fixtures = defaultdict(list)
        for round_number, player_points in fixtures:
            round_fixtures[round_number].append(player_points)
        latest_round = max(round_fixtures, default=None)
        round_totals = defaultdict(dict)
        for member_id, round_number, player_ids, captain_id in teams:
            if round_number in round_fixtures:
                points = self._lineup_points(player_ids, captain_id, round_fixtures[round_number])
                round_totals[member_id][round_number] = sum(points.values())
        totals = {member_id: sum(round_totals[member_id].values()) for member_id, _, _ in members}

        standings = []
        viewer = None
        previous_points = None
        rank = 0
        for index, (member_id, username, team_name) in enumerate(
            sorted(members, key=lambda member: (-totals[member[0]], member[1])), start=1
        ):
            points = totals[member_id]
            if points != previous_points:
                rank = index
            played_rounds = round_totals[member_id]
            row = {
                "rank": rank, "username": username, "team_name": team_name or username,
                "points": points, "round_points": played_rounds.get(latest_round),
                "average_points": round(points / len(played_rounds), 2) if played_rounds else None,
                "rounds_counted": len(played_rounds),
            }
            standings.append(row)
            if member_id == user_id:
                viewer = row
            previous_points = points
        return {
            "name": name, "season": season, "standings": standings[offset:offset + LEAGUE_PAGE_SIZE],
            "latest_round": latest_round,
            "next_offset": offset + LEAGUE_PAGE_SIZE if len(standings) > offset + LEAGUE_PAGE_SIZE else None,
            "viewer": viewer, "leader_points": standings[0]["points"] if standings else 0,
        }

    def home_overview(self, user_id, season, now=None):
        now = time() if now is None else now
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN")
            current_team = connection.execute(
                "SELECT player_ids, captain_id FROM user_teams WHERE user_id = ?", (user_id,)
            ).fetchone()
            teams = connection.execute("""
                SELECT round_number, player_ids, captain_id FROM round_teams
                WHERE user_id = ? AND season = ?
            """, (user_id, season)).fetchall()
            fixtures = connection.execute("""
                SELECT round_number, player_points FROM scored_fixtures WHERE season = ?
            """, (season,)).fetchall()
            refresh = connection.execute("SELECT refreshed_at FROM transfer_sync WHERE id = 1").fetchone()
            window = connection.execute("""
                SELECT round_number, lock_at, reopen_at FROM transfer_windows
                WHERE season = ? AND (reopen_at IS NULL OR reopen_at > ?)
                ORDER BY lock_at LIMIT 1
            """, (season, now)).fetchone()
            upcoming = connection.execute("""
                SELECT round_number, kickoff, home, away FROM scheduled_fixtures
                WHERE season = ? AND kickoff >= ? AND status = 'SCHEDULED'
                ORDER BY kickoff LIMIT 3
            """, (season, now)).fetchall()

        round_fixtures = defaultdict(list)
        for round_number, points in fixtures:
            round_fixtures[round_number].append(points)
        latest_round = max(round_fixtures, default=None)
        season_points = 0
        latest_points = None
        top_players = []
        for round_number, player_ids, captain_id in teams:
            if round_number not in round_fixtures:
                continue
            points = self._lineup_points(player_ids, captain_id, round_fixtures[round_number])
            season_points += sum(points.values())
            if round_number == latest_round:
                latest_points = sum(points.values())
                top_players = [
                    {"player_id": player, "points": score}
                    for player, score in sorted(points.items(), key=lambda item: (-item[1], item[0]))[:3]
                ]
        team = {"player_ids": json.loads(current_team[0]), "captain_id": current_team[1]} if current_team else None
        return {
            "team": team,
            "latest_round": latest_round,
            "round_points": latest_points,
            "season_points": season_points,
            "matches_imported": len(round_fixtures.get(latest_round, [])),
            "top_players": top_players,
            "schedule_fresh": refresh is not None and now - refresh[0] <= 1200,
            "next_round": window[0] if window else None,
            "lock_at": window[1] if window else None,
            "transfers_locked": bool(window and window[1] <= now),
            "upcoming": [
                {"round": number, "kickoff": kickoff, "home": home, "away": away}
                for number, kickoff, home, away in upcoming
            ],
        }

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

    def update_transfer_windows(self, season, rounds, now, fixtures=None):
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
            if fixtures is not None:
                connection.execute("DELETE FROM scheduled_fixtures WHERE season = ?", (season,))
                connection.executemany("""
                    INSERT INTO scheduled_fixtures (fixture_id, season, round_number, kickoff, home, away, status,
                                                    home_score, away_score)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(fixture_id) DO UPDATE SET season=excluded.season,
                        round_number=excluded.round_number, kickoff=excluded.kickoff,
                        home=excluded.home, away=excluded.away, status=excluded.status,
                        home_score=excluded.home_score, away_score=excluded.away_score
                """, [row if len(row) == 9 else (*row, None, None) for row in fixtures])
            connection.execute("""
                INSERT INTO transfer_sync VALUES (1, ?)
                ON CONFLICT(id) DO UPDATE SET refreshed_at = excluded.refreshed_at
            """, (now,))

    def record_fixture(self, fixture_id, season, round_number, player_points, player_details=None):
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
                INSERT INTO scored_fixtures (fixture_id, season, round_number, player_points, player_details)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(fixture_id) DO UPDATE SET season = excluded.season,
                    round_number = excluded.round_number, player_points = excluded.player_points,
                    player_details = excluded.player_details
            """, (fixture_id, season, round_number, json.dumps(player_points),
                  json.dumps(player_details) if player_details is not None else None))

    def pending_score_fixtures(self, season):
        """List finished games requiring a scoring import for an existing frozen lineup."""
        with closing(sqlite3.connect(self.path)) as connection:
            return [row[0] for row in connection.execute("""
                SELECT fixture.fixture_id FROM scheduled_fixtures AS fixture
                LEFT JOIN scored_fixtures AS score ON score.fixture_id = fixture.fixture_id
                WHERE fixture.season = ? AND fixture.status = 'FINISHED'
                  AND score.player_details IS NULL
                  AND EXISTS (SELECT 1 FROM round_teams AS team
                              WHERE team.season = fixture.season AND team.round_number = fixture.round_number)
                ORDER BY fixture.round_number DESC, fixture.kickoff
            """, (season,))]

    def round_results(self, user_id, season, round_number=None, now=None):
        now = time() if now is None else now
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("BEGIN")
            rounds = [row[0] for row in connection.execute("""
                SELECT DISTINCT round_number FROM scheduled_fixtures WHERE season = ? ORDER BY round_number
            """, (season,))]
            if round_number is None:
                round_number = connection.execute("""
                    SELECT MAX(round_number) FROM scheduled_fixtures WHERE season = ? AND kickoff <= ?
                """, (season, now)).fetchone()[0] or (rounds[0] if rounds else 1)
            validate_round(season, round_number)
            fixtures = connection.execute("""
                SELECT schedule.fixture_id, schedule.kickoff, schedule.home, schedule.away,
                       schedule.status, schedule.home_score, schedule.away_score,
                       scored.player_points, scored.player_details
                FROM scheduled_fixtures AS schedule
                LEFT JOIN scored_fixtures AS scored ON scored.fixture_id = schedule.fixture_id
                 AND scored.season = schedule.season AND scored.round_number = schedule.round_number
                WHERE schedule.season = ? AND schedule.round_number = ?
                ORDER BY schedule.kickoff IS NULL, schedule.kickoff, schedule.fixture_id
            """, (season, round_number)).fetchall()
            team = connection.execute("""
                SELECT player_ids, captain_id FROM round_teams
                WHERE season = ? AND round_number = ? AND user_id = ?
            """, (season, round_number, user_id)).fetchone()
            frozen = team is not None
            # A future round can preview the current saved squad until it is locked.
            already_locked = connection.execute("""
                SELECT 1 FROM scoring_rounds WHERE season = ? AND round_number = ?
                UNION ALL
                SELECT 1 FROM transfer_windows WHERE season = ? AND round_number = ? AND lock_at <= ?
            """, (season, round_number, season, round_number, now)).fetchone() is not None
            if not frozen and not already_locked and fixtures and all(row[4] == "SCHEDULED" and row[1] is not None
                                                       and row[1] - 86400 > now for row in fixtures):
                team = connection.execute(
                    "SELECT player_ids, captain_id FROM user_teams WHERE user_id = ?", (user_id,)
                ).fetchone()

        player_ids = json.loads(team[0]) if team else []
        captain_id = team[1] if team else None
        player_events = {player: defaultdict(int) for player in player_ids}
        matches = []
        imported_points = []
        details_count = 0
        for fixture_id, kickoff, home, away, status, home_score, away_score, points, details in fixtures:
            active_count = None
            if status == "FINISHED" and frozen:
                if points is not None:
                    imported_points.append(points)
                if details is not None:
                    details_count += 1
                    breakdown = json.loads(details)
                    active_count = 0
                    for player in player_ids:
                        event = breakdown.get(player)
                        if event is None:
                            continue
                        stats = player_events[player]
                        if event.get("appeared", event.get("minutes", 0) > 0):
                            active_count += 1
                            stats["appearances"] += 1
                            stats["minutes"] += event.get("minutes", 0)
                        bonus = event.get("minutes_bonus", 0)
                        if bonus == 1:
                            stats["bonus_60"] += 1
                        elif bonus == 2:
                            stats["bonus_90"] += 1
                        for field in ("goals", "assists", "own_goals", "yellow_cards", "red_cards",
                                      "second_yellow", "hat_trick_bonus", "clean_sheet_bonus"):
                            if event.get(field):
                                stats[field] += event[field]
            matches.append({
                "home": home, "away": away, "kickoff": kickoff, "status": status,
                "score": [home_score, away_score], "active": active_count,
            })
        points = self._lineup_points(team[0], captain_id, imported_points) if frozen and imported_points else {}
        return {
            "round": round_number, "rounds": rounds, "matches": matches,
            "players": [{"id": player, "points": points.get(player), "stats": dict(player_events[player])}
                        for player in player_ids],
            "captain_id": captain_id, "frozen": frozen, "details_count": details_count,
            "total_points": sum(points.values()) if points else None,
        }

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
        points = self._lineup_points(player_ids, captain_id, [row[0] for row in fixtures])
        return {
            "captain_id": captain_id,
            "player_points": points,
            "matches_imported": len(fixtures),
            "total_points": sum(points.values()),
        }

    @staticmethod
    def _lineup_points(player_ids, captain_id, fixtures):
        points = dict.fromkeys(json.loads(player_ids), 0)
        for fixture_points in fixtures:
            match = json.loads(fixture_points)
            for player in points:
                points[player] += match.get(player, 0)
        points[captain_id] *= 2
        return points
