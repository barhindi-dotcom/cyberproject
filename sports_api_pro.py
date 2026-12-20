"""Server-side access to SportsAPIPro Football V2 statistics."""

import json
import os
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class SportsAPIProError(Exception):
    """A provider failure safe to report without exposing credentials."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class SportsAPIPro:
    BASE_URL = "https://api.sportsapipro.com/v2/football"
    LEAGUE_ID = 266
    SEASON_ID = 96740  # Israeli Premier League 2026/27
    CREDENTIAL_SERVICE = "Fantasy XI SportsAPIPro"

    def __init__(self, timeout=10):
        self._timeout = timeout
        self._opener = build_opener(_NoRedirect())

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

    def _get(self, path):
        request = Request(self.BASE_URL + path, headers={
            "x-api-key": self._api_key(),
            "User-Agent": "FantasyXI/1.0",
            "Accept": "application/json",
        })
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                payload = json.load(response)
        except HTTPError as error:
            error.close()
            if error.code == 429:
                raise SportsAPIProError("SportsAPIPro request limit reached.") from None
            if error.code in (401, 403):
                raise SportsAPIProError("SportsAPIPro access denied. Check the server credentials.") from None
            raise SportsAPIProError(f"SportsAPIPro returned HTTP {error.code}.") from None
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
