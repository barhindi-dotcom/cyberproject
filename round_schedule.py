"""Synchronize GOAL API league fixtures and control transfer windows."""

import json
from datetime import datetime
from pathlib import Path
from time import time


def utc_timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Fixture timestamp is missing.")
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if timestamp.utcoffset() is None:
        raise ValueError("Fixture timestamp has no UTC offset.")
    return timestamp.timestamp()


def apply_confirmed_postponements(fixtures):
    notice = json.loads(Path(__file__).with_name("confirmed_postponements.json").read_text(encoding="utf-8"))
    normalized = []
    for row in fixtures:
        original = notice["original_kickoffs"].get(row.get("id"))
        if (original and row.get("leagueYear") == notice["season"]
                and str(row.get("matchRound")) == str(notice["round"])):
            status, kickoff = row.get("matchStatus"), row.get("kickoffUtc")
            if status == "POSTPONED" or (status == "SCHEDULED" and
                                         (not kickoff or utc_timestamp(kickoff) == utc_timestamp(original))):
                row = {**row, "matchStatus": "POSTPONED", "kickoffUtc": None}
        normalized.append(row)
    return normalized


def round_windows(fixtures, season, now):
    """Group the verified 14-club league schedule into round windows."""
    rounds = {}
    seen = set()
    for fixture in fixtures:
        if fixture.get("leagueYear") != season:
            continue
        fixture_id = fixture.get("id")
        number = str(fixture.get("matchRound", ""))
        if not fixture_id or fixture_id in seen or not number.isdecimal():
            raise ValueError("Invalid or duplicate league fixture.")
        seen.add(fixture_id)
        rounds.setdefault(int(number), []).append(fixture)

    if not set(range(1, 27)).issubset(rounds):
        raise ValueError("The season schedule is incomplete.")
    windows = []
    for number, matches in sorted(rounds.items()):
        if len(matches) != 7:
            raise ValueError(f"Round {number} does not contain seven fixtures.")
        kickoffs = []
        complete = True
        final_observations = []
        for match in matches:
            status = match.get("matchStatus")
            if not isinstance(status, str) or not status:
                raise ValueError("Fixture status is missing.")
            if status == "POSTPONED":
                complete = False
                continue
            if match.get("kickoffUtc"):
                kickoffs.append(utc_timestamp(match["kickoffUtc"]))
            elif status != "POSTPONED":
                raise ValueError("Fixture kickoff is missing.")
            if status == "FINISHED":
                observed = match.get("clockUpdatedAt")
                if observed:
                    final_observations.append(min(now, utc_timestamp(observed)))
            else:
                complete = False
        if not kickoffs:
            continue
        reported_finish = None
        if complete and len(final_observations) == len(matches):
            reported_finish = max(max(kickoffs), max(final_observations))
        windows.append((number, min(kickoffs) - 86400, complete, reported_finish))
    return windows


def final_score(row, side):
    value = row.get(side + "TeamFtScore")
    if value is None or row.get("matchStatus") != "FINISHED":
        return None
    return int(value) if str(value).isdecimal() else None


class RoundSchedule:
    def __init__(self, database, season, league_id):
        self.database = database
        self.season = season
        self.league_id = league_id

    def refresh(self, api):
        fixtures = []
        offset = 0
        for _ in range(5):
            page = api.league_fixture_page(self.league_id, limit=100, offset=offset)
            rows = page.get("data")
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ValueError("Invalid fixture list.")
            fixtures.extend(rows)
            pagination = page.get("pagination")
            if not isinstance(pagination, dict):
                raise ValueError("Missing fixture pagination.")
            if any(str(row.get("leagueYear", "")) < self.season for row in rows):
                break
            if pagination.get("hasMore") is False:
                break
            if not rows or pagination.get("hasMore") is not True:
                raise ValueError("Invalid fixture pagination.")
            offset += len(rows)
        else:
            raise ValueError("Season fixture pagination limit reached.")
        now = time()
        fixtures = apply_confirmed_postponements(fixtures)
        windows = round_windows(fixtures, self.season, now)
        schedule = [
            (row["id"], self.season, int(row["matchRound"]),
             utc_timestamp(row["kickoffUtc"]) if row.get("kickoffUtc") else None,
             str(row.get("homeTeamName") or "Unknown")[:64],
             str(row.get("awayTeamName") or "Unknown")[:64], row["matchStatus"],
             final_score(row, "home"), final_score(row, "away"))
            for row in fixtures if row.get("leagueYear") == self.season
        ]
        self.database.update_transfer_windows(self.season, windows, now, fixtures=schedule)
