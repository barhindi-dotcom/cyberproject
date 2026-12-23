"""Discover players from confirmed GOAL lineups and link their statistics safely."""

from time import time

from football_api import FootballAPIError
from player_identity import match_lineup_identities, name_variants, normalize_name
from sports_fixture_fallback import POSITIONS as SPORTS_POSITIONS, TEAM_IDS, TEAM_NAMES

POSITIONS = {"Goalkeepers": "GK", "Defenders": "DEF", "Midfielders": "MID", "Forwards": "FWD"}
STARTING_PRICES = {"GK": 6, "DEF": 8, "MID": 9, "FWD": 10}


class CatalogSync:
    def __init__(self, database, api, catalog, season_id, static_mapping, audited_fixtures=(), archived_players=(), aliases=()):
        self.database = database
        self.api = api
        self.catalog = catalog
        self.season = catalog["season"]
        self.season_id = season_id
        self.known = {row["player_id"]: row for row in catalog["players"]}
        self.clubs = {row["club_id"]: row for row in catalog["players"]}
        self.static_sports_ids = {row["sports_player_id"] for row in static_mapping if row["status"] == "verified"}
        self.static_identities = {row["sports_player_id"]: row["goal_player_id"] for row in static_mapping if row["status"] == "verified"}
        self.audited_fixtures = set(audited_fixtures)
        self.archived_players = {row["player_id"]: row for row in archived_players}
        self.aliases = set(aliases)
        self.retry_at = {}

    def step(self, now=None):
        now = time() if now is None else now
        pending = self.database.pending_catalog_fixtures(self.season, now)
        fixture = next((key for key in pending if key not in self.audited_fixtures and self.retry_at.get(key, 0) <= now), None)
        if fixture is not None:
            try:
                self.refresh(fixture)
                self.retry_at.pop(fixture, None)
            except (FootballAPIError, ValueError, KeyError, TypeError, AttributeError):
                self.retry_at[fixture] = now + 600
        self.reconcile(now)
        return fixture

    def refresh(self, fixture_id):
        try:
            details = self.api.fixture_details(fixture_id)["data"]
        except FootballAPIError:
            details = self.database.scheduled_fixture_details(fixture_id, self.catalog["league_id"])
        if not details:
            raise ValueError("Fixture details are unavailable.")
        if details.get("leagueYear") != self.season or details.get("leagueId") != self.catalog["league_id"]:
            raise ValueError("Fixture is outside the configured league season.")
        status = details["matchStatus"]
        clubs = {}
        for side in ("home", "away"):
            club_id = details.get(side + "TeamId")
            team_id = TEAM_IDS.get(club_id) or TEAM_NAMES.get(normalize_name(details.get(side + "TeamName") or ""))
            if club_id not in self.clubs:
                club_id = next((key for key in self.clubs if TEAM_IDS.get(key) == team_id), None)
            if club_id is None or club_id not in self.clubs or team_id is None:
                raise ValueError("Fixture club is unknown.")
            clubs[side] = (club_id, team_id)
        sports_teams = [clubs[side][1] for side in ("home", "away")]
        try:
            lineup = self.api.fixture_lineups(fixture_id)["data"]
            if lineup.get("hasLineups") is False or any(len(lineup[side]["startingLineups"]) != 11 for side in clubs):
                raise ValueError("Lineups not confirmed.")
        except (FootballAPIError, ValueError, KeyError, TypeError, AttributeError):
            if status != "FINISHED":
                raise
            lineup, incoming = self.sports_lineup(fixture_id, clubs)
        else:
            incoming = set()
            if status == "FINISHED":
                try:
                    substitutions = self.api.fixture_substitutions(fixture_id)["data"]
                    incoming = {(row["team"], row["substitutionPlayerId"].split("|")[-1].strip()) for row in substitutions}
                except (FootballAPIError, ValueError, KeyError, TypeError, AttributeError):
                    try:
                        lineup, incoming = self.sports_lineup(fixture_id, clubs)
                    except (ValueError, KeyError, TypeError, AttributeError):
                        # Keep confirmed starters and reserves available while retrying the missing participation data.
                        lineup["incomplete"] = True
        known_ids = self.known.keys() | {row["player_id"] for row in self.database.catalog_players(self.season)}
        additions = []
        appearances = {}
        seen = set()
        incomplete = bool(lineup.get("incomplete"))
        for side, (club_id, _) in clubs.items():
            club = self.clubs[club_id]
            starters, bench = lineup[side]["startingLineups"], lineup[side]["substitutes"]
            if (not incomplete and len(starters) != 11) or not isinstance(bench, list):
                raise ValueError("Incomplete lineup.")
            squad = None
            for row in starters + bench:
                player_id = row["playerId"]
                if not isinstance(player_id, str) or not player_id or player_id in seen:
                    raise ValueError("Missing or duplicate lineup identity.")
                seen.add(player_id)
                started = row in starters
                if started or (side, str(row["playerKey"])) in incoming:
                    appearances[player_id] = started
                if player_id in known_ids:
                    continue
                if squad is None:
                    try:
                        squad = {player["id"]: player for player in self.api.team_players(club_id)["data"]}
                    except FootballAPIError:
                        squad = {}
                player = squad.get(player_id, {})
                position = POSITIONS.get(player.get("type")) or POSITIONS.get(row.get("playerPosition"))
                name = player.get("name") or row.get("lineupPlayer")
                if position is None and isinstance(name, str):
                    sports = self.database.catalog_sports_fixture(self.season_id, fixture_id, *sports_teams)
                    if sports and sports.get("confirmed") is True:
                        shirt = str(row.get("lineupNumber") or "")
                        matches = [entry for entry in sports[side]["players"] if shirt.isdigit() and str(entry.get("shirtNumber")) == shirt
                                   and name_variants(name) & (name_variants(entry["player"]["name"]) | name_variants(entry["player"].get("shortName") or entry["player"]["name"]))]
                        if len(matches) == 1:
                            entry = matches[0]
                            position = POSITIONS.get(SPORTS_POSITIONS.get(entry.get("position") or entry["player"].get("position")))
                if position is None:
                    position = self.archived_players.get(player_id, {}).get("position")
                if position not in STARTING_PRICES or not isinstance(name, str) or not name.strip():
                    incomplete = True
                    continue
                # An alternate GOAL identifier for a known player should not create a second market entry.
                if player_id in self.aliases:
                    continue
                metadata = {"player_id": player_id, "name": name.strip()[:100], "club_id": club_id,
                            "club": club["club"], "club_he": club.get("club_he", club["club"]),
                            "position": position, "price_millions": STARTING_PRICES[position]}
                hebrew_name = player.get("name_he") or self.archived_players.get(player_id, {}).get("name_he")
                if isinstance(hebrew_name, str) and hebrew_name:
                    metadata["name_he"] = hebrew_name[:100]
                additions.append(metadata)
        lineup["sports_teams"] = sports_teams
        self.database.record_catalog_lineup(self.season, fixture_id, "INCOMPLETE" if incomplete else status, lineup, additions,
                                            appearances if status == "FINISHED" else None)
        if incomplete:
            raise ValueError("Some lineup player identities still need metadata.")
        return additions

    def sports_lineup(self, fixture_id, clubs):
        """Use confirmed SportsAPIPro lineups when GOAL's lineup or substitutions are missing."""
        sports = self.database.catalog_sports_fixture(self.season_id, fixture_id, clubs["home"][1], clubs["away"][1])
        if not sports or sports.get("confirmed") is not True:
            raise ValueError("No independently confirmed lineup yet.")
        identities = self.static_identities.copy()
        identities.update({row["sports_id"]: row["player_id"] for row in self.database.catalog_players(self.season) if row["sports_id"] is not None})
        result = {"incomplete": False}
        incoming = set()
        for side, (club_id, _) in clubs.items():
            rows = sports[side]["players"]
            if sum(row.get("substitute") is False for row in rows) != 11 or any(type(row.get("substitute")) is not bool for row in rows):
                raise ValueError("SportsAPIPro lineup is incomplete.")
            try:
                squad = self.api.team_players(club_id)["data"]
            except FootballAPIError:
                squad = []
            result[side] = {"startingLineups": [], "substitutes": []}
            for row in rows:
                player = row["player"]
                sports_id = player["id"]
                goal_id = identities.get(sports_id)
                if goal_id is None:
                    names = name_variants(player["name"]) | name_variants(player.get("shortName") or player["name"])
                    shirt = str(row.get("shirtNumber") or "")
                    candidates = [entry for entry in squad if shirt.isdigit() and str(entry.get("number")) == shirt
                                  and name_variants(entry.get("name") or "") & names]
                    if len(candidates) != 1 or candidates[0]["id"] in identities.values():
                        result["incomplete"] = True
                        continue
                    goal_id = candidates[0]["id"]
                    identities[sports_id] = goal_id
                group = "substitutes" if row["substitute"] else "startingLineups"
                position = SPORTS_POSITIONS.get(row.get("position") or player.get("position"))
                result[side][group].append({"playerId": goal_id, "playerKey": str(sports_id), "lineupPlayer": player["name"],
                                            "lineupNumber": str(row.get("shirtNumber")), "playerPosition": position})
                if row.get("played") is True or (row.get("statistics") or {}).get("minutesPlayed", 0) > 0:
                    incoming.add((side, str(sports_id)))
        return result, incoming

    def reconcile(self, now=None):
        now = time() if now is None else now
        rows = self.database.catalog_players(self.season)
        unresolved = {row["player_id"]: row for row in rows if row["sports_id"] is None}
        if not unresolved:
            return
        candidates = {key: set() for key in unresolved}
        for goal, sports in self.database.catalog_lineup_pairs(self.season, self.season_id):
            if sports.get("confirmed") is not True:
                continue
            # Full squad names also corroborate abbreviated lineup names.
            try:
                expanded = {side: {group: [{**row, "lineupPlayer": unresolved.get(row["playerId"], {}).get("name", row.get("lineupPlayer"))}
                                           for row in goal[side][group]] for group in ("startingLineups", "substitutes")} for side in ("home", "away")}
                observations = set(match_lineup_identities(goal, sports) + match_lineup_identities(expanded, sports))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            for goal_id, sports_id in observations:
                if goal_id in candidates and sports_id not in self.static_sports_ids:
                    candidates[goal_id].add(sports_id)
        for goal_id, ids in candidates.items():
            if len(ids) == 1:
                sports_id = next(iter(ids))
                if sum(sports_id in other for other in candidates.values()) == 1:
                    self.database.map_catalog_player(self.season, self.season_id, goal_id, sports_id, now)
