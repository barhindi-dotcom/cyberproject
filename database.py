import hashlib
import hmac
import json
import re
import secrets
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from time import time
from unicodedata import normalize

from protocol import LEAGUE_PAGE_SIZE
from fantasy_team import FantasyTeam
from match_minutes import minutes_bonus
from scoring_rules import POINT_REASONS, match_point_items
from player_identity import normalize_name, verified_lineup_pairs
from scout_chat import ACCOUNT_DAILY_LIMIT_MESSAGE, SHARED_DAILY_LIMIT_MESSAGE

PRIVATE_LEAGUE_LIMIT = 10
LEAGUE_COOLDOWN = 86400
GEMINI_SHARED_CHAT_LIMIT = 440
API_SETTINGS = {
    "gemini_daily": (20, 0, GEMINI_SHARED_CHAT_LIMIT),
    "gemini_interval": (15, 0, 86400),
    "sports_match_reserve": (25, 0, 100),
    "sports_no_match_reserve": (0, 0, 100),
}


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
        self.scoring = None
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE,
                    salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL,
                    team_name TEXT,
                    email TEXT COLLATE NOCASE,
                    registration_pending INTEGER NOT NULL DEFAULT 0,
                    google_sub TEXT,
                    password_enabled INTEGER NOT NULL DEFAULT 1,
                    role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin'))
                )
            """)
            user_columns = {row[1] for row in connection.execute("PRAGMA table_info(users)")}
            for column, definition in (
                ("team_name", "TEXT"), ("email", "TEXT COLLATE NOCASE"),
                ("registration_pending", "INTEGER NOT NULL DEFAULT 0"),
                ("google_sub", "TEXT"), ("password_enabled", "INTEGER NOT NULL DEFAULT 1"),
                ("role", "TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin'))"),
                ("deleted_at", "REAL"),
            ):
                if column not in user_columns:
                    connection.execute(f"ALTER TABLE users ADD COLUMN {column} {definition}")
            connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS unique_user_email ON users(email COLLATE NOCASE)")
            connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS unique_google_sub ON users(google_sub)")
            # Previous email-code registrations now use the regular password flow.
            connection.execute("UPDATE users SET registration_pending = 0 WHERE registration_pending = 1")
            connection.execute("""
                CREATE TABLE IF NOT EXISTS user_teams (
                    user_id INTEGER PRIMARY KEY REFERENCES users(id),
                    player_ids TEXT NOT NULL,
                    captain_id TEXT NOT NULL
                )
            """)
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS pricing_start (
                    season TEXT PRIMARY KEY, first_round INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS priced_rounds (
                    season TEXT NOT NULL, round_number INTEGER NOT NULL,
                    PRIMARY KEY (season, round_number)
                );
                CREATE TABLE IF NOT EXISTS player_prices (
                    player_id TEXT PRIMARY KEY, price_units INTEGER NOT NULL,
                    streak INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS team_wallets (
                    user_id INTEGER PRIMARY KEY REFERENCES users(id), cash_units INTEGER NOT NULL
                );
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
                CREATE TABLE IF NOT EXISTS transfer_window_overrides (
                    season TEXT NOT NULL, round_number INTEGER NOT NULL,
                    mode TEXT NOT NULL CHECK (mode IN ('open', 'closed')), changed_at REAL NOT NULL,
                    PRIMARY KEY (season, round_number)
                );
                CREATE VIEW IF NOT EXISTS effective_transfer_windows AS
                    SELECT w.* FROM transfer_windows w
                    WHERE NOT EXISTS (
                        SELECT 1 FROM transfer_window_overrides o
                        WHERE o.season=w.season AND o.round_number=w.round_number
                    )
                    UNION ALL
                    SELECT season, round_number, changed_at, NULL
                    FROM transfer_window_overrides WHERE mode='closed';
                CREATE TABLE IF NOT EXISTS admin_player_positions (
                    season TEXT NOT NULL, player_id TEXT NOT NULL, effective_at REAL NOT NULL,
                    position TEXT NOT NULL CHECK (position IN ('GK','DEF','MID','FWD')),
                    PRIMARY KEY (season, player_id, effective_at)
                );
                CREATE TABLE IF NOT EXISTS player_broadcasts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, message TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS player_broadcast_recipients (
                    broadcast_id INTEGER NOT NULL REFERENCES player_broadcasts(id) ON DELETE CASCADE,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    PRIMARY KEY (user_id, broadcast_id)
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
                CREATE TABLE IF NOT EXISTS recommendation_fixture_updates (
                    fixture_id TEXT PRIMARY KEY
                );
                CREATE TABLE IF NOT EXISTS verified_league_standings (
                    season TEXT PRIMARY KEY, standings TEXT NOT NULL, verified_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS recommendation_player_queue (
                    season TEXT NOT NULL, player_id TEXT NOT NULL,
                    PRIMARY KEY (season, player_id)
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
                CREATE TABLE IF NOT EXISTS league_renames (
                    league_id INTEGER PRIMARY KEY REFERENCES private_leagues(id) ON DELETE CASCADE,
                    renamed_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS league_removals (
                    league_id INTEGER NOT NULL REFERENCES private_leagues(id) ON DELETE CASCADE,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    removed_at REAL NOT NULL,
                    reason TEXT NOT NULL,
                    PRIMARY KEY (league_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS league_manager_overrides (
                    league_id INTEGER NOT NULL REFERENCES private_leagues(id) ON DELETE CASCADE,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    is_manager INTEGER NOT NULL CHECK (is_manager IN (0, 1)),
                    PRIMARY KEY (league_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS league_removal_notices (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    league_name TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    rejoin_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS login_attempts (
                    username TEXT PRIMARY KEY,
                    failures INTEGER NOT NULL,
                    expires_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS player_season_statistics (
                    season_id INTEGER NOT NULL,
                    player_id INTEGER NOT NULL,
                    statistics TEXT NOT NULL,
                    refreshed_at REAL NOT NULL,
                    PRIMARY KEY (season_id, player_id)
                );
                CREATE TABLE IF NOT EXISTS player_match_statistics (
                    season_id INTEGER NOT NULL,
                    match_id INTEGER NOT NULL,
                    player_id INTEGER NOT NULL,
                    statistics TEXT NOT NULL,
                    refreshed_at REAL NOT NULL,
                    PRIMARY KEY (season_id, match_id, player_id)
                );
                CREATE INDEX IF NOT EXISTS player_match_statistics_history
                    ON player_match_statistics (season_id, player_id, match_id);
                CREATE TABLE IF NOT EXISTS sports_fixture_fallback (
                    fixture_id TEXT PRIMARY KEY,
                    sports_match_id INTEGER NOT NULL,
                    lineups TEXT NOT NULL,
                    incidents TEXT NOT NULL,
                    refreshed_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sports_statistics_jobs (
                    season_id INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    target_id INTEGER NOT NULL,
                    due_at REAL NOT NULL,
                    completed_at REAL,
                    priority INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (season_id, kind, target_id)
                );
                CREATE TABLE IF NOT EXISTS sports_statistics_budget (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    utc_day TEXT NOT NULL,
                    requests INTEGER NOT NULL,
                    next_request_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS provider_settings (
                    name TEXT PRIMARY KEY, value INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS api_provider_status (
                    provider TEXT PRIMARY KEY, state TEXT NOT NULL, observed_at REAL NOT NULL,
                    checked_at REAL, remaining INTEGER, daily_limit INTEGER, reset_at REAL, quota_at REAL
                );
                CREATE TABLE IF NOT EXISTS api_provider_errors (
                    id INTEGER PRIMARY KEY, provider TEXT NOT NULL, operation TEXT NOT NULL,
                    occurred_at REAL NOT NULL, status_code INTEGER
                );
                CREATE TABLE IF NOT EXISTS scout_chat_daily_usage (
                    day TEXT NOT NULL, user_id INTEGER NOT NULL, attempts INTEGER NOT NULL,
                    last_attempt_at REAL NOT NULL, PRIMARY KEY (day, user_id)
                );
                CREATE TABLE IF NOT EXISTS sports_statistics_schedule_marker (
                    season_id INTEGER PRIMARY KEY,
                    finished_count INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sports_finished_matches (
                    season_id INTEGER NOT NULL,
                    match_id INTEGER NOT NULL,
                    round_number INTEGER,
                    kickoff REAL,
                    PRIMARY KEY (season_id, match_id)
                );
                CREATE TABLE IF NOT EXISTS goal_historical_match_statistics (
                    season_id INTEGER NOT NULL,
                    match_id INTEGER NOT NULL,
                    goal_fixture_id TEXT NOT NULL,
                    player_details TEXT NOT NULL,
                    refreshed_at REAL NOT NULL,
                    PRIMARY KEY (season_id, match_id)
                );
                CREATE TABLE IF NOT EXISTS fixture_discipline (
                    season TEXT NOT NULL,
                    fixture_id TEXT NOT NULL,
                    cards TEXT NOT NULL,
                    source TEXT NOT NULL,
                    refreshed_at REAL NOT NULL,
                    PRIMARY KEY (season, fixture_id)
                );
                CREATE TABLE IF NOT EXISTS season_catalog_players (
                    season TEXT NOT NULL, player_id TEXT NOT NULL, metadata TEXT NOT NULL,
                    sports_id INTEGER, PRIMARY KEY(season, player_id), UNIQUE(season, sports_id)
                );
                CREATE TABLE IF NOT EXISTS catalog_lineups (
                    season TEXT NOT NULL, fixture_id TEXT NOT NULL, status TEXT NOT NULL,
                    lineup TEXT NOT NULL, checked_at REAL NOT NULL, PRIMARY KEY(season, fixture_id)
                );
                CREATE TABLE IF NOT EXISTS catalog_appearances (
                    season TEXT NOT NULL, fixture_id TEXT NOT NULL, player_id TEXT NOT NULL,
                    started INTEGER NOT NULL, PRIMARY KEY(season, fixture_id, player_id)
                );
                CREATE TABLE IF NOT EXISTS catalog_sports_lineups (
                    season_id INTEGER NOT NULL, match_id INTEGER NOT NULL, lineup TEXT NOT NULL,
                    PRIMARY KEY(season_id, match_id)
                );
                CREATE TABLE IF NOT EXISTS profile_fixture_scores (
                    fixture_id TEXT PRIMARY KEY, details TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS fixture_score_reviews (
                    fixture_id TEXT NOT NULL, scope TEXT NOT NULL, checked_at REAL NOT NULL,
                    PRIMARY KEY (fixture_id, scope)
                );
                CREATE TABLE IF NOT EXISTS fixture_score_changes (
                    id INTEGER PRIMARY KEY, fixture_id TEXT NOT NULL, scope TEXT NOT NULL,
                    changed_at REAL NOT NULL, changes TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pending_score_verification (
                    fixture_id TEXT NOT NULL, player_id TEXT NOT NULL, due_at REAL NOT NULL,
                    PRIMARY KEY(fixture_id, player_id)
                );
                CREATE TABLE IF NOT EXISTS reverified_goal_lineups (
                    fixture_id TEXT PRIMARY KEY, lineup TEXT NOT NULL
                );
            """)
            for table, columns in (
                ("scored_fixtures", {"player_details": "TEXT"}),
                ("scheduled_fixtures", {"home_score": "INTEGER", "away_score": "INTEGER"}),
                ("sports_statistics_jobs", {"priority": "INTEGER NOT NULL DEFAULT 0"}),
                ("sports_finished_matches", {"home_team_id": "INTEGER", "away_team_id": "INTEGER"}),
            ):
                existing = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
                for column, definition in columns.items():
                    if column not in existing:
                        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def save_player_season_statistics(self, season_id, player_id, statistics):
        if not isinstance(statistics, dict) or not statistics:
            raise ValueError("Missing player statistics.")
        payload = json.dumps(statistics, allow_nan=False)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("""
                INSERT INTO player_season_statistics VALUES (?, ?, ?, ?)
                ON CONFLICT(season_id, player_id) DO UPDATE SET
                    statistics = excluded.statistics, refreshed_at = excluded.refreshed_at
            """, (season_id, player_id, payload, time()))

    def enqueue_statistics_jobs(self, season_id, kind, target_ids, due_at):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.executemany("""
                INSERT INTO sports_statistics_jobs (season_id, kind, target_id, due_at)
                VALUES (?, ?, ?, ?) ON CONFLICT(season_id, kind, target_id) DO NOTHING
            """, [(season_id, kind, target_id, due_at) for target_id in target_ids])

    def discover_statistics_matches(self, season_id, matches, now):
        rows = [(season_id, row["id"], row.get("roundInfo", {}).get("round"), row.get("startTimestamp"),
                 row.get("homeTeam", {}).get("id"), row.get("awayTeam", {}).get("id"))
                for row in matches]
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.executemany("""
                INSERT INTO sports_finished_matches (season_id, match_id, round_number, kickoff, home_team_id, away_team_id) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(season_id, match_id) DO UPDATE SET
                    round_number=COALESCE(excluded.round_number, round_number),
                    kickoff=COALESCE(excluded.kickoff, kickoff),
                    home_team_id=COALESCE(excluded.home_team_id, home_team_id),
                    away_team_id=COALESCE(excluded.away_team_id, away_team_id)
            """, rows)
            connection.executemany("""
                INSERT INTO sports_statistics_jobs (season_id, kind, target_id, due_at)
                VALUES (?, 'match', ?, ?) ON CONFLICT(season_id, kind, target_id) DO NOTHING
            """, [(season_id, row[1], now) for row in rows])

    def signal_finished_statistics_matches(self, season_id, season, now):
        """Schedule discovery when the GOAL fixture schedule gains a finished match."""
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            count = connection.execute("SELECT COUNT(*) FROM scheduled_fixtures WHERE season=? AND status='FINISHED'",
                                       (season,)).fetchone()[0]
            previous = connection.execute("SELECT finished_count FROM sports_statistics_schedule_marker WHERE season_id=?",
                                          (season_id,)).fetchone()
            if previous is not None and previous[0] == count:
                return
            connection.execute("""
                INSERT INTO sports_statistics_schedule_marker VALUES (?, ?)
                ON CONFLICT(season_id) DO UPDATE SET finished_count=excluded.finished_count
            """, (season_id, count))
            connection.execute("""
                UPDATE sports_statistics_jobs SET due_at=MIN(due_at, ?)
                WHERE season_id=? AND kind='discovery' AND target_id=0
            """, (now, season_id))

    def has_fixture_on_quota_day(self, season, now):
        """Check the league schedule for the provider's UTC quota day."""
        day_start = int(now // 86400) * 86400
        with closing(sqlite3.connect(self.path)) as connection:
            return connection.execute("""
                SELECT 1 FROM scheduled_fixtures
                WHERE season=? AND kickoff>=? AND kickoff<?
                  AND status NOT IN ('POSTPONED', 'CANCELLED', 'CANCELED')
                LIMIT 1
            """, (season, day_start, day_start + 86400)).fetchone() is not None

    @staticmethod
    def _api_settings(connection):
        settings = {key: limits[0] for key, limits in API_SETTINGS.items()}
        settings.update(connection.execute("SELECT name, value FROM provider_settings"))
        return settings

    def api_settings(self):
        with closing(sqlite3.connect(self.path)) as connection:
            return self._api_settings(connection)

    def save_api_settings(self, settings):
        if set(settings) != set(API_SETTINGS):
            raise ValueError("הגדרות המכסה אינן שלמות.")
        for key, (_, low, high) in API_SETTINGS.items():
            value = settings[key]
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"ערך הגדרה לא תקין. הטווח המותר הוא {low} עד {high}.")
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.executemany("""
                INSERT INTO provider_settings VALUES (?, ?)
                ON CONFLICT(name) DO UPDATE SET value=excluded.value
            """, settings.items())

    def sports_request_reserve(self, season, now):
        key = "sports_match_reserve" if self.has_fixture_on_quota_day(season, now) else "sports_no_match_reserve"
        return self.api_settings()[key]

    def record_api_result(self, provider, operation, state, status_code, quota=None):
        now = time()
        remaining, limit, reset = quota or (None, None, None)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("""
                INSERT INTO api_provider_status VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(provider) DO UPDATE SET state=excluded.state, observed_at=excluded.observed_at,
                    checked_at=COALESCE(excluded.checked_at, api_provider_status.checked_at),
                    remaining=COALESCE(excluded.remaining, api_provider_status.remaining),
                    daily_limit=COALESCE(excluded.daily_limit, api_provider_status.daily_limit),
                    reset_at=CASE WHEN excluded.quota_at IS NULL THEN api_provider_status.reset_at ELSE excluded.reset_at END,
                    quota_at=COALESCE(excluded.quota_at, api_provider_status.quota_at)
            """, (provider, state, now, now if operation == "check" else None,
                  remaining, limit, reset, now if quota else None))
            if state in ("limited", "failed"):
                connection.execute("""
                    INSERT INTO api_provider_errors (provider, operation, occurred_at, status_code) VALUES (?, ?, ?, ?)
                """, (provider, operation, now, status_code))
                connection.execute("""
                    DELETE FROM api_provider_errors WHERE id IN (
                        SELECT id FROM api_provider_errors ORDER BY id DESC LIMIT -1 OFFSET 200
                    )
                """)

    def api_overview(self, season, now=None):
        now = time() if now is None else now
        day = datetime.fromtimestamp(now).date().isoformat()
        with closing(sqlite3.connect(self.path)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN")
            states = {row["provider"]: dict(row) for row in connection.execute("SELECT * FROM api_provider_status")}
            errors = [dict(row) for row in connection.execute("""
                SELECT provider, operation, occurred_at, status_code FROM api_provider_errors ORDER BY id DESC LIMIT 40
            """)]
            usage = connection.execute(
                "SELECT COALESCE(SUM(attempts), 0) FROM scout_chat_daily_usage WHERE day=?", (day,)
            ).fetchone()[0]
            settings = self._api_settings(connection)
        return {"settings": settings, "providers": states, "errors": errors,
                "gemini_local_remaining": max(0, GEMINI_SHARED_CHAT_LIMIT - usage),
                "sports_active_reserve": settings["sports_match_reserve" if self.has_fixture_on_quota_day(season, now)
                                                  else "sports_no_match_reserve"]}

    def claim_statistics_job(self, season_id, now, daily_limit=75):
        """Reserve a request and a job in one transaction, including across restarts."""
        day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            budget = connection.execute("SELECT utc_day, requests, next_request_at FROM sports_statistics_budget WHERE id=1").fetchone()
            requests = budget[1] if budget and budget[0] == day else 0
            if requests >= daily_limit or (budget and budget[2] > now):
                return None
            job = connection.execute("""
                SELECT job.kind, job.target_id FROM sports_statistics_jobs AS job
                LEFT JOIN sports_finished_matches AS match ON match.season_id=job.season_id
                    AND job.kind='match' AND match.match_id=job.target_id
                WHERE job.season_id=? AND job.due_at<=?
                ORDER BY CASE WHEN job.kind='discovery' THEN 0
                              WHEN job.kind='match' AND job.completed_at IS NULL THEN 1
                              WHEN job.priority>0 THEN 2 WHEN job.kind='match' THEN 3 ELSE 4 END,
                         COALESCE(match.kickoff, 0) ASC, job.due_at, job.target_id LIMIT 1
            """, (season_id, now)).fetchone()
            if job is None:
                return None
            connection.execute("""
                INSERT INTO sports_statistics_budget VALUES (1, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET utc_day=excluded.utc_day, requests=excluded.requests,
                    next_request_at=excluded.next_request_at
            """, (day, requests + 1, now + 12))
            connection.execute("UPDATE sports_statistics_jobs SET due_at=? WHERE season_id=? AND kind=? AND target_id=?",
                               (now + 600, season_id, *job))
            return job

    def reschedule_statistics_job(self, season_id, kind, target_id, due_at, completed_at=None):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("""
                UPDATE sports_statistics_jobs SET due_at=?, completed_at=COALESCE(?, completed_at),
                    priority=CASE WHEN ? IS NOT NULL THEN 0 ELSE priority END
                WHERE season_id=? AND kind=? AND target_id=?
            """, (due_at, completed_at, completed_at, season_id, kind, target_id))

    def prioritize_profile_statistics(self, season_id, player_id, now):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("""
                INSERT INTO sports_statistics_jobs (season_id, kind, target_id, due_at, priority)
                VALUES (?, 'player', ?, ?, 1) ON CONFLICT(season_id, kind, target_id)
                DO UPDATE SET priority=1
            """, (season_id, player_id, now))

    def pause_statistics_requests(self, retry_at):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("UPDATE sports_statistics_budget SET next_request_at=MAX(next_request_at, ?) WHERE id=1",
                               (retry_at,))

    def prioritize_season_statistics(self, season_id, player_ids, now):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.executemany("""
                UPDATE sports_statistics_jobs SET due_at=MIN(due_at, ?)
                WHERE season_id=? AND kind='player' AND target_id=?
                  AND (completed_at IS NULL OR completed_at < ?)
            """, [(now, season_id, player_id, now) for player_id in player_ids])

    def save_sports_fixture_fallback(self, fixture_id, sports_match_id, lineups, incidents):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("""
                INSERT INTO sports_fixture_fallback VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(fixture_id) DO UPDATE SET sports_match_id = excluded.sports_match_id,
                    lineups = excluded.lineups, incidents = excluded.incidents,
                    refreshed_at = excluded.refreshed_at
            """, (fixture_id, sports_match_id, json.dumps(lineups, allow_nan=False),
                  json.dumps(incidents, allow_nan=False), time()))

    def ai_upcoming_fixtures(self, season, aliases, now):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            refreshed = connection.execute("SELECT refreshed_at FROM transfer_sync WHERE id=1").fetchone()
            if not refreshed:
                return {"schedule_updated_at": None, "upcoming_fixtures": None}
            rows = connection.execute("""
                SELECT fixture_id, round_number, kickoff, home, away FROM scheduled_fixtures
                WHERE season=? AND kickoff>? AND status='SCHEDULED' ORDER BY kickoff, fixture_id
            """, (season, now)).fetchall()
        fixtures = [{"fixture_id": fixture, "round": number, "kickoff": kickoff, "home": home, "away": away}
                    for fixture, number, kickoff, home, away in rows
                    if aliases.intersection((normalize_name(home), normalize_name(away)))]
        return {"schedule_updated_at": refreshed[0], "upcoming_fixtures": fixtures[:3] if aliases else None}

    def scheduled_fixture_details(self, fixture_id, league_id):
        with closing(sqlite3.connect(self.path)) as connection:
            row = connection.execute("""
                SELECT season, round_number, kickoff, home, away, status, home_score, away_score
                FROM scheduled_fixtures WHERE fixture_id = ?
            """, (fixture_id,)).fetchone()
        if row is None:
            return None
        season, number, kickoff, home, away, status, home_score, away_score = row
        return {"id": fixture_id, "leagueId": league_id, "leagueYear": season, "matchRound": number,
                "matchDate": datetime.fromtimestamp(kickoff, timezone.utc).date().isoformat() if kickoff is not None else None,
                "homeTeamName": home, "awayTeamName": away, "matchStatus": status,
                "homeTeamFtScore": home_score, "awayTeamFtScore": away_score}

    def get_player_season_statistics(self, season_id, player_id):
        with closing(sqlite3.connect(self.path)) as connection:
            row = connection.execute("""
                SELECT statistics, refreshed_at FROM player_season_statistics
                WHERE season_id = ? AND player_id = ?
            """, (season_id, player_id)).fetchone()
        return {"statistics": json.loads(row[0]), "refreshed_at": row[1]} if row else None

    def save_player_match_statistics(self, season_id, match_id, players, refreshed_at=None, *, replace=True):
        if not players:
            raise ValueError("Missing match statistics.")
        refreshed_at = time() if refreshed_at is None else refreshed_at
        rows = [(season_id, match_id, player_id, json.dumps(stats, allow_nan=False), refreshed_at)
                for player_id, stats in players.items()]
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if not replace and connection.execute("SELECT 1 FROM player_match_statistics WHERE season_id=? AND match_id=? LIMIT 1",
                                                  (season_id, match_id)).fetchone():
                return
            connection.execute("DELETE FROM player_match_statistics WHERE season_id = ? AND match_id = ?",
                               (season_id, match_id))
            connection.executemany("INSERT INTO player_match_statistics VALUES (?, ?, ?, ?, ?)", rows)
            if self.scoring and season_id == self.scoring.season_id:
                connection.execute("""
                    UPDATE fixture_score_reviews SET checked_at=0 WHERE fixture_id IN (
                        SELECT fixture_id FROM sports_fixture_fallback WHERE sports_match_id=?
                        UNION
                        SELECT goal_fixture_id FROM goal_historical_match_statistics WHERE season_id=? AND match_id=?
                    )
                """, (match_id, season_id, match_id))

    def save_goal_historical_match_statistics(self, season_id, match_id, goal_fixture_id, player_details):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("""
                INSERT INTO goal_historical_match_statistics VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(season_id, match_id) DO UPDATE SET goal_fixture_id=excluded.goal_fixture_id,
                    player_details=excluded.player_details, refreshed_at=excluded.refreshed_at
            """, (season_id, match_id, goal_fixture_id, json.dumps(player_details, allow_nan=False), time()))

    def has_scored_appearance(self, season, goal_player_id):
        with closing(sqlite3.connect(self.path)) as connection:
            rows = connection.execute("SELECT player_details FROM scored_fixtures WHERE season=? AND player_details IS NOT NULL", (season,))
            return any(json.loads(row[0]).get(goal_player_id, {}).get("appeared") is True for row in rows)

    def scored_player_statistics(self, season, player_id):
        with closing(sqlite3.connect(self.path)) as connection:
            rows = connection.execute("SELECT fixture_id, player_details FROM scored_fixtures WHERE season=? AND player_details IS NOT NULL", (season,))
            result = {}
            for fixture_id, details in rows:
                player = json.loads(details).get(player_id, {})
                if player.get("appeared") is True:
                    result[fixture_id] = {target: player[key] for key, target in (
                        ("minutes", "minutesPlayed"), ("goals", "goals"), ("assists", "goalAssist"),
                        ("own_goals", "ownGoals"), ("yellow_cards", "yellowCards"), ("red_cards", "redCards"),
                    ) if key in player}
            return result

    def player_round_chart(self, season, season_id, player_id, sports_id, clubs, basic, evidence=None, known_players=(), *,
                           include_conceded=False, save_team_ids=None, verified_saves=None, fixture_team_ids=None):
        evidence = evidence or {}
        fixture_team_ids = fixture_team_ids or save_team_ids
        with closing(sqlite3.connect(self.path)) as connection:
            fixtures = connection.execute("""
                SELECT f.fixture_id, f.round_number, f.kickoff, f.home, f.away,
                       s.player_points, s.player_details, COALESCE(p.details, g.player_details),
                       sf.sports_match_id, sf.lineups, sf.incidents, g.match_id, COALESCE(rv.lineup, cl.lineup)
                FROM scheduled_fixtures f LEFT JOIN scored_fixtures s
                  ON s.fixture_id=f.fixture_id AND s.season=f.season
                LEFT JOIN goal_historical_match_statistics g
                  ON g.goal_fixture_id=f.fixture_id AND g.season_id=?
                LEFT JOIN profile_fixture_scores p ON p.fixture_id=f.fixture_id
                LEFT JOIN sports_fixture_fallback sf ON sf.fixture_id=f.fixture_id
                LEFT JOIN catalog_lineups cl ON cl.fixture_id=f.fixture_id AND cl.season=f.season AND cl.status='FINISHED'
                LEFT JOIN reverified_goal_lineups rv ON rv.fixture_id=f.fixture_id
                WHERE f.season=? AND f.status='FINISHED'
                ORDER BY f.round_number, f.kickoff
            """, (season_id, season)).fetchall()
            roles = dict(connection.execute("SELECT fixture_id, started FROM catalog_appearances WHERE season=? AND player_id=?", (season, player_id)))
            pending = {row[0] for row in connection.execute("SELECT fixture_id FROM pending_score_verification WHERE player_id=?", (player_id,))}
            matches = defaultdict(set)
            if fixture_team_ids is not None:
                for match_id, number, kickoff, home_id, away_id in connection.execute("""
                    SELECT match_id, round_number, kickoff, home_team_id, away_team_id FROM sports_finished_matches
                    WHERE season_id=? AND kickoff IS NOT NULL AND home_team_id IS NOT NULL AND away_team_id IS NOT NULL
                """, (season_id,)):
                    matches[number, int(kickoff // 86400), home_id, away_id].add(match_id)
        history = {row['match_id']: row['statistics'] for row in self.get_player_match_statistics(season_id, sports_id)} if sports_id is not None else {}
        rounds = defaultdict(list)
        for fixture, number, kickoff, home, away, points, scored, historical, sports_match, sports_lineup, sports_incidents, historical_match, goal_lineup in fixtures:
            home_club, away_club = normalize_name(home) in clubs, normalize_name(away) in clubs
            breakdown = json.loads(scored or historical or '{}')
            official = evidence.get('official_scores', {}).get(fixture, {}).get(player_id)
            detail = official or breakdown.get(player_id) or evidence.get('verified_scores', {}).get(fixture, {}).get(player_id)
            alternate = evidence.get('sports_player_overrides', {}).get(fixture, {}).get(player_id)
            lineup = json.loads(sports_lineup) if sports_lineup else {}
            complete_sports = lineup.get('confirmed') is True and all(
                sum(row.get('substitute') is False for row in lineup.get(side, {}).get('players', [])) == 11
                for side in ('home', 'away'))
            roster = {row['player']['id']: row for side in ('home', 'away')
                      for row in lineup[side]['players']} if complete_sports else {}
            sports_row = roster.get(alternate or sports_id)
            linked_match = sports_match or historical_match
            if linked_match is None and fixture_team_ids is not None and kickoff is not None:
                candidates = matches.get((number, int(kickoff // 86400), fixture_team_ids.get(normalize_name(home)),
                                          fixture_team_ids.get(normalize_name(away))), set())
                if len(candidates) == 1:
                    linked_match = next(iter(candidates))
            cached = {**basic.get(fixture, {}), **history.get(linked_match, {})}
            if sports_row:
                cached = {**cached, **(sports_row.get('statistics') or {})}
            if detail is None and not home_club and not away_club and not cached and sports_row is None and fixture not in pending:
                continue
            goal_roster = evidence.get('goal_rosters', {}).get(fixture)
            goal = json.loads(goal_lineup) if goal_lineup else None
            if goal:
                fixture_aliases = [alias for alias, canonical in goal.get('player_aliases', {}).items() if canonical == player_id]
                if len(fixture_aliases) == 1 and detail is None:
                    detail = breakdown.get(fixture_aliases[0])
            goal_started = None
            if goal:
                if 'incomplete' not in goal and all(len(goal.get(side, {}).get('startingLineups', [])) == 11 for side in ('home', 'away')):
                    goal_roster = {row['playerId'] for side in ('home', 'away') for group in ('startingLineups', 'substitutes')
                                   for row in goal[side][group]}
            if goal_roster is not None:
                aliases = evidence.get('goal_roster_aliases', {}).get(fixture, {})
                goal_roster = {aliases.get(key, key) for key in goal_roster}
                goal_roster.update(evidence.get('confirmed_bench', {}).get(fixture, []))
                if goal is not None and 'incomplete' not in goal and player_id in goal_roster:
                    goal_started = any(aliases.get(row['playerId'], row['playerId']) == player_id
                                       for side in ('home', 'away') for row in goal.get(side, {}).get('startingLineups', []))
                if goal is not None and sports_row and player_id not in goal_roster:
                    pairs = verified_lineup_pairs(goal, lineup)
                    if any(sid == sports_id and (aliases.get(gid) == player_id or gid not in known_players)
                           for gid, sid in pairs):
                        goal_roster.add(player_id)
            minutes = detail.get('minutes', cached.get('minutesPlayed')) if detail else cached.get('minutesPlayed')
            value = json.loads(points).get(player_id) if points else None
            if value is None and detail:
                value = detail.get('total_points')
            appeared = detail.get('appeared') if detail else True if minutes is not None else None
            role = ('starter' if roles[fixture] else 'substitute') if fixture in roles else (detail or {}).get('role') or (
                'bench' if appeared is False else 'played' if appeared is True else None)
            if role is None and goal and goal.get('participation_complete') is True and player_id in (goal_roster or ()):
                role, minutes = 'bench', 0
            if not detail and sports_row:
                if sports_row.get('substitute') is False:
                    role = 'starter'
                elif sports_row.get('played') is True or (minutes or 0) > 0:
                    role = 'substitute'
                elif sports_row.get('substitute') is True and sports_row.get('played') is False:
                    role, minutes = 'bench', 0
            if player_id in evidence.get('confirmed_absences', {}).get(fixture, []):
                role, value, minutes = 'absent', None, None
            elif (sports_row and goal_started is not None and not alternate
                  and player_id not in aliases.values() and player_id not in evidence.get('confirmed_bench', {}).get(fixture, [])
                  and goal_started != (sports_row.get('substitute') is False)):
                role, value, minutes = 'conflict', None, None
            elif (roster and sports_id is not None and goal_roster is not None and not alternate
                  and ((player_id in goal_roster) != (sports_row is not None))):
                # A verified substitution plus minutes independently confirms a missing roster entry.
                same_shirt = False
                if goal is not None and sports_row and sports_row.get('shirtNumber') is not None:
                    side = next(side for side in ('home', 'away') if sports_row in lineup[side]['players'])
                    same_shirt = any(str(row.get('lineupNumber')) == str(sports_row['shirtNumber'])
                                     for group in ('startingLineups', 'substitutes') for row in goal[side][group])
                entered = (goal is not None and player_id not in goal_roster and sports_row is not None
                           and not same_shirt
                           and detail and detail.get('source') == 'SportsAPIPro'
                           and (sports_row.get('statistics') or {}).get('minutesPlayed', 0) > 0
                           and any(row.get('incidentType') == 'substitution' and row.get('rescinded') is not True
                                   and (row.get('playerIn') or {}).get('id') == sports_id
                                   for row in json.loads(sports_incidents or '[]')))
                if not entered:
                    role, value, minutes = 'conflict', None, None
            if detail is None and role is None and minutes is None and value is None:
                if roster and sports_id is not None and goal_roster is not None and player_id in goal_roster:
                    role = 'conflict'
                elif goal_roster is not None and player_id not in goal_roster and (not roster or sports_id is not None):
                    role = 'absent'
                elif len(breakdown) >= 22 and not any(row.get('source') == 'SportsAPIPro' for row in breakdown.values()) and goal_roster is None:
                    role = 'absent'
                else:
                    role = 'missing'
            opponent = away if home_club else home if away_club else f'{home} – {away}'
            if official:
                role, value, minutes = official['role'], official['total_points'], official['minutes']
            elif fixture in pending:
                role, value, minutes = 'conflict', None, None
            if role == 'bench':
                value, minutes = None, None
            events = {} if role in ('conflict', 'absent') else (detail or {'goals': cached.get('goals'), 'assists': cached.get('goalAssist')})
            game = {'fixture_id': fixture, 'opponent': opponent, 'points': value, 'minutes': minutes, 'role': role,
                    **{key: events[key] for key in ('goals', 'assists', 'yellow_cards', 'red_cards', 'own_goals') if events.get(key)}}
            if include_conceded:
                game['goals_conceded_on_pitch'] = ((detail or {}).get('goals_conceded_on_pitch')
                                                   if role in ('starter', 'substitute', 'played') else None)
            if save_team_ids is not None:
                saves = (verified_saves or {}).get(fixture, cached.get('saves'))
                game['saves'] = (saves if role in ('starter', 'substitute', 'played') and type(saves) is int and saves >= 0 else None)
            rounds[number].append(game)
        result = []
        for number, games in sorted(rounds.items())[-40:]:
            included = [game for game in games if game['role'] not in ('absent', 'bench')]
            row = {'round': number, 'games': games, **{
                key: sum(game[key] for game in included) if included and all(game[key] is not None for game in included) else None
                for key in ('points', 'minutes')
            }}
            extra_metrics = (['goals_conceded_on_pitch'] if include_conceded else []) + (['saves'] if save_team_ids is not None else [])
            for metric in extra_metrics:
                played_or_unknown = [game[metric] for game in included]
                row[metric] = sum(played_or_unknown) if played_or_unknown and None not in played_or_unknown else None
            result.append(row)
        return result

    def pending_profile_scores(self, season):
        with closing(sqlite3.connect(self.path)) as connection:
            return [row[0] for row in connection.execute("""
                SELECT f.fixture_id FROM scheduled_fixtures f
                LEFT JOIN profile_fixture_scores p ON p.fixture_id=f.fixture_id
                LEFT JOIN scored_fixtures s ON s.fixture_id=f.fixture_id AND s.season=f.season
                WHERE f.season=? AND f.status='FINISHED' AND p.fixture_id IS NULL AND s.player_details IS NULL
                  AND NOT EXISTS (SELECT 1 FROM pending_score_verification q WHERE q.fixture_id=f.fixture_id)
                ORDER BY f.kickoff DESC
            """, (season,))]

    def verified_profile_score_details(self, fixture_id):
        with closing(sqlite3.connect(self.path)) as connection:
            row = connection.execute("""
                SELECT p.details FROM profile_fixture_scores p
                WHERE p.fixture_id = ?
                  AND NOT EXISTS (SELECT 1 FROM pending_score_verification q WHERE q.fixture_id = p.fixture_id)
            """, (fixture_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_profile_scores(self, fixture_id, details, *, verification=None):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            if self.scoring:
                details = self.scoring.apply(connection, fixture_id, details)
            connection.execute("BEGIN IMMEDIATE")
            previous = connection.execute("SELECT details FROM profile_fixture_scores WHERE fixture_id=?", (fixture_id,)).fetchone()
            old = json.loads(previous[0]) if previous else None
            if verification is not None:
                details = self._merge_verified_players(old or {}, details, verification)
            self._record_score_review(connection, fixture_id, 'profile', old, details)
            connection.execute("INSERT OR REPLACE INTO profile_fixture_scores VALUES (?, ?)", (fixture_id, json.dumps(details)))
            self._finish_score_verification(connection, fixture_id, verification)
            if details and details != old:
                connection.execute("INSERT OR IGNORE INTO recommendation_fixture_updates VALUES (?)", (fixture_id,))

    def queue_score_verification(self, player_id, fixtures, now):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.executemany("INSERT OR IGNORE INTO pending_score_verification VALUES (?, ?, ?)",
                                   [(fixture, player_id, now) for fixture in fixtures])

    def clear_official_score_verifications(self, scores):
        if scores:
            with closing(sqlite3.connect(self.path)) as connection, connection:
                connection.executemany("DELETE FROM pending_score_verification WHERE fixture_id=? AND player_id=?",
                                       [(fixture, player) for fixture, players in scores.items() for player in players])

    def next_score_verification(self, season, now):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute("""
                SELECT q.fixture_id, CASE WHEN s.fixture_id IS NULL THEN 'profile' ELSE 'league' END
                FROM pending_score_verification q JOIN scheduled_fixtures f ON f.fixture_id=q.fixture_id
                LEFT JOIN scored_fixtures s ON s.fixture_id=f.fixture_id
                WHERE f.season=? AND f.status='FINISHED' AND q.due_at<=?
                ORDER BY q.due_at, q.fixture_id LIMIT 1
            """, (season, now)).fetchone()
            if row is None:
                return None
            fixture, scope = row
            players = [r[0] for r in connection.execute('SELECT player_id FROM pending_score_verification WHERE fixture_id=?', (fixture,))]
            connection.execute('UPDATE pending_score_verification SET due_at=? WHERE fixture_id=?', (now + 3600, fixture))
            return fixture, scope, players

    def sports_verification_lineup(self, fixture_id):
        with closing(sqlite3.connect(self.path)) as connection:
            row = connection.execute('SELECT lineups FROM sports_fixture_fallback WHERE fixture_id=?', (fixture_id,)).fetchone()
            return json.loads(row[0]) if row else {}

    @staticmethod
    def _merge_verified_players(previous, reviewed, verification):
        _, identities = verification
        result = {key: value for key, value in previous.items() if key not in identities.values()}
        result.update({key: reviewed[key] for key in identities})
        return result

    @staticmethod
    def _finish_score_verification(connection, fixture_id, verification):
        if verification is not None:
            lineup, players = verification
            connection.execute('INSERT OR REPLACE INTO reverified_goal_lineups VALUES (?, ?)', (fixture_id, json.dumps(lineup)))
            connection.executemany('DELETE FROM pending_score_verification WHERE fixture_id=? AND player_id=?',
                                   [(fixture_id, player) for player in players])

    @staticmethod
    def _record_score_review(connection, fixture_id, scope, previous, current):
        now = time()
        connection.execute("""
            INSERT INTO fixture_score_reviews VALUES (?, ?, ?)
            ON CONFLICT(fixture_id, scope) DO UPDATE SET checked_at=excluded.checked_at
        """, (fixture_id, scope, now))
        if previous is not None:
            changes = {key: {'before': previous.get(key), 'after': current.get(key)}
                       for key in sorted(previous.keys() | current.keys()) if previous.get(key) != current.get(key)}
            if changes:
                connection.execute("INSERT INTO fixture_score_changes(fixture_id, scope, changed_at, changes) VALUES (?, ?, ?, ?)",
                                   (fixture_id, scope, now, json.dumps(changes, allow_nan=False)))

    def fixture_score_history(self, fixture_id):
        with closing(sqlite3.connect(self.path)) as connection:
            return [{'scope': scope, 'changed_at': stamp, 'players': json.loads(changes)} for scope, stamp, changes in connection.execute(
                "SELECT scope, changed_at, changes FROM fixture_score_changes WHERE fixture_id=? ORDER BY id", (fixture_id,))]

    def due_score_reviews(self, season, now):
        with closing(sqlite3.connect(self.path)) as connection:
            return connection.execute("""
                SELECT f.fixture_id, CASE WHEN s.fixture_id IS NULL THEN 'profile' ELSE 'league' END AS scope
                FROM scheduled_fixtures f LEFT JOIN scored_fixtures s ON s.fixture_id=f.fixture_id AND s.season=f.season
                LEFT JOIN profile_fixture_scores p ON p.fixture_id=f.fixture_id
                LEFT JOIN fixture_score_reviews r ON r.fixture_id=f.fixture_id
                  AND r.scope=CASE WHEN s.fixture_id IS NULL THEN 'profile' ELSE 'league' END
                WHERE f.season=? AND f.status='FINISHED' AND (s.player_details IS NOT NULL OR (s.fixture_id IS NULL AND p.fixture_id IS NOT NULL))
                  AND NOT EXISTS (SELECT 1 FROM pending_score_verification q WHERE q.fixture_id=f.fixture_id)
                  AND (r.checked_at IS NULL OR r.checked_at <= ?)
                ORDER BY COALESCE(r.checked_at, 0), f.kickoff DESC
            """, (season, now - 86400)).fetchall()

    def catalog_players(self, season):
        with closing(sqlite3.connect(self.path)) as connection:
            rows = connection.execute("SELECT metadata, sports_id FROM season_catalog_players WHERE season=? ORDER BY player_id", (season,))
            return [{**json.loads(metadata), "sports_id": sports_id} for metadata, sports_id in rows]

    def catalog_appearance_counts(self, season, player_id):
        with closing(sqlite3.connect(self.path)) as connection:
            return connection.execute("SELECT COUNT(*), COALESCE(SUM(started), 0) FROM catalog_appearances WHERE season=? AND player_id=?", (season, player_id)).fetchone()

    def pending_catalog_fixtures(self, season, now):
        with closing(sqlite3.connect(self.path)) as connection:
            return [row[0] for row in connection.execute("""
                SELECT f.fixture_id FROM scheduled_fixtures f LEFT JOIN catalog_lineups c
                  ON c.season=f.season AND c.fixture_id=f.fixture_id
                WHERE f.season=? AND (f.status='FINISHED' AND (c.status IS NULL OR c.status!='FINISHED')
                  OR f.status NOT IN ('FINISHED','POSTPONED','CANCELLED','CANCELED')
                  AND f.kickoff BETWEEN ? AND ? AND (c.checked_at IS NULL OR c.checked_at <= ?))
                ORDER BY f.kickoff DESC
            """, (season, now - 10800, now + 3600, now - 600))]

    def record_catalog_lineup(self, season, fixture_id, status, lineup, players, appearances):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.executemany("""
                INSERT INTO season_catalog_players (season, player_id, metadata) VALUES (?, ?, ?)
                ON CONFLICT(season, player_id) DO NOTHING
            """, [(season, row['player_id'], json.dumps(row, ensure_ascii=False)) for row in players])
            if appearances is not None:
                if status == 'FINISHED':
                    connection.execute("DELETE FROM catalog_appearances WHERE season=? AND fixture_id=?", (season, fixture_id))
                connection.executemany("INSERT INTO catalog_appearances VALUES (?, ?, ?, ?) ON CONFLICT(season, fixture_id, player_id) DO UPDATE SET started=MAX(started, excluded.started)",
                    [(season, fixture_id, player_id, int(started)) for player_id, started in appearances.items()])
            connection.execute("""
                INSERT INTO catalog_lineups VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(season, fixture_id) DO UPDATE SET status=excluded.status, lineup=excluded.lineup, checked_at=excluded.checked_at
            """, (season, fixture_id, status, json.dumps(lineup), time()))

    def save_catalog_sports_lineup(self, season_id, match_id, lineup):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("INSERT INTO catalog_sports_lineups VALUES (?, ?, ?) ON CONFLICT(season_id, match_id) DO UPDATE SET lineup=excluded.lineup",
                               (season_id, match_id, json.dumps(lineup)))

    def catalog_lineup_pairs(self, season, season_id):
        with closing(sqlite3.connect(self.path)) as connection:
            rows = connection.execute("""
                SELECT c.lineup, s.lineup, m.home_team_id, m.away_team_id,
                       COUNT(*) OVER (PARTITION BY f.fixture_id, m.home_team_id, m.away_team_id)
                FROM catalog_lineups c JOIN scheduled_fixtures f ON c.fixture_id=f.fixture_id AND c.season=f.season
                JOIN sports_finished_matches m ON m.season_id=? AND ABS(m.kickoff-f.kickoff)<86400
                    AND (m.round_number IS NULL OR m.round_number=f.round_number)
                LEFT JOIN catalog_sports_lineups s ON s.season_id=m.season_id AND s.match_id=m.match_id
                WHERE c.season=? AND c.status IN ('FINISHED', 'INCOMPLETE')
            """, (season_id, season)).fetchall()
        pairs = []
        for goal, sports, home, away, candidates in rows:
            lineup = json.loads(goal)
            if candidates == 1 and sports and home is not None and away is not None and lineup.get('sports_teams') == [home, away]:
                pairs.append((lineup, json.loads(sports)))
        return pairs

    def catalog_sports_fixture(self, season_id, fixture_id, home_id, away_id):
        with closing(sqlite3.connect(self.path)) as connection:
            rows = connection.execute("""
                SELECT s.lineup FROM scheduled_fixtures f JOIN sports_finished_matches m
                  ON m.season_id=? AND ABS(m.kickoff-f.kickoff)<86400
                    AND (m.round_number IS NULL OR m.round_number=f.round_number)
                LEFT JOIN catalog_sports_lineups s ON s.season_id=m.season_id AND s.match_id=m.match_id
                WHERE f.fixture_id=? AND m.home_team_id=? AND m.away_team_id=?
            """, (season_id, fixture_id, home_id, away_id)).fetchall()
        return json.loads(rows[0][0]) if len(rows) == 1 and rows[0][0] else None

    def map_catalog_player(self, season, season_id, player_id, sports_id, now):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            updated = connection.execute("UPDATE season_catalog_players SET sports_id=? WHERE season=? AND player_id=? AND sports_id IS NULL AND NOT EXISTS (SELECT 1 FROM season_catalog_players WHERE season=? AND sports_id=?)",
                                         (sports_id, season, player_id, season, sports_id)).rowcount
            if updated:
                connection.execute("INSERT INTO sports_statistics_jobs (season_id, kind, target_id, due_at, priority) VALUES (?, 'player', ?, ?, 1) ON CONFLICT(season_id, kind, target_id) DO UPDATE SET due_at=MIN(due_at, excluded.due_at), priority=1", (season_id, sports_id, now))
            return bool(updated)

    def pending_discipline_fixtures(self, season):
        with closing(sqlite3.connect(self.path)) as connection:
            return [row[0] for row in connection.execute("""
                SELECT f.fixture_id FROM scheduled_fixtures AS f LEFT JOIN fixture_discipline AS d
                ON d.season=f.season AND d.fixture_id=f.fixture_id
                WHERE f.season=? AND f.status='FINISHED' AND d.fixture_id IS NULL ORDER BY f.kickoff
            """, (season,))]

    def save_fixture_discipline(self, season, fixture_id, cards, source):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("""
                INSERT INTO fixture_discipline VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(season, fixture_id) DO UPDATE SET cards=excluded.cards,
                    source=excluded.source, refreshed_at=excluded.refreshed_at
            """, (season, fixture_id, json.dumps(cards, allow_nan=False), source, time()))

    def player_season_discipline(self, season, goal_player_id, sports_player_id):
        with closing(sqlite3.connect(self.path)) as connection:
            rows = connection.execute("""
                SELECT d.cards FROM scheduled_fixtures f LEFT JOIN fixture_discipline d
                ON d.season=f.season AND d.fixture_id=f.fixture_id
                WHERE f.season=? AND f.status='FINISHED'
            """, (season,)).fetchall()
        if not rows or any(row[0] is None for row in rows):
            return None
        yellow = red = 0
        for row in rows:
            cards = json.loads(row[0]); values = cards.get(goal_player_id) or cards.get(f"sports:{sports_player_id}") or (0, 0)
            yellow += values[0]
            red += values[1]
        return {"yellowCards": yellow, "redCards": red}

    def get_player_match_statistics(self, season_id, player_id):
        with closing(sqlite3.connect(self.path)) as connection:
            rows = connection.execute("""
                SELECT stats.match_id, stats.statistics, stats.refreshed_at, match.round_number, match.kickoff
                FROM player_match_statistics AS stats LEFT JOIN sports_finished_matches AS match
                    ON match.season_id=stats.season_id AND match.match_id=stats.match_id
                WHERE stats.season_id=? AND stats.player_id=? ORDER BY match.kickoff, stats.match_id
            """, (season_id, player_id)).fetchall()
        return [{"match_id": row[0], "statistics": json.loads(row[1]), "refreshed_at": row[2],
                 "round_number": row[3], "kickoff": row[4]}
                for row in rows]

    def statistics_season_coverage(self, season_id, season=None):
        with closing(sqlite3.connect(self.path)) as connection:
            total, received, advanced = connection.execute("""
                SELECT COUNT(*), COUNT(CASE WHEN EXISTS (
                    SELECT 1 FROM player_match_statistics AS stats
                    WHERE stats.season_id=match.season_id AND stats.match_id=match.match_id
                ) THEN 1 END), COUNT(CASE WHEN EXISTS (
                    SELECT 1 FROM player_match_statistics AS stats
                    WHERE stats.season_id=match.season_id AND stats.match_id=match.match_id
                      AND COALESCE(json_extract(stats.statistics, '$.source'), 'SportsAPIPro')='SportsAPIPro'
                ) THEN 1 END) FROM sports_finished_matches AS match WHERE season_id=?
            """, (season_id,)).fetchone()
            if season is not None:
                goal_total = connection.execute("SELECT COUNT(*) FROM scheduled_fixtures WHERE season=? AND status='FINISHED'",
                                                (season,)).fetchone()[0]
                total = max(total, goal_total)
        return {"finished_matches": total, "received_matches": received, "advanced_matches": advanced}

    def create_user(self, username, salt, password_hash, *, role="user"):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            result = connection.execute(
                "INSERT INTO users (username, salt, password_hash, role) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(username) DO NOTHING",
                (username, salt, password_hash, role),
            )
            return result.rowcount == 1

    def account_username(self, user_id):
        with closing(sqlite3.connect(self.path)) as connection:
            row = connection.execute("SELECT username FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise ValueError("Account not found.")
        return row[0]

    def account_role(self, user_id):
        with closing(sqlite3.connect(self.path)) as connection:
            row = connection.execute("SELECT role FROM users WHERE id=? AND deleted_at IS NULL", (user_id,)).fetchone()
        if row is None:
            raise ValueError("Account not found.")
        return row[0]

    @staticmethod
    def _player_positions_at(connection, season, timestamp):
        return dict(connection.execute("""
            SELECT player_id, position FROM admin_player_positions
            WHERE season=? AND effective_at<=? ORDER BY effective_at
        """, (season, timestamp)))

    def player_position_overrides(self, season):
        with closing(sqlite3.connect(self.path)) as connection:
            return self._player_positions_at(connection, season, time())

    def admin_update_player(self, season, player_id, price_units, position, catalog, *, now=None):
        if player_id not in catalog or position not in FantasyTeam.POSITION_LIMITS:
            raise ValueError("שחקן או עמדה אינם תקינים.")
        if not 1 <= price_units <= FantasyTeam.MAX_PLAYER_PRICE_MILLIONS * 10:
            raise ValueError("המחיר חייב להיות בין 0.1 ל־20 מיליון.")
        now = time() if now is None else now
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            positions = self._player_positions_at(connection, season, now)
            current = positions.get(player_id, catalog[player_id][2])
            if position != current:
                positions[player_id] = position
                updated = {key: (price, club, positions.get(key, previous))
                           for key, (price, club, previous) in catalog.items()}
                for lineup, captain in connection.execute("""
                    SELECT player_ids, captain_id FROM user_teams
                    WHERE EXISTS (SELECT 1 FROM json_each(player_ids) WHERE value=?)
                """, (player_id,)):
                    try:
                        FantasyTeam.validate_lineup(updated, json.loads(lineup), captain, check_budget=False)
                    except ValueError as error:
                        raise ValueError("שינוי העמדה ייצור הרכב לא חוקי בקבוצה קיימת.") from error
                connection.execute("INSERT INTO admin_player_positions VALUES (?, ?, ?, ?)",
                                   (season, player_id, now, position))
            connection.execute("""
                INSERT INTO player_prices VALUES (?, ?, 0)
                ON CONFLICT(player_id) DO UPDATE SET price_units=excluded.price_units
            """, (player_id, price_units))
            connection.execute("INSERT OR IGNORE INTO recommendation_player_queue VALUES (?, ?)", (season, player_id))

    def admin_transfer_rounds(self, season):
        with closing(sqlite3.connect(self.path)) as connection:
            return [{"round": number, "mode": mode} for number, mode in connection.execute("""
                SELECT DISTINCT f.round_number, COALESCE(o.mode, 'auto') FROM scheduled_fixtures f
                LEFT JOIN transfer_window_overrides o
                  ON o.season=f.season AND o.round_number=f.round_number
                WHERE f.season=? ORDER BY f.round_number
            """, (season,))]

    def admin_set_transfer_window(self, season, number, mode, *, now=None):
        if mode not in ("auto", "open", "closed"):
            raise ValueError("מצב חלון ההעברות אינו תקין.")
        now = time() if now is None else now
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("BEGIN IMMEDIATE")
            fixtures = connection.execute("""
                SELECT status, kickoff FROM scheduled_fixtures WHERE season=? AND round_number=?
            """, (season, number)).fetchall()
            if not fixtures:
                raise ValueError("המחזור לא נמצא בלוח המשחקים.")
            played = any(status not in ("SCHEDULED", "POSTPONED", "CANCELLED", "CANCELED")
                         or (status == "SCHEDULED" and kickoff is not None and kickoff <= now)
                         for status, kickoff in fixtures)
            played = played or connection.execute(
                "SELECT 1 FROM scored_fixtures WHERE season=? AND round_number=? LIMIT 1", (season, number)
            ).fetchone()
            if mode == "closed":
                if all(status == "FINISHED" for status, _ in fixtures):
                    raise ValueError("אי אפשר לנעול מחזור שהסתיים.")
                if played and not connection.execute(
                    "SELECT 1 FROM scoring_rounds WHERE season=? AND round_number=?", (season, number)
                ).fetchone():
                    raise ValueError("המחזור כבר התחיל ואין לו הרכב שננעל.")
            if mode == "auto":
                connection.execute("DELETE FROM transfer_window_overrides WHERE season=? AND round_number=?", (season, number))
                if played:
                    connection.execute("INSERT OR IGNORE INTO scoring_rounds VALUES (?, ?)", (season, number))
            else:
                connection.execute("""
                    INSERT INTO transfer_window_overrides VALUES (?, ?, ?, ?)
                    ON CONFLICT(season, round_number) DO UPDATE SET mode=excluded.mode, changed_at=excluded.changed_at
                """, (season, number, mode, now))
            if not played and (mode == "open" or (mode == "auto" and
                                                  all(status == "POSTPONED" for status, _ in fixtures))):
                for table in ("round_teams", "scoring_rounds"):
                    connection.execute(f"DELETE FROM {table} WHERE season=? AND round_number=?", (season, number))
            self._lock_due_rounds(connection, now)

    def admin_broadcast(self, message):
        message = message.strip()
        if not 1 <= len(message) <= 600 or not all(c.isprintable() or c == "\n" for c in message):
            raise ValueError("יש להזין הודעה באורך 1 עד 600 תווים.")
        with closing(sqlite3.connect(self.path)) as connection, connection:
            broadcast_id = connection.execute("INSERT INTO player_broadcasts (message) VALUES (?)", (message,)).lastrowid
            result = connection.execute("""
                INSERT INTO player_broadcast_recipients
                SELECT ?, id FROM users WHERE role='user' AND deleted_at IS NULL AND registration_pending=0
            """, (broadcast_id,))
            return result.rowcount

    def admin_accounts(self, search, offset, role="user"):
        with closing(sqlite3.connect(self.path)) as connection:
            rows = connection.execute("""
                SELECT u.username, u.role, u.team_name, t.user_id IS NOT NULL
                FROM users u LEFT JOIN user_teams t ON t.user_id=u.id
                WHERE u.deleted_at IS NULL AND u.role=? AND instr(u.username, ?) > 0
                ORDER BY u.username LIMIT 21 OFFSET ?
            """, (role, search, offset)).fetchall()
        return {"accounts": [{"username": name, "role": role, "team_name": team, "has_team": bool(saved)}
                             for name, role, team, saved in rows[:20]],
                "next_offset": offset + 20 if len(rows) > 20 else None}

    @staticmethod
    def _managed_player_account(connection, username):
        row = connection.execute("""
            SELECT u.id, u.team_name, t.player_ids, t.captain_id FROM users u
            LEFT JOIN user_teams t ON t.user_id=u.id
            WHERE u.username=? AND u.role='user' AND u.deleted_at IS NULL
        """, (username,)).fetchone()
        if row is None:
            raise ValueError("אפשר לבצע את הפעולה רק בחשבון שחקן קיים.")
        return row

    def admin_delete_snapshot(self, username, target):
        with closing(sqlite3.connect(self.path)) as connection:
            account = self._managed_player_account(connection, username)
        if target == "team" and account[2] is None and account[1] is None:
            raise ValueError("למשתמש אין קבוצה למחיקה.")
        return account

    def admin_create_team(self, username, name, player_ids, captain_id, catalog, *, season=None):
        name = name.strip()
        if not 1 <= len(name) <= 30 or not name.isprintable():
            raise ValueError("שם הקבוצה חייב להכיל בין 1 ל־30 תווים.")
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            user_id, _, saved, _ = self._managed_player_account(connection, username)
            if saved is not None:
                raise ValueError("כבר יש למשתמש הרכב שמור.")
            if season is not None:
                self._validate_transfer_lineup(connection, season, catalog, player_ids, captain_id)
            self._lock_due_rounds(connection, time())
            prices, _, cash = self._market(connection, user_id, catalog)
            remaining = cash - sum(prices[player] for player in player_ids)
            if remaining < 0:
                raise ValueError("ההרכב חורג מהתקציב הזמין במחירים הנוכחיים.")
            connection.execute("UPDATE users SET team_name=? WHERE id=?", (name, user_id))
            connection.execute("INSERT INTO user_teams VALUES (?, ?, ?)", (user_id, json.dumps(player_ids), captain_id))
            connection.execute("""
                INSERT INTO team_wallets VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET cash_units=excluded.cash_units
            """, (user_id, remaining))

    def admin_delete(self, username, target, snapshot, catalog):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            account = self._managed_player_account(connection, username)
            if account != snapshot:
                raise ValueError("החשבון או ההרכב השתנה. יש לאשר מחדש את המחיקה.")
            user_id = account[0]
            self._lock_due_rounds(connection, time())
            if target == "team":
                prices, owned, cash = self._market(connection, user_id, catalog)
                refund = sum(prices.get(player, 0) for player in owned)
                connection.execute("""
                    INSERT INTO team_wallets VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET cash_units=excluded.cash_units
                """, (user_id, cash + refund))
                connection.execute("UPDATE users SET team_name=NULL WHERE id=?", (user_id,))
            else:
                leagues = [row[0] for row in connection.execute("SELECT league_id FROM league_members WHERE user_id=?",
                                                               (user_id,))]
                connection.execute("DELETE FROM league_members WHERE user_id=?", (user_id,))
                for league_id in leagues:
                    if self._league_manager_ids(connection, league_id):
                        continue
                    remaining = connection.execute("""
                        SELECT m.user_id FROM league_members m JOIN users u ON u.id=m.user_id
                        WHERE m.league_id=? AND u.role='user' AND u.deleted_at IS NULL ORDER BY m.user_id LIMIT 1
                    """, (league_id,)).fetchone()
                    if remaining:
                        connection.execute("INSERT OR REPLACE INTO league_manager_overrides VALUES (?, ?, 1)",
                                           (league_id, remaining[0]))
                    else:
                        connection.execute("DELETE FROM private_leagues WHERE id=? AND NOT EXISTS "
                                           "(SELECT 1 FROM league_members WHERE league_id=?)", (league_id, league_id))
                for table in ("team_wallets", "league_removal_notices", "league_removals", "league_manager_overrides",
                              "player_broadcast_recipients"):
                    connection.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))
                connection.execute("DELETE FROM login_attempts WHERE username=?", (username,))
                connection.execute("""
                    UPDATE users SET username=?, team_name=NULL, email=NULL, google_sub=NULL,
                        salt=?, password_hash=?, password_enabled=0, deleted_at=? WHERE id=?
                """, (f"~deleted-{user_id}", secrets.token_bytes(16), secrets.token_bytes(32), time(), user_id))
            connection.execute("DELETE FROM user_teams WHERE user_id=?", (user_id,))
            return user_id

    def bootstrap_admin(self, username, password):
        """Locally promote one authenticated account when no system admin exists."""
        user_id, _ = self.authenticate_user(username, password)
        if user_id is None:
            raise ValueError("Could not verify a password-enabled account. Check the credentials or try again later.")
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT 1 FROM users WHERE role='admin' LIMIT 1").fetchone():
                raise ValueError("A system administrator already exists.")
            result = connection.execute("""
                UPDATE users SET role='admin'
                WHERE id=? AND username=? AND role='user' AND password_enabled=1 AND registration_pending=0
            """, (user_id, username))
            if result.rowcount != 1:
                raise ValueError("The account is no longer eligible for promotion.")

    def google_account(self, subject):
        with closing(sqlite3.connect(self.path)) as connection:
            row = connection.execute("SELECT id FROM users WHERE google_sub = ?", (subject,)).fetchone()
        return row[0] if row else None

    def google_email_in_use(self, email):
        with closing(sqlite3.connect(self.path)) as connection:
            return connection.execute("SELECT 1 FROM users WHERE email = ? COLLATE NOCASE", (email,)).fetchone() is not None

    def create_google_user(self, username, subject, email):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT 1 FROM users WHERE google_sub = ?", (subject,)).fetchone():
                raise ValueError("This Google account is already connected. Sign in again.")
            if connection.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
                raise ValueError("Username already exists. Choose another or link your existing account.")
            if connection.execute("SELECT 1 FROM users WHERE email = ? COLLATE NOCASE", (email,)).fetchone():
                raise ValueError("An account already uses this email. Link it with its username and password.")
            result = connection.execute("""
                INSERT INTO users (username, salt, password_hash, email, google_sub, password_enabled)
                VALUES (?, ?, ?, ?, ?, 0)
            """, (username, secrets.token_bytes(16), secrets.token_bytes(32), email, subject))
            return result.lastrowid

    def link_google_user(self, user_id, subject, email):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            account = connection.execute("SELECT google_sub FROM users WHERE id = ?", (user_id,)).fetchone()
            if account is None or account[0] is not None:
                raise ValueError("This fantasy account is already connected to Google.")
            if connection.execute("SELECT 1 FROM users WHERE google_sub = ? OR (email = ? COLLATE NOCASE AND id != ?)",
                                  (subject, email, user_id)).fetchone():
                raise ValueError("This Google account or email is already connected to another fantasy account.")
            connection.execute("UPDATE users SET google_sub = ?, email = ? WHERE id = ?", (subject, email, user_id))
            return user_id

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
                SELECT id, salt, password_hash, username, password_enabled FROM users
                WHERE username = ?
            """, (username,)).fetchone()
            username = user[3] if user else username.casefold()
            attempt = connection.execute(
                "SELECT failures FROM login_attempts WHERE username = ?", (username,)
            ).fetchone()
            failures = attempt[0] if attempt else 0
            if failures >= 5:
                return None, True

            salt = user[1] if user else secrets.token_bytes(16)
            candidate = hash_password(password_bytes if password_bytes is not None else b"", salt)
            if user is not None and user[4] and password_bytes is not None and hmac.compare_digest(candidate, user[2]):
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

    @staticmethod
    def _check_league_name(connection, name, excluding=None):
        name = name.strip()
        if not 1 <= len(name) <= 40 or not name.isprintable():
            raise ValueError("שם הליגה חייב להכיל בין 1 ל־40 תווים.")
        key = normalize("NFC", name).casefold()
        for league_id, existing in connection.execute("SELECT id, name FROM private_leagues"):
            if league_id != excluding and normalize("NFC", existing.strip()).casefold() == key:
                raise ValueError("כבר קיימת ליגה בשם הזה.")
        return name

    @staticmethod
    def _managed_league(connection, user_id, code):
        row = connection.execute("""
            SELECT l.id, l.name FROM private_leagues l
            JOIN league_members m ON m.league_id=l.id
            LEFT JOIN league_manager_overrides o ON o.league_id=l.id AND o.user_id=m.user_id
            WHERE l.invite_code=? AND m.user_id=? AND COALESCE(o.is_manager, m.user_id=l.owner_id)
        """, (code, user_id)).fetchone()
        if row is None:
            raise ValueError("רק מנהל הליגה יכול לבצע את הפעולה.")
        return row

    @staticmethod
    def _league_manager_ids(connection, league_id):
        return {row[0] for row in connection.execute("""
            SELECT m.user_id FROM league_members m JOIN private_leagues l ON l.id=m.league_id
            JOIN users u ON u.id=m.user_id AND u.role='user'
            LEFT JOIN league_manager_overrides o ON o.league_id=l.id AND o.user_id=m.user_id
            WHERE l.id=? AND COALESCE(o.is_manager, m.user_id=l.owner_id)
        """, (league_id,))}

    def set_league_manager(self, user_id, code, username, is_manager):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            league_id, _ = self._managed_league(connection, user_id, code)
            member = connection.execute("""
                SELECT m.user_id FROM league_members m JOIN users u ON u.id=m.user_id
                WHERE m.league_id=? AND u.username=?
            """, (league_id, username)).fetchone()
            if member is None:
                raise ValueError("המשתתף כבר אינו חבר בליגה.")
            if not is_manager and self._league_manager_ids(connection, league_id) == {member[0]}:
                raise ValueError("חייב להישאר לפחות מנהל אחד בליגה.")
            connection.execute("INSERT OR REPLACE INTO league_manager_overrides VALUES (?, ?, ?)",
                               (league_id, member[0], int(is_manager)))

    def league_notices(self, user_id, acknowledged=None):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            if acknowledged is not None and acknowledged < 0:
                connection.execute("DELETE FROM player_broadcast_recipients WHERE user_id=? AND broadcast_id=?",
                                   (user_id, -acknowledged))
            elif acknowledged is not None:
                connection.execute("DELETE FROM league_removal_notices WHERE id=? AND user_id=?",
                                   (acknowledged, user_id))
            notices = [{"id": identifier, "league_name": name, "reason": reason, "rejoin_at": deadline}
                    for identifier, name, reason, deadline in connection.execute("""
                        SELECT id, league_name, reason, rejoin_at FROM league_removal_notices
                        WHERE user_id=? ORDER BY id LIMIT 1
                    """, (user_id,))]
            if notices:
                return notices
            return [{"id": -identifier, "message": message} for identifier, message in connection.execute("""
                SELECT b.id, b.message FROM player_broadcast_recipients r
                JOIN player_broadcasts b ON b.id=r.broadcast_id
                WHERE r.user_id=? ORDER BY b.id LIMIT 1
            """, (user_id,))]

    def rename_league(self, user_id, code, name, *, now=None):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            league_id, current = self._managed_league(connection, user_id, code)
            if name.strip() == current:
                raise ValueError("יש להזין שם חדש לליגה.")
            now = time() if now is None else now
            previous = connection.execute("SELECT renamed_at FROM league_renames WHERE league_id=?",
                                          (league_id,)).fetchone()
            if previous and now < previous[0] + LEAGUE_COOLDOWN:
                raise ValueError("אפשר לשנות את שם הליגה פעם ב־24 שעות.")
            name = self._check_league_name(connection, name, excluding=league_id)
            connection.execute("UPDATE private_leagues SET name=? WHERE id=?", (name, league_id))
            connection.execute("INSERT OR REPLACE INTO league_renames VALUES (?, ?)", (league_id, now))

    def remove_league_member(self, user_id, code, username, reason, *, now=None):
        reason = reason.strip()
        if len(reason) > 300 or (reason and not reason.isprintable()):
            raise ValueError("סיבת ההוצאה יכולה להכיל עד 300 תווים בשורה אחת.")
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            league_id, league_name = self._managed_league(connection, user_id, code)
            member = connection.execute("""
                SELECT m.user_id FROM league_members m JOIN users u ON u.id=m.user_id
                WHERE m.league_id=? AND u.username=? AND m.user_id!=?
            """, (league_id, username, user_id)).fetchone()
            if member is None:
                raise ValueError("המשתתף אינו זמין להסרה מהליגה.")
            now = time() if now is None else now
            connection.execute("DELETE FROM league_members WHERE league_id=? AND user_id=?", (league_id, member[0]))
            connection.execute("INSERT OR REPLACE INTO league_removals VALUES (?, ?, ?, ?)",
                               (league_id, member[0], now, reason))
            connection.execute("INSERT OR REPLACE INTO league_manager_overrides VALUES (?, ?, 0)", (league_id, member[0]))
            connection.execute("""
                INSERT INTO league_removal_notices (user_id, league_name, reason, rejoin_at) VALUES (?, ?, ?, ?)
            """, (member[0], league_name, reason, now + LEAGUE_COOLDOWN))

    def delete_league(self, user_id, code):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            league_id, _ = self._managed_league(connection, user_id, code)
            connection.execute("DELETE FROM league_members WHERE league_id=?", (league_id,))
            connection.execute("DELETE FROM private_leagues WHERE id=?", (league_id,))

    def create_league(self, user_id, name, season):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            name = self._check_league_name(connection, name)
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

    def join_league(self, user_id, code, *, now=None):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            league = connection.execute("""
                SELECT id, name, season FROM private_leagues WHERE invite_code = ?
            """, (code,)).fetchone()
            if league is None:
                raise ValueError("Invalid invitation code.")
            league_id, name, season = league
            if connection.execute("SELECT 1 FROM league_members WHERE league_id=? AND user_id=?",
                                  (league_id, user_id)).fetchone():
                return {"name": name, "season": season, "invite_code": code}
            removed = connection.execute("SELECT removed_at FROM league_removals WHERE league_id=? AND user_id=?",
                                         (league_id, user_id)).fetchone()
            now = time() if now is None else now
            if removed and now < removed[0] + LEAGUE_COOLDOWN:
                raise ValueError("אפשר להצטרף מחדש רק 24 שעות לאחר ההוצאה מהליגה.")
            if connection.execute("SELECT COUNT(*) FROM league_members WHERE league_id=?",
                                  (league_id,)).fetchone()[0] >= PRIVATE_LEAGUE_LIMIT:
                raise ValueError("הליגה מלאה. אפשר לצרף עד 10 משתתפים.")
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
        managers = set()
        founder = None
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN")
            if code is None:
                name = "הליגה הכללית"
                members = connection.execute("SELECT id, username, team_name FROM users WHERE registration_pending=0 AND role='user' AND deleted_at IS NULL").fetchall()
                teams = connection.execute("""
                    SELECT t.user_id, t.round_number, t.player_ids, t.captain_id
                    FROM round_teams t JOIN users u ON u.id=t.user_id
                    WHERE t.season=? AND u.role='user' AND u.deleted_at IS NULL
                """, (season,)).fetchall()
            else:
                league = connection.execute("""
                    SELECT league.id, league.name, league.season, league.owner_id FROM private_leagues AS league
                    JOIN league_members AS member ON league.id = member.league_id
                    WHERE league.invite_code = ? AND member.user_id = ?
                """, (code, user_id)).fetchone()
                if league is None:
                    raise ValueError("Join this private league before viewing its standings.")
                league_id, name, season, owner_id = league
                managers = self._league_manager_ids(connection, league_id)
                founder = connection.execute(
                    "SELECT username FROM users WHERE id=? AND deleted_at IS NULL", (owner_id,)
                ).fetchone()
                founder = founder[0] if founder else "משתמש שנמחק"
                members = connection.execute("""
                    SELECT users.id, users.username, users.team_name FROM league_members AS member
                    JOIN users ON users.id = member.user_id WHERE member.league_id = ? AND users.role='user'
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
        round_totals = self._league_round_totals(teams, round_fixtures)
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
                "is_manager": member_id in managers,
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
            "can_manage": user_id in managers,
            "total_points": sum(totals.values()),
            "member_count": len(members),
            "member_limit": PRIVATE_LEAGUE_LIMIT if code else None,
            "removable_members": [
                {"username": row["username"], "team_name": row["team_name"]}
                for row in standings if row is not viewer
            ] if user_id in managers else [],
            "management_members": [
                {key: row[key] for key in ("username", "team_name", "is_manager")} for row in standings
            ] if user_id in managers else [],
            "statistics": self._private_league_statistics(founder, members, round_totals) if code else None,
        }

    @staticmethod
    def _private_league_statistics(founder, members, round_totals):
        by_round = defaultdict(list)
        for member_id, username, team_name in members:
            for number, points in round_totals.get(member_id, {}).items():
                by_round[number].append((points, team_name or username, username))
        rounds = []
        for number, results in sorted(by_round.items()):
            highest = max(points for points, _, _ in results)
            rounds.append({
                "round": number, "total": sum(points for points, _, _ in results), "leader_points": highest,
                "leaders": [{"team_name": name, "username": username}
                            for points, name, username in sorted(results) if points == highest],
            })
        return {"founder": founder, "rounds": rounds}

    def _league_round_totals(self, teams, round_fixtures):
        totals = defaultdict(dict)
        for member_id, number, players, captain in teams:
            if number in round_fixtures:
                totals[member_id][number] = sum(self._lineup_points(players, captain, round_fixtures[number]).values())
        return totals

    def team_statistics(self, user_id, season):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN")
            members = connection.execute("SELECT id, username, team_name FROM users WHERE registration_pending=0 AND role='user' AND deleted_at IS NULL").fetchall()
            teams = connection.execute("""
                SELECT t.user_id, t.round_number, t.player_ids, t.captain_id
                FROM round_teams t JOIN users u ON u.id=t.user_id
                WHERE t.season=? AND u.registration_pending=0 AND u.role='user' AND u.deleted_at IS NULL
            """, (season,)).fetchall()
            fixtures = connection.execute("""
                SELECT s.round_number, s.player_points, s.player_details, f.home_score, f.away_score
                FROM scored_fixtures s LEFT JOIN scheduled_fixtures f ON f.fixture_id=s.fixture_id AND f.season=s.season
                WHERE s.season=? ORDER BY s.round_number
            """, (season,)).fetchall()
        round_fixtures = defaultdict(list)
        for number, points, _, _, _ in fixtures:
            round_fixtures[number].append(points)
        totals = self._league_round_totals(teams, round_fixtures)
        leader = min(members, key=lambda member: (-sum(totals[member[0]].values()), member[1]), default=None)
        leader_totals = totals[leader[0]] if leader else {}
        own_teams = {number: set(json.loads(players)) for member, number, players, _ in teams if member == user_id}
        own_metrics = {}
        for number, _, details, home_score, away_score in fixtures:
            if details is None or number not in own_teams:
                continue
            goals, conceded, clean = own_metrics.setdefault(number, [0, [], set()])
            active_sides = set()
            for player, event in json.loads(details).items():
                if player not in own_teams[number] or not event.get("appeared", event.get("minutes", 0) > 0):
                    continue
                goals += event.get("goals", 0)
                active_sides.add(event.get("team_side"))
                if event.get("clean_sheet_bonus", 0) > 0:
                    clean.add(player)
            against = {"home": away_score, "away": home_score}
            conceded.extend(against.get(side) for side in active_sides)
            own_metrics[number][0] = goals
        rows = []
        for number in round_fixtures:
            counted = [scores[number] for scores in totals.values() if scores.get(number, 0) != 0]
            goals, conceded, clean = own_metrics.get(number, (None, None, None))
            rows.append({
                "round": number, "points": totals[user_id].get(number), "leader_points": leader_totals.get(number),
                "average": round(sum(counted) / len(counted), 2) if counted else None, "goals": goals,
                "conceded": sum(conceded) if conceded is not None and None not in conceded else None,
                "clean_sheets": len(clean) if clean is not None else None,
            })
        return {"leader": (leader[2] or leader[1]) if leader else None, "rounds": rows}

    def team_statistics_round(self, user_id, season, number):
        validate_round(season, number)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN")
            team = connection.execute("""
                SELECT player_ids, captain_id FROM round_teams WHERE season=? AND round_number=? AND user_id=?
            """, (season, number, user_id)).fetchone()
            if not team:
                return {"locked": False, "players": []}
            fixtures = connection.execute("""
                SELECT player_points, player_details FROM scored_fixtures
                WHERE season=? AND round_number=?
            """, (season, number)).fetchall()
        player_ids, captain = team
        points = self._lineup_points(player_ids, captain, [row[0] for row in fixtures]) if fixtures else {}
        lineup = dict.fromkeys(json.loads(player_ids))
        for _, details in fixtures:
            if details is None:
                continue
            for player, event in json.loads(details).items():
                if player not in lineup or not event.get("appeared", event.get("minutes", 0) > 0):
                    continue
                if lineup[player] is None:
                    lineup[player] = {"id": player, "goals": 0, "conceded": 0, "clean_sheet": False}
                stats = lineup[player]
                stats["goals"] += event.get("goals", 0)
                conceded = event.get("goals_conceded_on_pitch")
                stats["conceded"] = stats["conceded"] + conceded if stats["conceded"] is not None and conceded is not None else None
                stats["clean_sheet"] |= event.get("clean_sheet_bonus", 0) > 0
        return {"locked": True, "players": [row for row in lineup.values() if row is not None],
                "player_points": points, "captain_id": captain}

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
            manual = self._manual_transfer_available(connection, season, now)
            window = connection.execute("""
                SELECT round_number, lock_at, reopen_at FROM effective_transfer_windows
                WHERE season = ? AND (reopen_at IS NULL OR reopen_at > ?)
                ORDER BY lock_at LIMIT 1
            """, (season, now)).fetchone()
            locked = bool(window and window[1] <= now)
            deadline = window[2 if locked else 1] if window else None
            estimated = False
            if locked and deadline is None:
                unfinished = connection.execute("""
                    SELECT kickoff, status FROM scheduled_fixtures
                    WHERE season = ? AND round_number = ? AND status != 'FINISHED'
                """, (season, window[0])).fetchall()
                if unfinished and all(kickoff is not None and status not in ("POSTPONED", "CANCELLED")
                                      for kickoff, status in unfinished):
                    # Allow 105 minutes for the final match, then the two-hour transfer delay.
                    estimate = max(kickoff for kickoff, _ in unfinished) + (105 + 120) * 60
                    if estimate > now:
                        deadline, estimated = estimate, True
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
            "schedule_fresh": manual or (refresh is not None and now - refresh[0] <= 1200),
            "next_round": window[0] if window else None,
            "lock_at": window[1] if window else None,
            "transfers_locked": locked,
            "transfer_deadline": deadline,
            "transfer_deadline_estimated": estimated,
            "upcoming": [
                {"round": number, "kickoff": kickoff, "home": home, "away": away}
                for number, kickoff, home, away in upcoming
            ],
        }

    @staticmethod
    def _market(connection, user_id, catalog):
        base = {key: round(row[0] * 10) for key, row in catalog.items()}
        overrides = dict(connection.execute("SELECT player_id, price_units FROM player_prices"))
        prices = {key: overrides.get(key, value) for key, value in base.items()}
        row = connection.execute("SELECT player_ids FROM user_teams WHERE user_id = ?", (user_id,)).fetchone()
        owned = set(json.loads(row[0])) if row else set()
        wallet = connection.execute("SELECT cash_units FROM team_wallets WHERE user_id = ?", (user_id,)).fetchone()
        cash = wallet[0] if wallet else FantasyTeam.BUDGET_MILLIONS * 10 - sum(base.get(key, 0) for key in owned)
        return prices, owned, cash

    def rebase_opening_prices(self, catalog, legacy_prices, model):
        """Apply new catalog bases once while retaining earned price changes and cash."""
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("CREATE TABLE IF NOT EXISTS opening_price_models (model TEXT PRIMARY KEY)")
            if not connection.execute("INSERT OR IGNORE INTO opening_price_models VALUES (?)", (model,)).rowcount:
                return
            for player, (price, _, position) in catalog.items():
                delta = round(price * 10) - legacy_prices[position] * 10
                connection.execute("UPDATE player_prices SET price_units=MAX(1, MIN(200, price_units+?)) WHERE player_id=?",
                                   (delta, player))
            missing_wallets = connection.execute("""
                SELECT t.user_id, t.player_ids FROM user_teams t LEFT JOIN team_wallets w ON w.user_id=t.user_id
                WHERE w.user_id IS NULL
            """).fetchall()
            for user, players in missing_wallets:
                cash = 1000 - sum(legacy_prices[catalog[player][2]] * 10 for player in set(json.loads(players)) if player in catalog)
                connection.execute("INSERT INTO team_wallets VALUES (?, ?)", (user, cash))

    def market_state(self, user_id, catalog, *, include_team=False):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN")
            prices, owned, cash = self._market(connection, user_id, catalog)
            market = {"price_units": {key: value for key, value in prices.items() if value != catalog[key][0] * 10},
                      "cash_units": cash, "team_value_units": cash + sum(prices.get(key, 0) for key in owned)}
            if include_team:
                row = connection.execute("SELECT player_ids, captain_id FROM user_teams WHERE user_id=?", (user_id,)).fetchone()
                market["team"] = {"player_ids": json.loads(row[0]), "captain_id": row[1]} if row else None
            return market

    def ai_recommendations(self, season):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            self._ensure_ai_recommendations(connection)
            rows = connection.execute("""
                SELECT player_id, input_version, generated_at, result FROM ai_recommendations WHERE season=?
            """, (season,)).fetchall()
        return {player: {**json.loads(result), "generated_at": timestamp, "input_version": version}
                for player, version, timestamp, result in rows}

    def queue_fixture_recommendations(self, season, players_for_fixture):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            fixtures = connection.execute("""
                SELECT f.fixture_id, f.home, f.away
                FROM recommendation_fixture_updates AS pending
                JOIN scheduled_fixtures AS f ON f.fixture_id = pending.fixture_id
                WHERE f.season = ?
            """, (season,)).fetchall()
            for fixture, home, away in fixtures:
                players = players_for_fixture(home, away)
                if players is None:
                    continue
                connection.executemany("INSERT OR IGNORE INTO recommendation_player_queue VALUES (?, ?)",
                                       [(season, player) for player in players])
                connection.execute("DELETE FROM recommendation_fixture_updates WHERE fixture_id = ?", (fixture,))
            return [row[0] for row in connection.execute(
                "SELECT player_id FROM recommendation_player_queue WHERE season = ? ORDER BY rowid", (season,))]

    def finish_queued_recommendations(self, season, player_ids):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.executemany("DELETE FROM recommendation_player_queue WHERE season = ? AND player_id = ?",
                                   [(season, player) for player in player_ids])

    @staticmethod
    def _ensure_ai_recommendations(connection):
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ai_recommendations (
                season TEXT NOT NULL, player_id TEXT NOT NULL, input_version TEXT NOT NULL,
                generated_at REAL NOT NULL, result TEXT NOT NULL, PRIMARY KEY (season, player_id)
            )
        """)

    def save_ai_recommendations(self, season, rows, now):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            self._ensure_ai_recommendations(connection)
            connection.executemany("""
                INSERT INTO ai_recommendations VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(season, player_id) DO UPDATE SET input_version=excluded.input_version,
                    generated_at=excluded.generated_at, result=excluded.result
                WHERE excluded.generated_at >= ai_recommendations.generated_at
            """, [(season, player, version, now, json.dumps(result, ensure_ascii=False)) for player, version, result in rows])

    def update_ai_recommendation_freshness(self, season, rows):
        if not rows:
            return
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.executemany("""
                UPDATE ai_recommendations SET result=json_set(result, '$.stale', json(?))
                WHERE season=? AND player_id=? AND input_version=?
            """, [(json.dumps(stale), season, player, version) for player, version, stale in rows])

    def reserve_gemini_request(self, user_id, now=None):
        """Reserve one chat attempt for the server's local calendar day."""
        now = time() if now is None else now
        day = datetime.fromtimestamp(now).date().isoformat()
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            settings = self._api_settings(connection)
            total = connection.execute(
                "SELECT COALESCE(SUM(attempts), 0) FROM scout_chat_daily_usage WHERE day = ?", (day,)
            ).fetchone()[0]
            if total >= GEMINI_SHARED_CHAT_LIMIT:
                raise ValueError(SHARED_DAILY_LIMIT_MESSAGE)
            account = connection.execute(
                "SELECT attempts, last_attempt_at FROM scout_chat_daily_usage WHERE day = ? AND user_id = ?",
                (day, user_id),
            ).fetchone()
            if (account[0] if account else 0) >= settings["gemini_daily"]:
                raise ValueError(ACCOUNT_DAILY_LIMIT_MESSAGE)
            if account and account[1] > now - settings["gemini_interval"]:
                return False
            connection.execute("""
                INSERT INTO scout_chat_daily_usage VALUES (?, ?, 1, ?)
                ON CONFLICT(day, user_id) DO UPDATE SET
                    attempts = attempts + 1, last_attempt_at = excluded.last_attempt_at
            """, (day, user_id, now))
            return True

    def reserve_gemini_background_request(self, now=None):
        """Space recommendation requests without charging them to chat."""
        now = time() if now is None else now
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""CREATE TABLE IF NOT EXISTS gemini_background_budget (
                id INTEGER PRIMARY KEY CHECK(id=1), next_attempt_at REAL NOT NULL)""")
            return bool(connection.execute("""
                INSERT INTO gemini_background_budget VALUES (1, ?)
                ON CONFLICT(id) DO UPDATE SET next_attempt_at=excluded.next_attempt_at
                WHERE gemini_background_budget.next_attempt_at <= ?
            """, (now + 15, now)).rowcount)

    def market_statistics(self, season, season_id, player_ids, official_scores):
        """Aggregate season points and ownership across currently saved lineups."""
        totals = dict.fromkeys(player_ids, 0)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN")
            teams = connection.execute("""
                SELECT t.player_ids FROM user_teams t JOIN users u ON u.id=t.user_id WHERE u.role='user'
            """).fetchall()
            fixtures = connection.execute("""
                SELECT f.fixture_id, p.details, h.player_details, s.player_points
                FROM scheduled_fixtures f
                LEFT JOIN profile_fixture_scores p ON p.fixture_id=f.fixture_id
                LEFT JOIN goal_historical_match_statistics h ON h.goal_fixture_id=f.fixture_id AND h.season_id=?
                LEFT JOIN scored_fixtures s ON s.fixture_id=f.fixture_id AND s.season=f.season
                WHERE f.season=? AND f.status='FINISHED'
                UNION ALL
                SELECT s.fixture_id, NULL, NULL, s.player_points
                FROM scored_fixtures s WHERE s.season=? AND NOT EXISTS (
                    SELECT 1 FROM scheduled_fixtures f WHERE f.fixture_id=s.fixture_id AND f.season=s.season
                )
            """, (season_id, season, season)).fetchall()
        for fixture_id, profile, historical, scored in fixtures:
            details = json.loads(profile or historical or "{}")
            points = json.loads(scored or "{}")
            official = official_scores.get(fixture_id, {})
            for player_id in totals.keys() & (details.keys() | points.keys() | official.keys()):
                if player_id in official:
                    totals[player_id] += official[player_id]["total_points"]
                elif player_id in points:
                    totals[player_id] += points[player_id]
                else:
                    totals[player_id] += details[player_id].get("total_points", 0)
        owned = Counter(player for (lineup,) in teams for player in set(json.loads(lineup)))
        return [[player, points, owned[player] * 100 / len(teams) if teams else 0]
                for player, points in totals.items()]

    def update_player_prices(self, season, catalog):
        """Finalize each fully scored round once, in chronological order."""
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            start = connection.execute("SELECT first_round FROM pricing_start WHERE season = ?", (season,)).fetchone()
            if start is None:
                first = connection.execute("""
                    SELECT MIN(round_number) FROM scheduled_fixtures WHERE season = ? AND status != 'FINISHED'
                """, (season,)).fetchone()[0]
                if first is None:
                    return
                connection.execute("INSERT INTO pricing_start VALUES (?, ?)", (season, first))
            else:
                first = start[0]
            last = connection.execute("SELECT MAX(round_number) FROM priced_rounds WHERE season = ?", (season,)).fetchone()[0]
            connection.execute("""CREATE TABLE IF NOT EXISTS pricing_window_start (
                season TEXT PRIMARY KEY, first_round INTEGER NOT NULL)""")
            connection.execute("""CREATE TABLE IF NOT EXISTS price_adjustments (
                season TEXT NOT NULL, player_id TEXT NOT NULL, direction INTEGER NOT NULL, last_round INTEGER NOT NULL,
                PRIMARY KEY (season, player_id, direction))""")
            connection.execute("INSERT OR IGNORE INTO pricing_window_start VALUES (?, ?)",
                               (season, first if last is None else last + 1))
            window_start = connection.execute("SELECT first_round FROM pricing_window_start WHERE season=?", (season,)).fetchone()[0]
            number = first if last is None else last + 1
            while True:
                rows = connection.execute("""
                    SELECT f.round_number, f.status, s.player_points FROM scheduled_fixtures f
                    LEFT JOIN scored_fixtures s ON s.fixture_id=f.fixture_id AND s.season=f.season
                      AND s.round_number=f.round_number
                    WHERE f.season=? AND f.round_number BETWEEN ? AND ?
                """, (season, max(window_start, number - 4), number)).fetchall()
                by_round = defaultdict(list)
                for round_number, status, points in rows:
                    by_round[round_number].append((status, points))
                totals = {}
                for round_number, fixtures in by_round.items():
                    if len(fixtures) != 7 or any(status != "FINISHED" or points is None for status, points in fixtures):
                        continue
                    total = defaultdict(int)
                    for _, points in fixtures:
                        for player, score in json.loads(points).items():
                            total[player] += score
                    totals[round_number] = total
                if number not in totals:
                    break
                previous = dict(connection.execute("SELECT player_id, price_units FROM player_prices"))
                last_adjustments = {(player, direction): last_round for player, direction, last_round in connection.execute(
                    "SELECT player_id, direction, last_round FROM price_adjustments WHERE season=?", (season,)
                )}
                for player, (base, _, _) in catalog.items():
                    price = previous.get(player, round(base * 10))
                    points = totals[number].get(player, 0)
                    direction = 1 if points > 7 else -1 if points <= -5 else 0
                    cutoff = last_adjustments.get((player, direction), 0)
                    if direction and any(
                        cutoff < round_number < number
                        and (scores.get(player, 0) > 7 if direction == 1 else scores.get(player, 0) <= -5)
                        for round_number, scores in totals.items()
                    ):
                        price = min(200, max(1, price + direction))
                        connection.execute("""
                            INSERT INTO price_adjustments VALUES (?, ?, ?, ?)
                            ON CONFLICT(season, player_id, direction) DO UPDATE SET last_round=excluded.last_round
                        """, (season, player, direction, number))
                    connection.execute("""
                        INSERT INTO player_prices VALUES (?, ?, ?)
                        ON CONFLICT(player_id) DO UPDATE SET price_units=excluded.price_units, streak=excluded.streak
                    """, (player, price, 0))
                connection.execute("INSERT INTO priced_rounds VALUES (?, ?)", (season, number))
                number += 1

    def _validate_transfer_lineup(self, connection, season, catalog, player_ids, captain_id):
        positions = self._player_positions_at(connection, season, time())
        current = {key: (price, club, positions.get(key, position))
                   for key, (price, club, position) in catalog.items()}
        FantasyTeam.validate_lineup(current, player_ids, captain_id, check_budget=False)

    @staticmethod
    def _manual_transfer_available(connection, season, now):
        return connection.execute("""
            SELECT 1 FROM transfer_window_overrides o
            WHERE o.season=? AND (o.mode='closed' OR o.round_number=(
                SELECT round_number FROM transfer_windows WHERE season=o.season
                AND (reopen_at IS NULL OR reopen_at>?) ORDER BY lock_at LIMIT 1
            )) LIMIT 1
        """, (season, now)).fetchone() is not None

    def save_team(self, user_id, player_ids, captain_id, *, enforce_window=False, now=None, catalog=None, season=None):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            if enforce_window:
                if not connection.execute("SELECT 1 FROM users WHERE id=? AND role='user' AND deleted_at IS NULL", (user_id,)).fetchone():
                    return "The player account is unavailable."
                current_time = time() if now is None else now
                self._lock_due_rounds(connection, current_time)
                refreshed = connection.execute("SELECT refreshed_at FROM transfer_sync WHERE id = 1").fetchone()
                if (refreshed is None or current_time - refreshed[0] > 1200) and (
                    season is None or not self._manual_transfer_available(connection, season, current_time)
                ):
                    return "Transfer schedule is unavailable. Try again after synchronization."
                if connection.execute("""
                    SELECT 1 FROM effective_transfer_windows WHERE lock_at <= ?
                    AND (reopen_at IS NULL OR reopen_at > ?)
                """, (current_time, current_time)).fetchone():
                    return "Transfers are closed until two hours after all matches in the round finish."
            if catalog is not None:
                if season is not None:
                    self._validate_transfer_lineup(connection, season, catalog, player_ids, captain_id)
                prices, owned, cash = self._market(connection, user_id, catalog)
                proposed = set(player_ids)
                cash += sum(prices.get(key, 0) for key in owned - proposed)
                cash -= sum(prices[key] for key in proposed - owned)
                if cash < 0:
                    return "Not enough budget at the current player prices."
                connection.execute("""
                    INSERT INTO team_wallets VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET cash_units=excluded.cash_units
                """, (user_id, cash))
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
            SELECT ?, ?, t.user_id, t.player_ids, t.captain_id
            FROM user_teams t JOIN users u ON u.id=t.user_id WHERE u.role='user'
        """, (season, round_number))
        return result.rowcount

    def _lock_due_rounds(self, connection, now):
        rounds = connection.execute("""
            SELECT season, round_number FROM effective_transfer_windows
            WHERE lock_at <= ? AND (reopen_at IS NULL OR reopen_at > ?)
            UNION
            SELECT o.season, o.round_number FROM transfer_window_overrides o
            JOIN scheduled_fixtures f ON f.season=o.season AND f.round_number=o.round_number
            WHERE o.mode='open' AND f.kickoff<=?
              AND f.status NOT IN ('POSTPONED', 'CANCELLED', 'CANCELED')
        """, (now, now, now)).fetchall()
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
            if fixtures is not None:
                statuses = defaultdict(list)
                for row in fixtures:
                    statuses[row[2]].append(row[6])
                for number, states in statuses.items():
                    if len(states) != 7 or any(state != "POSTPONED" for state in states):
                        continue
                    # Keep the original snapshot if the round already had any play.
                    played = connection.execute("""
                        SELECT 1 FROM scheduled_fixtures WHERE season=? AND round_number=?
                        AND status NOT IN ('SCHEDULED','POSTPONED','CANCELLED','CANCELED')
                        UNION ALL SELECT 1 FROM scored_fixtures WHERE season=? AND round_number=?
                    """, (season, number, season, number)).fetchone()
                    if not played:
                        connection.execute("DELETE FROM transfer_windows WHERE season=? AND round_number=?", (season, number))
                        manual_close = connection.execute("""
                            SELECT 1 FROM transfer_window_overrides WHERE season=? AND round_number=? AND mode='closed'
                        """, (season, number)).fetchone()
                        if not manual_close:
                            for table in ("round_teams", "scoring_rounds"):
                                connection.execute(f"DELETE FROM {table} WHERE season=? AND round_number=?", (season, number))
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
                    # A round first discovered after all matches finished cannot
                    # acquire today's lineup, even if its transfer window remains closed.
                    connection.execute("""
                        INSERT INTO scoring_rounds VALUES (?, ?) ON CONFLICT DO NOTHING
                    """, (season, number))
                    reopen_at = (reported_finish if reported_finish is not None else now) + 7200
                connection.execute("""
                    INSERT INTO transfer_windows VALUES (?, ?, ?, ?)
                    ON CONFLICT(season, round_number) DO UPDATE SET
                        lock_at = excluded.lock_at, reopen_at = excluded.reopen_at
                """, (season, number, deadline, reopen_at))
            self._lock_due_rounds(connection, now)
            if fixtures is not None:
                old_schedule = {fixture: (kickoff, status) for fixture, kickoff, status in connection.execute(
                    "SELECT fixture_id, kickoff, status FROM scheduled_fixtures WHERE season = ?", (season,))}
                connection.executemany("INSERT OR IGNORE INTO recommendation_fixture_updates VALUES (?)", [
                    (row[0],) for row in fixtures
                    if row[0] in old_schedule and row[6] in ("POSTPONED", "SCHEDULED")
                    and (row[3], row[6]) != old_schedule[row[0]]
                ])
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

    def record_fixture(self, fixture_id, season, round_number, player_points, player_details=None, *, verification=None):
        validate_round(season, round_number)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            if self.scoring and player_details:
                original_ids = player_details.keys()
                player_details = self.scoring.apply(connection, fixture_id, player_details)
                player_points = {player: value for player, value in player_points.items() if player not in original_ids}
                player_points.update({player: row["total_points"] for player, row in player_details.items()
                                      if "total_points" in row})
            if connection.execute(
                "SELECT 1 FROM scoring_rounds WHERE season = ? AND round_number = ?",
                (season, round_number),
            ).fetchone() is None:
                raise ValueError("Lock the round before importing its matches.")
            previous = connection.execute("SELECT season, round_number, player_points, player_details FROM scored_fixtures WHERE fixture_id=?", (fixture_id,)).fetchone()
            if previous and previous[:2] != (season, round_number):
                raise ValueError("The fixture is already assigned to a different season or round.")
            old_points = json.loads(previous[2]) if previous else {}
            old_details = json.loads(previous[3]) if previous and previous[3] else {}
            if verification is not None:
                player_points = self._merge_verified_players(old_points, player_points, verification)
                player_details = self._merge_verified_players(old_details, player_details, verification)
            def snapshot(points, details):
                return {key: {**(details or {}).get(key, {}), 'total_points': value} for key, value in points.items()}
            self._record_score_review(connection, fixture_id, 'league', snapshot(old_points, old_details) if previous else None,
                                      snapshot(player_points, player_details))
            connection.execute("""
                INSERT INTO scored_fixtures (fixture_id, season, round_number, player_points, player_details)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(fixture_id) DO UPDATE SET season = excluded.season,
                    round_number = excluded.round_number, player_points = excluded.player_points,
                    player_details = excluded.player_details
            """, (fixture_id, season, round_number, json.dumps(player_points),
                  json.dumps(player_details) if player_details is not None else None))
            self._finish_score_verification(connection, fixture_id, verification)

            if player_details and (player_details != old_details or player_points != old_points):
                connection.execute("INSERT OR IGNORE INTO recommendation_fixture_updates VALUES (?)", (fixture_id,))

    def pending_score_fixtures(self, season):
        """List finished games requiring a scoring import for an existing frozen lineup."""
        with closing(sqlite3.connect(self.path)) as connection:
            return [row[0] for row in connection.execute("""
                SELECT fixture.fixture_id FROM scheduled_fixtures AS fixture
                LEFT JOIN scored_fixtures AS score ON score.fixture_id = fixture.fixture_id
                WHERE fixture.season = ? AND fixture.status = 'FINISHED'
                  AND score.player_details IS NULL
                  AND NOT EXISTS (SELECT 1 FROM pending_score_verification q WHERE q.fixture_id=fixture.fixture_id)
                  AND (EXISTS (SELECT 1 FROM pricing_start p WHERE p.season=fixture.season
                               AND fixture.round_number>=p.first_round) OR EXISTS (SELECT 1 FROM round_teams AS team
                              WHERE team.season = fixture.season AND team.round_number = fixture.round_number))
                ORDER BY fixture.round_number DESC, fixture.kickoff
            """, (season,))]

    def last_verified_standings(self, season):
        with closing(sqlite3.connect(self.path)) as connection:
            row = connection.execute("SELECT standings FROM verified_league_standings WHERE season = ?",
                                     (season,)).fetchone()
        return json.loads(row[0]) if row else []

    def save_verified_standings(self, season, standings, verified_at):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("""
                INSERT INTO verified_league_standings VALUES (?, ?, ?)
                ON CONFLICT(season) DO UPDATE SET standings=excluded.standings, verified_at=excluded.verified_at
                WHERE excluded.verified_at >= verified_league_standings.verified_at
            """, (season, json.dumps(standings, ensure_ascii=False), verified_at))

    def finished_standings_fixtures(self, season):
        with closing(sqlite3.connect(self.path)) as connection:
            return connection.execute("""
                SELECT home, away, home_score, away_score FROM scheduled_fixtures
                WHERE season = ? AND status = 'FINISHED' AND home_score IS NOT NULL AND away_score IS NOT NULL
            """, (season,)).fetchall()

    @staticmethod
    def _display_round(connection, season, now, fallback):
        window_check_at = None
        has_windows = connection.execute(
            "SELECT 1 FROM effective_transfer_windows WHERE season = ? LIMIT 1", (season,)
        ).fetchone()
        active = connection.execute("""
            SELECT round_number, reopen_at FROM effective_transfer_windows
            WHERE season = ? AND lock_at <= ? AND (reopen_at IS NULL OR reopen_at > ?)
            ORDER BY lock_at DESC, round_number DESC LIMIT 1
        """, (season, now, now)).fetchone()
        if active:
            window_check_at = active[1] if active[1] is not None else now + 60
        else:
            window_check_at = connection.execute(
                "SELECT MIN(lock_at) FROM effective_transfer_windows WHERE season = ? AND lock_at > ?",
                (season, now),
            ).fetchone()[0]
        completed = connection.execute("""
            SELECT round_number FROM scheduled_fixtures WHERE season = ?
            GROUP BY round_number HAVING SUM(status != 'FINISHED') = 0
            ORDER BY MAX(kickoff) DESC, round_number DESC LIMIT 1
        """, (season,)).fetchone()
        selected = active or completed
        if not has_windows:
            selected = connection.execute("""
                SELECT MAX(round_number) FROM (
                    SELECT round_number FROM scheduled_fixtures WHERE season = ? AND kickoff <= ?
                    UNION SELECT round_number FROM scored_fixtures WHERE season = ?
                )
            """, (season, now, season)).fetchone()
        return (selected[0] if selected and selected[0] is not None else fallback), window_check_at

    def round_player_points(self, season, player_id=None, now=None):
        """Base player points for the round selected by the transfer window."""
        now = time() if now is None else now
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("BEGIN")
            number, deadline = self._display_round(connection, season, now, 1)
            fixtures = connection.execute("""
                SELECT f.fixture_id, s.player_points, COALESCE(s.player_details, p.details)
                FROM scheduled_fixtures f
                LEFT JOIN scored_fixtures s USING (fixture_id)
                LEFT JOIN profile_fixture_scores p USING (fixture_id)
                WHERE f.season=? AND f.round_number=? AND f.status='FINISHED'
            """, (season, number)).fetchall()
            disputed = set(connection.execute("""
                SELECT q.fixture_id, q.player_id
                FROM pending_score_verification q JOIN scheduled_fixtures f USING (fixture_id)
                WHERE f.season=? AND f.round_number=?
            """, (season, number)))
        totals = defaultdict(int)
        quantities = dict.fromkeys(POINT_REASONS, 0)
        points = quantities.copy()
        for fixture, saved, raw_details in fixtures:
            details = json.loads(raw_details) if raw_details else {}
            scores = json.loads(saved) if saved is not None else {
                key: row["total_points"] for key, row in details.items() if "total_points" in row
            }
            if player_id is None:
                for key, score in scores.items():
                    if (fixture, key) not in disputed:
                        totals[key] += score
            elif player_id in scores and (fixture, player_id) not in disputed:
                totals[player_id] += scores[player_id]
                if player_id in details:
                    for key, (quantity, value) in match_point_items(details[player_id]).items():
                        quantities[key] += quantity
                        points[key] += value
        if player_id is None:
            return {"round": number, "points": dict(totals), "window_check_at": deadline}
        total = totals.get(player_id)
        rows = [{"reason": label, "quantity": quantities[key], "points": points[key]}
                for key, label in POINT_REASONS.items()]
        if total is not None and (difference := total - sum(points.values())):
            rows.append({"reason": "נקודות ללא פירוט מאומת", "quantity": None, "points": difference})
        return {"round": number, "total": total, "rows": rows if total is not None else [],
                "pending_verification": any(key == player_id for _, key in disputed)}

    def round_results(self, user_id, season, round_number=None, now=None):
        now = time() if now is None else now
        window_check_at = None
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("BEGIN")
            rounds = [row[0] for row in connection.execute("""
                SELECT round_number FROM scheduled_fixtures WHERE season = ?
                UNION SELECT round_number FROM scored_fixtures WHERE season = ?
                ORDER BY round_number
            """, (season, season))]
            if round_number is None:
                round_number, window_check_at = self._display_round(
                    connection, season, now, rounds[0] if rounds else 1)
            validate_round(season, round_number)
            fixtures = connection.execute("""
                SELECT fixture_id, kickoff, home, away, status, home_score, away_score
                FROM scheduled_fixtures
                WHERE season = ? AND round_number = ?
                ORDER BY kickoff IS NULL, kickoff, fixture_id
            """, (season, round_number)).fetchall()
            team = connection.execute("""
                SELECT player_ids, captain_id FROM round_teams
                WHERE season = ? AND round_number = ? AND user_id = ?
            """, (season, round_number, user_id)).fetchone()
            frozen = team is not None
            # Use the same imported fixtures as round_score and league_table, even
            # when the separate provider schedule has not yet synchronized.
            scored = connection.execute("""
                SELECT fixture_id, player_points, player_details FROM scored_fixtures
                WHERE season = ? AND round_number = ?
            """, (season, round_number)).fetchall() if frozen else []
            # A future round can preview the current saved squad until it is locked.
            already_locked = connection.execute("""
                SELECT 1 FROM scoring_rounds WHERE season = ? AND round_number = ?
                UNION ALL
                SELECT 1 FROM effective_transfer_windows WHERE season = ? AND round_number = ? AND lock_at <= ?
            """, (season, round_number, season, round_number, now)).fetchone() is not None
            if not frozen and not already_locked and fixtures and all(row[4] == "SCHEDULED" and row[1] is not None
                                                       and row[1] - 86400 > now for row in fixtures):
                team = connection.execute(
                    "SELECT player_ids, captain_id FROM user_teams WHERE user_id = ?", (user_id,)
                ).fetchone()

        player_ids = json.loads(team[0]) if team else []
        captain_id = team[1] if team else None
        player_events = {player: defaultdict(int) for player in player_ids}
        active_counts = {}
        for fixture_id, _, details in scored:
            if details is None:
                continue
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
                minutes = event.get("minutes")
                bonus = minutes_bonus(minutes) if type(minutes) is int else event.get("minutes_bonus", 0)
                if bonus == 1:
                    stats["bonus_60"] += 1
                elif bonus == 2:
                    stats["bonus_90"] += 1
                items = match_point_items(event)
                for key, old_unit in (("goals", 3), ("assists", 2)):
                    quantity, points = items[key]
                    if correction := points - quantity * old_unit:
                        stats[f"{key}_points_adjustment"] += correction
                for field in ("goals", "assists", "own_goals", "yellow_cards", "red_cards",
                              "second_yellow", "hat_trick_bonus", "clean_sheet_bonus",
                              "win_points", "save_points", "penalty_won_points",
                              "rating_points", "conceded_points"):
                    if event.get(field):
                        stats[field] += event[field]
            active_counts[fixture_id] = active_count
        matches = [
            {"home": home, "away": away, "kickoff": kickoff, "status": status,
             "score": [home_score, away_score],
             "active": active_counts.get(fixture_id) if status == "FINISHED" else None}
            for fixture_id, kickoff, home, away, status, home_score, away_score in fixtures
        ]
        scheduled_details_count = sum(match["active"] is not None for match in matches)
        points = self._lineup_points(team[0], captain_id, [row[1] for row in scored]) if scored else {}
        return {
            "round": round_number, "rounds": rounds, "matches": matches, "window_check_at": window_check_at,
            "players": [{"id": player, "points": points.get(player), "stats": dict(player_events[player])}
                        for player in player_ids],
            "captain_id": captain_id, "frozen": frozen, "details_count": len(active_counts),
            "scheduled_details_count": scheduled_details_count,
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
