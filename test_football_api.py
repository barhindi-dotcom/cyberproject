import io
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from football_api import FootballAPI, FootballAPIError


# Synthetic rows based on the public fixture documentation.
FIXTURE = {"id": "match_123", "status": "FINISHED", "kickoffUtc": "2026-08-22T18:00:00Z"}


class FootballAPITests(unittest.TestCase):
    def setUp(self):
        with patch.dict("os.environ", {"GOAL_API_KEY": "test-placeholder"}):
            self.api = FootballAPI(timeout=3)
        opener = patch.object(self.api._opener, "open")
        self.open = opener.start()
        self.addCleanup(opener.stop)

    def respond(self, payload):
        self.open.return_value = io.BytesIO(json.dumps(payload).encode("utf-8"))

    def test_fixture_page_normalizes_and_deduplicates_in_one_request(self):
        equivalent = dict(FIXTURE, status="finished", kickoffUtc="2026-08-22T21:00:00+03:00")
        pagination = {"hasMore": True, "limit": 2, "offset": 4}
        self.respond({"success": True, "data": [FIXTURE, equivalent], "pagination": pagination})
        page = self.api.league_fixtures("league_1", limit=2, offset=4)
        self.assertEqual(page, {
            "data": [{
                "id": "match_123",
                "status": "FINISHED",
                "kickoff_utc": datetime(2026, 8, 22, 18, tzinfo=timezone.utc),
            }],
            "pagination": pagination,
        })
        self.open.assert_called_once()
        request = self.open.call_args.args[0]
        self.assertEqual(request.full_url, FootballAPI.BASE_URL + "/leagues/league_1/fixtures?limit=2&offset=4")
        self.assertEqual(self.open.call_args.kwargs["timeout"], 3)

    def test_conflicting_fixture_rows_fail(self):
        self.respond({"success": True, "data": [FIXTURE, dict(FIXTURE, status="LIVE")]})
        with self.assertRaisesRegex(FootballAPIError, "Conflicting"):
            self.api.league_fixtures(1)

    def test_missing_or_timezone_free_kickoff_fails(self):
        for row in ({"id": 1, "status": "LIVE"}, dict(FIXTURE, kickoffUtc="2026-08-22T18:00:00")):
            with self.subTest(row=row):
                self.respond({"success": True, "data": [row]})
                with self.assertRaisesRegex(FootballAPIError, "invalid fixture fields"):
                    self.api.league_fixtures(1)

    def test_events_preserve_provider_payload(self):
        payload = {"success": True, "data": []}
        self.respond(payload)
        self.assertEqual(self.api.fixture_events(123), payload)
        self.assertTrue(self.open.call_args.args[0].full_url.endswith("/fixtures/123/events"))

    def test_invalid_inputs_make_no_request(self):
        with self.assertRaises(ValueError):
            self.api.fixture_events("../events")
        with self.assertRaises(ValueError):
            self.api.league_fixtures(1, offset=-1)
        self.open.assert_not_called()

    def test_rate_limit_is_reported_without_retry_or_body(self):
        self.open.side_effect = HTTPError(None, 429, "private detail", None, io.BytesIO(b"private detail"))
        with self.assertRaisesRegex(FootballAPIError, "^GOAL API request limit reached"):
            self.api.fixture_events(1)
        self.open.assert_called_once()

    def test_timeout_is_reported(self):
        self.open.side_effect = URLError(TimeoutError("private detail"))
        with self.assertRaisesRegex(FootballAPIError, "^GOAL API request timed out"):
            self.api.fixture_events(1)

    def test_invalid_json_and_api_failure_are_reported(self):
        self.open.return_value = io.BytesIO(b"<html>")
        with self.assertRaisesRegex(FootballAPIError, "invalid JSON"):
            self.api.fixture_events(1)
        self.respond({"success": False, "data": None, "message": "private detail"})
        with self.assertRaisesRegex(FootballAPIError, "did not contain successful data"):
            self.api.fixture_events(1)

    def test_missing_secret_is_reported_before_any_request(self):
        with patch.dict("os.environ", {"GOAL_API_KEY": ""}):
            with self.assertRaisesRegex(FootballAPIError, "GOAL_API_KEY is missing"):
                FootballAPI()
