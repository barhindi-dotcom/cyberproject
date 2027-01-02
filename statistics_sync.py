"""Background, quota-aware synchronization of SportsAPIPro statistics."""

import json
from pathlib import Path
from time import time

from sports_api_pro import SportsAPIProError, SportsAPIProRateLimit, SportsAPIProReserved, match_player_statistics


class StatisticsSync:
    DISCOVERY_INTERVAL = 6 * 3600
    PLAYER_INTERVAL = 7 * 86400
    MATCH_INTERVAL = 30 * 86400
    DAILY_LIMIT = 100

    def __init__(self, database, api, season, mapping_path=None):
        self.database = database
        self.api = api
        self.season = season
        self.season_id = api.SEASON_ID
        path = Path(mapping_path) if mapping_path else Path(__file__).with_name("sports_player_mapping.json")
        mapping = json.loads(path.read_text(encoding="utf-8"))
        if mapping["season"] != season or mapping["season_id"] != self.season_id:
            raise ValueError("SportsAPIPro statistics mapping is for a different season.")
        self.player_ids = {row["sports_player_id"] for row in mapping["players"] if row["status"] == "verified"}

    def setup(self, now=None):
        now = time() if now is None else now
        self.database.enqueue_statistics_jobs(self.season_id, "discovery", [0], now)
        self.database.enqueue_statistics_jobs(self.season_id, "player", sorted(self.player_ids), now)

    def step(self, now=None):
        """Process at most one provider request. Jobs and quota survive a restart."""
        now = time() if now is None else now
        self.player_ids.update(row["sports_id"] for row in self.database.catalog_players(self.season) if row["sports_id"] is not None)
        self.database.signal_finished_statistics_matches(self.season_id, self.season, now)
        daily_limit = self.DAILY_LIMIT - self.database.sports_request_reserve(self.season, now)
        job = self.database.claim_statistics_job(self.season_id, now, daily_limit)
        if job is None:
            return None
        kind, target = job
        try:
            if kind == "discovery":
                matches = self.api.finished_matches(target)
                finished = [row for row in matches if row.get("status", {}).get("type") == "finished"]
                self.database.discover_statistics_matches(self.season_id, finished, now)
                if len(matches) >= 30 and target < 6:
                    self.database.enqueue_statistics_jobs(self.season_id, "discovery", [target + 1], now)
                    self.database.reschedule_statistics_job(self.season_id, "discovery", target + 1, now)
                due = now + self.DISCOVERY_INTERVAL if target == 0 else now + self.MATCH_INTERVAL
            elif kind == "match":
                lineup = self.api.match_lineups(target)
                if lineup.get("confirmed") is not True:
                    raise ValueError("Match lineups are not confirmed.")
                self.database.save_catalog_sports_lineup(self.season_id, target, lineup)
                players = match_player_statistics(lineup)
                self.database.save_player_match_statistics(self.season_id, target, players)
                self.database.prioritize_season_statistics(self.season_id, self.player_ids & players.keys(), now)
                due = now + self.MATCH_INTERVAL
            elif kind == "player":
                if target not in self.player_ids:
                    # A mapping can be removed while queued in an older database.
                    due = now + self.MATCH_INTERVAL
                else:
                    stats = self.api.player_statistics(target)
                    self.database.save_player_season_statistics(self.season_id, target, stats)
                    due = now + self.PLAYER_INTERVAL
            else:
                raise ValueError("Unknown statistics job.")
        except SportsAPIProRateLimit as error:
            retry_at = max(now + 60, error.retry_at or 0)
            self.database.pause_statistics_requests(retry_at)
            self.database.reschedule_statistics_job(self.season_id, kind, target, retry_at)
            return "rate_limited"
        except SportsAPIProReserved:
            self.database.reschedule_statistics_job(self.season_id, kind, target, now + 60)
            return "reserved"
        except SportsAPIProError as error:
            retry_at = now + (self.PLAYER_INTERVAL if error.status_code == 404 and kind == "player" else 3600)
            if error.status_code in (401, 403):
                self.database.pause_statistics_requests(retry_at)
            self.database.reschedule_statistics_job(self.season_id, kind, target, retry_at)
            return "retry"
        except (ValueError, KeyError, TypeError, AttributeError):
            self.database.reschedule_statistics_job(self.season_id, kind, target, now + 3600)
            return "retry"
        self.database.reschedule_statistics_job(self.season_id, kind, target, due, now)
        return kind
