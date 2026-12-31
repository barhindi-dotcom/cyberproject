import json
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from database import Database
from player_profile import read_player_profile
from sports_api_pro import SportsAPIProRateLimit
from statistics_sync import StatisticsSync


class StatisticsSyncTests(unittest.TestCase):
    def test_basic_history_counts_separately_and_does_not_overwrite_advanced_data(self):
        with TemporaryDirectory() as directory:
            db = Database(Path(directory) / "test.sqlite3")
            db.discover_statistics_matches(96740, [{"id": 1}], 100)
            db.save_player_match_statistics(96740, 1, {123: {"source": "GOAL API", "minutesPlayed": 90}}, replace=False)
            self.assertEqual(db.statistics_season_coverage(96740), {"finished_matches": 1, "received_matches": 1, "advanced_matches": 0})
            db.save_player_match_statistics(96740, 1, {123: {"minutesPlayed": 90, "totalShots": 2}})
            db.save_player_match_statistics(96740, 1, {123: {"source": "GOAL API", "minutesPlayed": 90}}, replace=False)
            self.assertEqual(db.statistics_season_coverage(96740)["advanced_matches"], 1)
            self.assertEqual(db.get_player_match_statistics(96740, 123)[0]["statistics"]["totalShots"], 2)

    def test_full_history_supersedes_older_incomplete_season_snapshot(self):
        with TemporaryDirectory() as directory:
            db = Database(Path(directory) / "test.sqlite3")
            db.discover_statistics_matches(96740, [{"id": 1}, {"id": 2}], 100)
            db.save_player_season_statistics(96740, 123, {"appearances": 1, "goals": 1})
            db.save_player_match_statistics(96740, 1, {123: {"minutesPlayed": 90, "goals": 1}})
            db.save_player_match_statistics(96740, 2, {123: {"minutesPlayed": 45, "goals": 2}})
            profile = read_player_profile(db, "2026/2027", 96740, "goal123", 123, "FWD")
            self.assertEqual(profile["status"], "history")
            self.assertEqual(profile["statistics"]["goals"], 3)
            db.discover_statistics_matches(96740, [{"id": 3}], 101)
            profile = read_player_profile(db, "2026/2027", 96740, "goal123", 123, "FWD")
            self.assertEqual(profile["status"], "season")
            self.assertEqual(profile["coverage"], {"finished_matches": 3, "received_matches": 2, "advanced_matches": 2})

    def test_resume_quota_and_cache_updates(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "test.sqlite3"
            mapping = root / "mapping.json"
            mapping.write_text(json.dumps({"season": "2026/2027", "season_id": 96740,
                "players": [{"status": "verified", "sports_player_id": 123},
                            {"status": "unverified", "sports_player_id": None}]}), encoding="utf-8")
            api = Mock(SEASON_ID=96740)
            api.finished_matches.return_value = [{"id": 456, "status": {"type": "finished"},
                                                  "roundInfo": {"round": 14}, "startTimestamp": 1797800000},
                                                  {"id": 999, "status": {"type": "inprogress"}}]
            api.match_lineups.return_value = {"confirmed": True, "home": {"players": [
                {"player": {"id": 123}, "substitute": False, "statistics": {"minutesPlayed": 90, "goals": 1}},
                {"player": {"id": 124}, "substitute": True, "statistics": {"totalShots": 0}}]}, "away": {"players": []}}
            api.player_statistics.return_value = {"goals": 1, "appearances": 1}
            now = 1797850000
            sync = StatisticsSync(Database(path), api, "2026/2027", mapping)
            sync.setup(now)
            self.assertEqual(sync.step(now), "discovery")
            self.assertEqual(sync.database.statistics_season_coverage(96740), {"finished_matches": 1, "received_matches": 0, "advanced_matches": 0})
            self.assertIsNone(sync.step(now + 1))
            sync = StatisticsSync(Database(path), api, "2026/2027", mapping)
            sync.setup(now + 12)
            self.assertEqual(sync.step(now + 12), "match")
            self.assertEqual(sync.database.statistics_season_coverage(96740), {"finished_matches": 1, "received_matches": 1, "advanced_matches": 1})
            self.assertEqual(sync.step(now + 24), "player")
            self.assertEqual(sync.database.get_player_season_statistics(96740, 123)["statistics"]["goals"], 1)
            self.assertEqual(len(sync.database.get_player_match_statistics(96740, 123)), 1)
            self.assertEqual(sync.database.get_player_match_statistics(96740, 123)[0]["round_number"], 14)
            api.match_lineups.assert_called_once_with(456)
            api.player_statistics.assert_called_once_with(123)
            api.finished_matches.side_effect = SportsAPIProRateLimit(now + 40000)
            self.assertEqual(sync.step(now + 21600), "rate_limited")
            another = StatisticsSync(Database(path), api, "2026/2027", mapping)
            self.assertIsNone(another.step(now + 21612))
            self.assertEqual(api.finished_matches.call_count, 2)

    def test_daily_budget_is_persistent_and_resets(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "test.sqlite3"
            db = Database(path)
            now = 1797850000
            db.enqueue_statistics_jobs(96740, "player", [1, 2], now)
            self.assertIsNotNone(db.claim_statistics_job(96740, now, daily_limit=1))
            self.assertIsNone(Database(path).claim_statistics_job(96740, now + 12, daily_limit=1))
            self.assertIsNotNone(Database(path).claim_statistics_job(96740, now + 86400, daily_limit=1))

    def test_reserve_applies_only_to_quota_days_with_league_fixtures(self):
        with TemporaryDirectory() as directory:
            db = Database(Path(directory) / "test.sqlite3")
            api = Mock(SEASON_ID=96740)
            api.finished_matches.return_value = []
            sync = StatisticsSync(db, api, "2026/2027")
            start = datetime(2026, 12, 31, tzinfo=timezone.utc)
            now = start.timestamp()
            db.enqueue_statistics_jobs(96740, "discovery", [0], now)
            with closing(sqlite3.connect(db.path)) as connection, connection:
                connection.execute("INSERT INTO scheduled_fixtures VALUES (?,?,?,?,?,?,?,?,?)",
                                   ("fixture", "2026/2027", 16, now + 3600, "Home", "Away", "SCHEDULED", None, None))
                connection.execute("INSERT INTO sports_statistics_budget VALUES (1, ?, 75, ?)",
                                   (start.date().isoformat(), now))
            self.assertIsNone(sync.step(now))
            api.finished_matches.assert_not_called()
            with closing(sqlite3.connect(db.path)) as connection, connection:
                connection.execute("UPDATE scheduled_fixtures SET status='FINISHED'")
            self.assertIsNone(sync.step(now + 7200))
            with closing(sqlite3.connect(db.path)) as connection, connection:
                connection.execute("UPDATE scheduled_fixtures SET status='POSTPONED'")
            self.assertEqual(sync.step(now + 7212), "discovery")
            api.finished_matches.assert_called_once_with(0)
            with closing(sqlite3.connect(db.path)) as connection, connection:
                connection.execute("UPDATE sports_statistics_budget SET requests=100")
            self.assertIsNone(sync.step(now + 30000))

    def test_finished_goal_match_triggers_discovery_before_periodic_refresh(self):
        with TemporaryDirectory() as directory:
            db = Database(Path(directory) / "test.sqlite3")
            now = 1797850000
            db.enqueue_statistics_jobs(96740, "discovery", [0], now)
            db.signal_finished_statistics_matches(96740, "2026/2027", now)
            self.assertIsNotNone(db.claim_statistics_job(96740, now))
            db.reschedule_statistics_job(96740, "discovery", 0, now + 21600, now)
            with closing(sqlite3.connect(db.path)) as connection, connection:
                connection.execute("INSERT INTO scheduled_fixtures VALUES (?,?,?,?,?,?,?,?,?)",
                                   ("fixture", "2026/2027", 1, now, "Home", "Away", "FINISHED", 1, 0))
            db.signal_finished_statistics_matches(96740, "2026/2027", now + 60)
            self.assertIsNotNone(db.claim_statistics_job(96740, now + 60))

    def test_requested_profile_has_priority_without_extra_request_budget(self):
        with TemporaryDirectory() as directory:
            db = Database(Path(directory) / "test.sqlite3")
            now = 1797850000
            db.enqueue_statistics_jobs(96740, "match", [456], now)
            db.enqueue_statistics_jobs(96740, "player", [123], now)
            db.prioritize_profile_statistics(96740, 123, now)
            self.assertEqual(db.claim_statistics_job(96740, now), ("match", 456))
            self.assertIsNone(db.claim_statistics_job(96740, now + 1))
            db.reschedule_statistics_job(96740, "match", 456, now + 86400, now)
            self.assertEqual(db.claim_statistics_job(96740, now + 12), ("player", 123))
