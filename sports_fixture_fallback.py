"""Recover missing GOAL match data from SportsAPIPro using verified identities."""

import json
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

from football_api import FootballAPIError
from match_scoring import MatchScoringError, score_match
from player_identity import verified_lineup_pairs, normalize_name


# Verified team IDs from the 2026/27 tournament and the GOAL catalog.
TEAM_IDS = {
    "cmri0gzppbwt7lb0714nsowou": 5204, "cmri0gzprbwt9lb07z57wk308": 5396,
    "cmri8ziijegzhlb073gyg77r4": 5198, "cmri8ziiqegzklb07hl0v66rk": 5202,
    "cmri8ziivegznlb07dc9yhsib": 5197, "cmri8zij8egzqlb07rmcsn1tq": 86406,
    "cmri8zijfegzulb07sw5dhx0h": 5199, "cmri8zijfegzvlb07v2njk69i": 5392,
    "cmri8zijmeh00lb07mpxotq0q": 5399, "cmri8zijneh01lb07dkj4w79n": 61702,
    "cmri8zijqeh04lb07xvl1wxoo": 5395, "cmri8zijweh08lb074t24rjps": 5201,
    "cmri8zkvkehv2lb0739gzhh3d": 7385, "cmri8zkvtehvalb07rhrw3xi7": 5333,
}
TEAM_NAMES = {normalize_name(name): number for name, number in (
    ("Beitar Jerusalem", 5204), ("Hapoel Tel Aviv", 5396), ("Maccabi Tel Aviv", 5198),
    ("Hapoel Be'er Sheva", 5202), ("H. Beer Sheva", 5202), ("Maccabi Haifa", 5197), ("Hapoel Jerusalem", 86406),
    ("Hapoel Petah Tikva", 5199), ("Hapoel Petach Tikva", 5199), ("Bnei Sakhnin", 5392),
    ("Sakhnin", 5392), ("Ironi Kiryat Shmona", 5399), ("Kiryat Shmona", 5399),
    ("Ironi Tiberias", 61702), ("Maccabi Netanya", 5395), ("Netanya", 5395),
    ("Hapoel Haifa", 5201), ("Hapoel Ramat Gan", 7385), ("Hap. Ramat Gan", 7385),
    ("Maccabi Petah Tikva", 5333), ("Maccabi Petach Tikva", 5333),
)}
POSITIONS = {"G": "Goalkeepers", "D": "Defenders", "M": "Midfielders", "F": "Forwards"}


def _clock(incident):
    minute, added = incident.get("time"), incident.get("addedTime", 0)
    if type(minute) is not int or not 0 <= minute <= 90 or type(added) is not int or not 0 <= added <= 99:
        raise MatchScoringError("Invalid SportsAPIPro incident clock.")
    return f"{minute}+{added}" if added else str(minute)


def adapt_match(lineups, incidents, identities):
    if lineups.get("confirmed") is not True:
        raise MatchScoringError("SportsAPIPro lineups are not confirmed.")
    adapted = {}
    player_sides = {}
    for side in ("home", "away"):
        adapted[side] = {"startingLineups": [], "substitutes": []}
        for row in lineups[side]["players"]:
            if not isinstance(row, dict) or not isinstance(row.get("player"), dict):
                raise MatchScoringError("Invalid SportsAPIPro lineup player.")
            player = row["player"]
            sports_id = player["id"]
            if sports_id not in identities:
                raise MatchScoringError("SportsAPIPro lineup contains an unverified player identity.")
            if type(row.get("substitute")) is not bool:
                raise MatchScoringError("SportsAPIPro lineup is missing player role.")
            group = "substitutes" if row["substitute"] else "startingLineups"
            player_sides[sports_id] = side
            adapted[side][group].append({"playerId": identities[sports_id], "playerKey": str(sports_id),
                                         "playerPosition": POSITIONS.get(row.get("position") or player.get("position"))})
    substitutions, cards, goals = [], [], []
    finished = False
    for row in incidents:
        if not isinstance(row, dict):
            raise MatchScoringError("Invalid SportsAPIPro incident.")
        kind = row.get("incidentType")
        if kind == "period" and row.get("text") == "FT":
            finished = True
        if kind not in ("substitution", "card", "goal") or row.get("rescinded") is True:
            continue
        if type(row.get("isHome")) is not bool:
            raise MatchScoringError("SportsAPIPro incident team is unknown.")
        side = "home" if row["isHome"] else "away"
        category = row.get("incidentClass")
        if kind == "substitution":
            if (category == "injury" and row.get("injury") is True and row.get("time") == 90
                    and not row.get("playerIn") and player_sides.get(row.get("playerOut", {}).get("id")) == side):
                substitutions.append({'team': side, 'time': _clock(row), 'exitPlayerId': str(row['playerOut']['id'])})
                continue
            substitutions.append({"team": side, "time": _clock(row),
                                  "substitutionPlayerId": f"{row['playerOut']['id']} | {row['playerIn']['id']}"})
        elif kind == "card":
            if row.get("manager") and not row.get("player"):
                continue
            if category not in ("yellow", "red", "yellowRed"):
                raise MatchScoringError("Unknown SportsAPIPro card type.")
            player = row.get("player", {})
            if not player.get("id"):
                raise MatchScoringError("Missing SportsAPIPro card identity.")
            card_types = ("yellow card", "red card") if category == "yellowRed" else (category + " card",)
            for card in card_types:
                cards.append({"card": card, "time": _clock(row), side + "PlayerId": str(player["id"])})
        else:
            if category not in ("regular", "penalty", "ownGoal") or not row.get("id"):
                raise MatchScoringError("Unknown SportsAPIPro goal type.")
            scorer = row["player"]
            if category == "ownGoal":
                side = "away" if player_sides[scorer["id"]] == "home" else "home"
            event = {"id": str(row["id"]), "type": "GOAL", side + "ScorerId": str(scorer["id"]),
                     side + "Scorer": scorer["name"] + (" (o.g.)" if category == "ownGoal" else "")}
            try:
                event['time'] = _clock(row)
            except MatchScoringError:
                pass
            if row.get("assist1") and category != "ownGoal":
                event[side + "AssistId"] = str(row["assist1"]["id"])
            goals.append(event)
    if not finished:
        raise MatchScoringError("SportsAPIPro incidents lack a full-time marker.")
    return adapted, substitutions, cards, goals


class SportsFixtureFallback:
    def __init__(self, api, database, goal_api, league_id, *, profile_only=False):
        self.api = api
        self.database = database
        self.goal_api = goal_api
        self.league_id = league_id
        self.profile_only = profile_only
        self.mapping = json.loads(Path(__file__).with_name("sports_player_mapping.json").read_text(encoding="utf-8"))
        self.pages = {}
        self.refreshed_at = monotonic()

    def _fixture(self, details):
        home, away = (TEAM_IDS.get(details.get(side + "TeamId")) or TEAM_NAMES.get(normalize_name(details.get(side + "TeamName") or ""))
                      for side in ("home", "away"))
        if home is None or away is None or not details.get("matchDate"):
            raise MatchScoringError("Cannot identify the fallback fixture.")
        if monotonic() - self.refreshed_at > 300:
            self.pages.clear()
            self.refreshed_at = monotonic()
        matches = {}
        for page in range(7):
            if page not in self.pages:
                self.pages[page] = self.api.finished_matches(page)
            rows = self.pages[page]
            candidates = [row for row in rows if row.get("status", {}).get("type") == "finished"
                       and row["homeTeam"]["id"] == home and row["awayTeam"]["id"] == away
                       and datetime.fromtimestamp(row["startTimestamp"], timezone.utc).date().isoformat() == details["matchDate"]
                       and str((row.get("roundInfo") or {}).get("round", details.get("matchRound"))) == str(details.get("matchRound"))]
            for row in candidates:
                if row['id'] in matches and matches[row['id']] != row:
                    raise MatchScoringError("Conflicting SportsAPIPro fixture records.")
                matches[row['id']] = row
            if len(matches) > 1:
                raise MatchScoringError("Ambiguous SportsAPIPro fixture.")
            if len(rows) < 30:
                break
        if len(matches) == 1:
            return next(iter(matches.values()))
        raise MatchScoringError("SportsAPIPro fixture not found.")

    def fixture_scoring_data(self, fixture_id):
        try:
            details = self.goal_api.fixture_details(fixture_id)["data"]
        except FootballAPIError:
            details = self.database.scheduled_fixture_details(fixture_id, self.league_id)
        if not isinstance(details, dict) or details.get("id") != fixture_id or details.get("matchStatus") != "FINISHED" or details.get("leagueYear") != self.mapping["season"] or details.get("leagueId") != self.league_id:
            raise MatchScoringError("Fallback requires a finished fixture in the configured season.")
        fixture = self._fixture(details)
        for side in ("home", "away"):
            score = fixture[side + "Score"]["current"]
            if details.get(side + "TeamFtScore") is not None and str(details[side + "TeamFtScore"]) != str(score):
                raise MatchScoringError("Providers disagree on the final score.")
            details[side + "TeamFtScore"] = score
        lineups, incidents = self.api.match_lineups(fixture["id"]), self.api.match_incidents(fixture["id"])
        self.database.save_sports_fixture_fallback(fixture_id, fixture["id"], lineups, incidents)
        statistics = {}
        for side in ("home", "away"):
            for row in lineups[side]["players"]:
                if not isinstance(row, dict) or not isinstance(row.get("player"), dict):
                    raise MatchScoringError("Invalid SportsAPIPro lineup player.")
                stats = row.get("statistics") or {}
                if not isinstance(stats, dict):
                    raise MatchScoringError("Invalid SportsAPIPro player statistics.")
                if type(stats.get("minutesPlayed")) is int and stats["minutesPlayed"] > 0:
                    statistics[row["player"]["id"]] = stats
        if lineups.get("confirmed") is True and statistics:
            self.database.save_player_match_statistics(self.api.SEASON_ID, fixture["id"], statistics)
        identities = {row["sports_player_id"]: row["goal_player_id"] for row in self.mapping["players"] if row["status"] == "verified"}
        for row in self.database.catalog_players(self.mapping["season"]):
            if row["sports_id"] is not None:
                identities.setdefault(row["sports_id"], row["player_id"])
        if self.profile_only:
            evidence = json.loads(Path(__file__).with_name("verified_chart_identities.json").read_text(encoding="utf-8"))
            if evidence["season"] == details["leagueYear"]:
                for goal_id, sports_id in evidence.get("sports_player_overrides", {}).get(fixture_id, {}).items():
                    if sports_id not in identities or identities[sports_id] == goal_id:
                        identities = {key: value for key, value in identities.items() if value != goal_id}
                        identities[sports_id] = goal_id
        try:
            goal_lineup = self.goal_api.fixture_lineups(fixture_id)["data"]
            observed = verified_lineup_pairs(goal_lineup, lineups)
        except (FootballAPIError, KeyError, TypeError, ValueError):
            observed = []
        for goal_id, sports_id in observed:
            if goal_id and (sports_id not in identities or identities[sports_id] == goal_id):
                if goal_id not in identities.values() or identities.get(sports_id) == goal_id:
                    identities[sports_id] = goal_id
        verified_ids = set(identities.values())
        if self.profile_only:
            # Keep unmatched players in the match reconstruction under provider IDs.
            # Their events can affect the match, but their points cannot enter a profile.
            for side in ("home", "away"):
                for row in lineups[side]["players"]:
                    sports_id = row["player"]["id"]
                    identities.setdefault(sports_id, f"sports:{sports_id}")
        adapted, substitutions, cards, goals = adapt_match(lineups, incidents, identities)
        scores = score_match(details, adapted, substitutions, cards, goals)
        # Cross-check the event totals against the independent player-statistics rows.
        for sports_id, stats in statistics.items():
            calculated = scores[identities[sports_id]]
            for stat, field in (("goals", "goals"), ("goalAssist", "assists"), ("ownGoals", "own_goals")):
                if type(stats.get(stat)) is int and calculated[field] != stats[stat]:
                    raise MatchScoringError("SportsAPIPro incidents and statistics disagree.")
        for incident in incidents:
            if incident.get("incidentType") == "card" and incident.get("incidentClass") == "yellowRed" and incident.get("rescinded") is not True:
                row = scores[identities[incident["player"]["id"]]]
                row["total_points"] += row["yellow_cards"]
                row["card_points"] += row["yellow_cards"]
                row["yellow_cards"] = 0
                row["second_yellow"] = True
        for row in scores.values():
            row["source"] = "SportsAPIPro"
        return details, {key: row for key, row in scores.items() if key in verified_ids}
