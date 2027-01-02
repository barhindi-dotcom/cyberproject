"""Server-side access to SportsAPIPro Football V2 statistics."""

import json
import os
from contextvars import ContextVar
from datetime import datetime, timezone
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from threading import Lock
from time import time

from api_monitor import observe_provider


scoring_priority = ContextVar("sports_scoring_priority", default=False)


class SportsAPIProError(Exception):
    """A provider failure safe to report without exposing credentials."""

    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class SportsAPIProRateLimit(SportsAPIProError):
    def __init__(self, retry_at=None):
        super().__init__("SportsAPIPro request limit reached.", 429)
        self.retry_at = retry_at


class SportsAPIProReserved(SportsAPIProError):
    """Background work paused to keep requests available for scoring."""


def match_player_statistics(lineup):
    players = {}
    for side in ("home", "away"):
        for row in lineup[side]["players"]:
            stats = row.get("statistics") or {}
            if not isinstance(stats, dict):
                raise ValueError("Invalid match statistics.")
            minutes = stats.get("minutesPlayed")
            if type(minutes) is int and (minutes > 0 or minutes == 0 and row.get("played") is True):
                player_id = row["player"]["id"]
                if type(player_id) is not int or player_id <= 0 or player_id in players:
                    raise ValueError("Invalid or duplicate match player ID.")
                players[player_id] = stats
            elif row.get("played") is True or row.get("substitute") is False:
                raise ValueError("Statistics are missing for a player who appeared.")
    if not players:
        raise ValueError("Missing match statistics.")
    return players


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def normalize_league_standings(rows, season_id):
    fields = ("position", "teamId", "played", "won", "drawn", "lost", "goalsFor", "goalsAgainst", "points")
    try:
        table = [{**{field: row[field] for field in fields}, "teamName": row.get("teamName", str(row["teamId"])),
                  "updatedAt": row.get("updatedAt"),
                  **({"goalDifference": row["goalDifference"]} if "goalDifference" in row else {})} for row in rows]
        if any(type(row[field]) is not int for row in table for field in fields):
            raise ValueError
        table.sort(key=lambda row: row["position"])
        if ([row["position"] for row in table] != list(range(1, 15))
                or len({row["teamId"] for row in table}) != 14):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise SportsAPIProError("SportsAPIPro did not return a complete league table.") from None

    # The 2026/27 disciplinary deduction is missing from some provider snapshots.
    tiberias = next((row for row in table if row["teamId"] == 61702), None)
    if season_id == 96740 and tiberias and tiberias["points"] == 3 * tiberias["won"] + tiberias["drawn"]:
        tiberias["points"] -= 9
        table.remove(tiberias)

        def order(row):
            return row["points"], row["goalsFor"] - row["goalsAgainst"], row["goalsFor"]

        index = next((index for index, row in enumerate(table) if order(tiberias) > order(row)), len(table))
        table.insert(index, tiberias)
        for position, row in enumerate(table, 1):
            row["position"] = position
    return table


class SportsAPIPro:
    BASE_URL = "https://api.sportsapipro.com/v2/football"
    LEAGUE_ID = 266
    SEASON_ID = 96740  # Israeli Premier League 2026/27
    CREDENTIAL_SERVICE = "Fantasy XI SportsAPIPro"

    def __init__(self, timeout=10):
        self._timeout = timeout
        self._opener = build_opener(_NoRedirect())
        self.observer = None
        self.request_reserve = None
        self._request_lock = Lock()
        self._quota = None

    @classmethod
    def _api_key(cls):
        key = os.environ.get("SPORTSAPIPRO_API_KEY", "").strip()
        if not key:
            try:
                import keyring
                key = (keyring.get_password(cls.CREDENTIAL_SERVICE, "api_key") or "").strip()
            except Exception:
                raise SportsAPIProError("Could not read SportsAPIPro credentials.") from None
        if not key or not key.isascii() or not key.isprintable():
            raise SportsAPIProError("SportsAPIPro API key is missing or invalid.")
        return key

    @staticmethod
    def _id(value):
        if type(value) is not int or value <= 0:
            raise ValueError("Invalid SportsAPIPro ID.")
        return value

    @staticmethod
    def _quota_values(remaining, limit, reset):
        try:
            if type(remaining) not in (int, str) or type(limit) not in (int, str):
                return None
            remaining, limit = int(remaining), int(limit)
            if not 0 <= remaining <= limit or limit <= 0:
                return None
            timestamp = datetime.fromisoformat(reset.replace("Z", "+00:00"))
            if timestamp.utcoffset() is None:
                return None
            return remaining, limit, timestamp.timestamp()
        except (ValueError, TypeError, AttributeError, OverflowError, OSError):
            return None

    def _get(self, path):
        with self._request_lock:
            now = time()
            if self._quota and self._quota[2] <= now:
                self._quota = None
            if self.request_reserve is not None and path != "/status" and not scoring_priority.get():
                reserve = self.request_reserve(now)
                if reserve and self._quota is None:
                    self._request("/status", "quota")
                if reserve and (self._quota is None or self._quota[0] <= reserve):
                    raise SportsAPIProReserved("SportsAPIPro requests are reserved for scoring.")
            if path != "/status" and self._quota:
                remaining, limit, reset = self._quota
                self._quota = (max(0, remaining - 1), limit, reset)
            return self._request(path, "check" if path == "/status" else "request")

    def check_connection(self):
        self._get("/status")

    def _request(self, path, operation):
        with observe_provider(self.observer, operation, SportsAPIProError) as result:
            payload = self._read(path, result)
            if path == "/status":
                usage = payload.get("usage")
                if not isinstance(usage, dict):
                    raise SportsAPIProError("SportsAPIPro did not return its usage.")
                result["quota"] = self._quota_values(usage.get("remaining"), usage.get("daily_limit"), usage.get("reset_at"))
                if result["quota"] is None:
                    raise SportsAPIProError("SportsAPIPro returned invalid quota fields.")
                self._quota = result["quota"]
            return payload

    def _observe_headers(self, headers, result):
        if headers is not None:
            quota = self._quota_values(headers.get("x-ratelimit-remaining"), headers.get("x-ratelimit-limit"),
                                       headers.get("x-ratelimit-reset"))
            if quota is not None:
                result["quota"] = self._quota = quota

    def _read(self, path, result):
        request = Request(self.BASE_URL + path, headers={
            "x-api-key": self._api_key(),
            "User-Agent": "FantasyXI/1.0",
            "Accept": "application/json",
        })
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                self._observe_headers(getattr(response, "headers", None), result)
                payload = json.load(response)
        except HTTPError as error:
            self._observe_headers(error.headers, result)
            if error.code == 429:
                retry_at = None
                reset = error.headers.get("x-ratelimit-reset") if error.headers else None
                if reset:
                    try:
                        retry_at = datetime.fromisoformat(reset.replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
                    except ValueError:
                        pass
                error.close()
                raise SportsAPIProRateLimit(retry_at) from None
            error.close()
            if error.code in (401, 403):
                raise SportsAPIProError("SportsAPIPro access denied. Check the server credentials.", error.code) from None
            raise SportsAPIProError(f"SportsAPIPro returned HTTP {error.code}.", error.code) from None
        except (OSError, HTTPException) as error:
            if isinstance(error, TimeoutError) or (
                isinstance(error, URLError) and isinstance(error.reason, TimeoutError)
            ):
                raise SportsAPIProError("SportsAPIPro request timed out.") from None
            raise SportsAPIProError("Could not connect to or read from SportsAPIPro.") from None
        except (ValueError, RecursionError):
            raise SportsAPIProError("SportsAPIPro returned invalid JSON.") from None
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise SportsAPIProError("SportsAPIPro returned an unsuccessful response.")
        return payload

    @staticmethod
    def _field(payload, name, expected_type):
        value = payload.get(name)
        if not isinstance(value, expected_type):
            raise SportsAPIProError(f"SportsAPIPro response is missing valid {name}.")
        return value

    def seasons(self):
        payload = self._get(f"/tournaments/{self.LEAGUE_ID}/seasons")
        return self._field(payload, "seasons", list)

    def league_standings(self):
        payload = self._get(f"/tournament/{self.LEAGUE_ID}/season/{self.SEASON_ID}/standings")
        if str(payload.get("seasonId")) != str(self.SEASON_ID):
            raise SportsAPIProError("SportsAPIPro returned standings for a different season.")
        return normalize_league_standings(self._field(payload, "standings", list), self.SEASON_ID)

    def finished_matches(self, page=0):
        if type(page) is not int or page < 0:
            raise ValueError("Invalid SportsAPIPro page.")
        payload = self._get(f"/tournament/{self.LEAGUE_ID}/season/{self.SEASON_ID}/events/last/{page}")
        data = self._field(payload, "data", dict)
        return self._field(data, "events", list)

    def match_lineups(self, match_id):
        payload = self._get(f"/match/{self._id(match_id)}/lineups")
        data = self._field(payload, "data", dict)
        for side in ("home", "away"):
            self._field(self._field(data, side, dict), "players", list)
        return data

    def match_incidents(self, match_id):
        payload = self._get(f"/match/{self._id(match_id)}/incidents")
        return self._field(self._field(payload, "data", dict), "incidents", list)

    def player_statistics(self, player_id):
        payload = self._get(
            f"/players/{self._id(player_id)}/tournament/{self.LEAGUE_ID}/season/{self.SEASON_ID}/statistics"
        )
        data = self._field(payload, "data", dict)
        return self._field(data, "statistics", dict)
