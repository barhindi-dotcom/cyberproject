"""Server-side client for the documented GOAL API v1 endpoints."""

import json
import os
import re
from datetime import datetime, timezone
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from api_monitor import observe_provider
from match_minutes import MatchMinutesError, minutes_bonus, reconstruct_minutes
from match_scoring import MatchScoringError, score_match


class FootballAPIError(Exception):
    """A provider failure that can be reported without revealing request details."""

    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class FootballAPI:
    BASE_URL = "https://api.goal-api.com/v1"

    def __init__(self, timeout=10, observer=None):
        self._key = os.environ.get("GOAL_API_KEY", "").strip()
        if not self._key:
            raise FootballAPIError("GOAL_API_KEY is missing from the server environment.")
        self._timeout = timeout
        self._opener = build_opener(_NoRedirect())
        self.observer = observer

    @staticmethod
    def _id(value):
        if type(value) not in (int, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", str(value)):
            raise ValueError("Invalid GOAL API ID.")
        return str(value)

    def _get(self, path, params=None, *, operation="request"):
        with observe_provider(self.observer, operation, FootballAPIError):
            return self._read(path, params)

    def check_connection(self, league_id):
        self._get(f"/leagues/{self._id(league_id)}/teams", operation="check")

    def _read(self, path, params):
        url = self.BASE_URL + path
        if params:
            url += "?" + urlencode(params)
        request = Request(url, headers={
            "Authorization": "Bearer " + self._key,
            "Accept": "application/json",
        })
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                payload = json.load(response)
        except HTTPError as error:
            error.close()
            if error.code == 429:
                raise FootballAPIError("GOAL API request limit reached.", 429) from None
            raise FootballAPIError(f"GOAL API returned HTTP {error.code}.", error.code) from None
        except (OSError, HTTPException) as error:
            if isinstance(error, TimeoutError) or (
                isinstance(error, URLError) and isinstance(error.reason, TimeoutError)
            ):
                raise FootballAPIError("GOAL API request timed out.") from None
            raise FootballAPIError("Could not connect to or read from GOAL API.") from None
        except (ValueError, RecursionError):
            raise FootballAPIError("GOAL API returned invalid JSON.") from None

        if not isinstance(payload, dict) or payload.get("success") is not True or "data" not in payload:
            raise FootballAPIError("GOAL API response did not contain successful data.")
        return payload

    def league_teams(self, league_id):
        return self._get(f"/leagues/{self._id(league_id)}/teams")

    def league_standings(self, league_id, season):
        rows = self._get(f"/leagues/{self._id(league_id)}/standings")["data"]
        try:
            standings = [
                {"rank": int(row["overallLeaguePosition"]), "team": row["teamName"], "team_id": row["teamId"],
                 "played": int(row["overallLeaguePlayed"]), "wins": int(row["overallLeagueW"]),
                 "draws": int(row["overallLeagueD"]), "losses": int(row["overallLeagueL"]),
                 "scored": int(row["overallLeagueGF"]), "conceded": int(row["overallLeagueGA"]),
                 "points": int(row["overallLeaguePTS"]), "updated_at": row.get("updatedAt")}
                for row in rows if row.get("stageName") == "Current" and row["league"]["season"] == season
            ]
            standings.sort(key=lambda row: row["rank"])
            if ([row["rank"] for row in standings] != list(range(1, 15))
                    or len({row["team_id"] for row in standings}) != 14):
                raise ValueError
            return standings
        except (AttributeError, KeyError, TypeError, ValueError):
            raise FootballAPIError("GOAL API did not return a complete league table.") from None

    def team_players(self, team_id):
        return self._get(f"/teams/{self._id(team_id)}/players")

    def league_results(self, league_id):
        return self._get(f"/leagues/{self._id(league_id)}/results")

    def league_fixtures(self, league_id, *, limit=20, offset=0):
        """Read one page and preserve the provider's pagination information."""
        if type(limit) is not int or limit < 1 or type(offset) is not int or offset < 0:
            raise ValueError("Use a positive limit and a nonnegative offset.")
        payload = self.league_fixture_page(league_id, limit=limit, offset=offset)
        if not isinstance(payload["data"], list):
            raise FootballAPIError("GOAL API returned an invalid fixture list.")

        fixtures = {}
        for row in payload["data"]:
            fixture = self._normalize_fixture(row)
            previous = fixtures.get(fixture["id"])
            if previous is not None and previous != fixture:
                raise FootballAPIError("Conflicting rows for the same fixture ID.")
            fixtures[fixture["id"]] = fixture
        return {"data": list(fixtures.values()), "pagination": payload.get("pagination")}

    def league_fixture_page(self, league_id, *, limit=100, offset=0):
        return self._get(
            f"/leagues/{self._id(league_id)}/fixtures",
            {"limit": limit, "offset": offset},
        )

    def _normalize_fixture(self, row):
        try:
            fixture_id = self._id(row["id"])
            status = row["status"]
            kickoff = row["kickoffUtc"]
            if not isinstance(status, str) or not status.strip():
                raise ValueError
            if not isinstance(kickoff, str):
                raise ValueError
            kickoff = datetime.fromisoformat(kickoff.replace("Z", "+00:00"))
            if kickoff.utcoffset() is None:
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError):
            raise FootballAPIError("GOAL API returned invalid fixture fields.") from None
        return {
            "id": fixture_id,
            "status": status.strip().upper(),
            "kickoff_utc": kickoff.astimezone(timezone.utc),
        }

    def fixture_details(self, fixture_id):
        return self._get(f"/fixtures/{self._id(fixture_id)}")

    def fixture_lineups(self, fixture_id):
        return self._get(f"/fixtures/{self._id(fixture_id)}/lineups")

    def fixture_events(self, fixture_id):
        return self._get(f"/fixtures/{self._id(fixture_id)}/events")

    def fixture_cards(self, fixture_id):
        return self._get(f"/fixtures/{self._id(fixture_id)}/cards")

    def fixture_substitutions(self, fixture_id):
        return self._get(f"/fixtures/{self._id(fixture_id)}/substitutions")

    def fixture_minutes_bonuses(self, fixture_id):
        """Return minutes and bonus points by catalog player ID for a finished match."""
        details = self.fixture_details(fixture_id)["data"]
        if not isinstance(details, dict) or details.get("matchStatus") != "FINISHED":
            raise MatchMinutesError("Minutes bonuses require a finished match.")
        minutes = reconstruct_minutes(
            self.fixture_lineups(fixture_id)["data"],
            self.fixture_substitutions(fixture_id)["data"],
            self.fixture_cards(fixture_id)["data"],
        )
        return {
            player_id: {"minutes": value, "bonus": minutes_bonus(value)}
            for player_id, value in minutes.items()
        }

    def fixture_player_scores(self, fixture_id):
        """Return each player's points and scoring breakdown for one match."""
        _, scores = self.fixture_scoring_data(fixture_id)
        return scores

    def fixture_scoring_data(self, fixture_id):
        """Return fixture details and per-player scores from the same import."""
        details = self.fixture_details(fixture_id)["data"]
        if not isinstance(details, dict) or details.get("matchStatus") != "FINISHED":
            raise MatchScoringError("Scoring requires a finished match.")
        return details, score_match(
            details,
            self.fixture_lineups(fixture_id)["data"],
            self.fixture_substitutions(fixture_id)["data"],
            self.fixture_cards(fixture_id)["data"],
            self.fixture_events(fixture_id)["data"],
        )
