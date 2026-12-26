"""Discover players from confirmed GOAL lineups and link their statistics safely."""

import re
import unicodedata
from copy import deepcopy
from time import time

from football_api import FootballAPIError
from initial_pricing import BASE_PRICE
from player_identity import match_repeated_lineup_identities, name_variants, normalize_name, verified_lineup_pairs
from sports_fixture_fallback import POSITIONS as SPORTS_POSITIONS, TEAM_IDS, TEAM_NAMES

POSITIONS = {"Goalkeepers": "GK", "Defenders": "DEF", "Midfielders": "MID", "Forwards": "FWD"}
STARTING_PRICES = {"GK": 6, "DEF": 8, "MID": 9, "FWD": 10}
HEBREW_SOUNDS = dict(zip("abcdefghijklmnopqrstuvwxyz", (
    "א", "ב", "ק", "ד", "א", "פ", "ג", "ה", "י", "ג׳", "ק", "ל", "מ",
    "נ", "ו", "פ", "ק", "ר", "ס", "ט", "ו", "ו", "ו", "קס", "י", "ז",
)))
HEBREW_SOUNDS.update(sh="ש", ch="צ׳", ph="פ", th="ת", kh="ח", ts="צ", oo="ו", ee="י")


def hebrew_name(name, *supplied):
    """Prefer the published Hebrew spelling and transliterate when none is available."""
    for candidate in (*supplied, name):
        if isinstance(candidate, str) and re.search(r"[א-ת]", candidate):
            return candidate.strip()[:100]
    latin = unicodedata.normalize("NFKD", name.casefold()).encode("ascii", "ignore").decode("ascii")
    sounds = re.findall(r"sh|ch|ph|th|kh|ts|oo|ee|[a-z]|[^a-z]", latin)
    return "".join(HEBREW_SOUNDS.get(sound, sound) for sound in sounds)[:100] or name[:100]


class CatalogSync:
    def __init__(self, database, api, catalog, season_id, static_mapping, audited_fixtures=(), archived_players=(), aliases=()):
        self.database = database
        self.api = api
        self.catalog = catalog
        self.base_prices = BASE_PRICE if catalog.get("initial_price_model") else STARTING_PRICES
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
        dynamic = self.database.catalog_players(self.season)
        lineup = deepcopy(lineup)
        known = {**self.known, **{row["player_id"]: row for row in dynamic}}
        keys = {row["goal_key"]: row["player_id"] for row in dynamic if row.get("goal_key")}
        owners = {**self.static_identities, **{row["sports_id"]: row["player_id"] for row in dynamic if row["sports_id"] is not None}}
        sports = self.database.catalog_sports_fixture(self.season_id, fixture_id, *sports_teams)
        identities = dict(verified_lineup_pairs(lineup, sports)) if sports else {}
        additions = []
        appearances = {}
        fixture_aliases = {}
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
                key = str(row.get("playerKey") or "")
                canonical = keys.get(key) or owners.get(identities.get(player_id))
                if player_id not in known and canonical and canonical != player_id:
                    if started or (side, key) in incoming:
                        appearances[canonical] = started or appearances.get(canonical, False)
                    row["playerId"] = canonical
                    fixture_aliases[player_id] = canonical
                    continue
                if player_id in self.aliases:
                    continue
                if started or (side, str(row["playerKey"])) in incoming:
                    appearances[player_id] = started or appearances.get(player_id, False)
                if player_id in known:
                    continue
                if squad is None:
                    try:
                        squad = {player["id"]: player for player in self.api.team_players(club_id)["data"]}
                    except FootballAPIError:
                        squad = {}
                player = squad.get(player_id, {})
                position = POSITIONS.get(player.get("type")) or POSITIONS.get(row.get("playerPosition"))
                name = player.get("name") or row.get("lineupPlayer")
                if isinstance(name, str) and not identities.get(player_id) and any(
                    other["club_id"] == club_id and (name_variants(name) & name_variants(other["name"])) - {""}
                    for other in known.values()
                ):
                    incomplete = True
                    continue
                if position is None and isinstance(name, str):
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
                metadata = {"player_id": player_id, "name": name.strip()[:100], "club_id": club_id,
                            "club": club["club"], "club_he": club.get("club_he", club["club"]),
                            "position": position, "price_millions": self.base_prices[position],
                            "name_he": hebrew_name(name, player.get("name_he"), player.get("nameHe"), row.get("name_he"),
                                                   self.archived_players.get(player_id, {}).get("name_he"))}
                if key and key != "0" and not lineup.get("sports_source"):
                    metadata["goal_key"] = key
                    keys[key] = player_id
                additions.append(metadata)
                known[player_id] = metadata
        lineup["sports_teams"] = sports_teams
        lineup["participation_complete"] = status == "FINISHED" and not incomplete
        lineup["player_aliases"] = fixture_aliases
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
        dynamic = self.database.catalog_players(self.season)
        identities = self.static_identities.copy()
        identities.update({row["sports_id"]: row["player_id"] for row in dynamic if row["sports_id"] is not None})
        result = {"sports_source": True}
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
                    if not candidates and not any(entry["club_id"] == club_id and name_variants(entry["name"]) & names
                                                  for entry in (*self.known.values(), *dynamic)):
                        goal_id = f"sports:{sports_id}"
                    elif len(candidates) == 1 and candidates[0]["id"] not in identities.values():
                        goal_id = candidates[0]["id"]
                    else:
                        result["incomplete"] = True
                        continue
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
        pairs = self.database.catalog_lineup_pairs(self.season, self.season_id)
        for goal, sports in pairs:
            if sports.get("confirmed") is not True:
                continue
            # Full squad names also corroborate abbreviated lineup names.
            try:
                expanded = {side: {group: [{**row, "lineupPlayer": unresolved.get(row["playerId"], {}).get("name", row.get("lineupPlayer"))}
                                           for row in goal[side][group]] for group in ("startingLineups", "substitutes")} for side in ("home", "away")}
                observations = set(verified_lineup_pairs(goal, sports) + verified_lineup_pairs(expanded, sports))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            for goal_id, sports_id in observations:
                if goal_id in candidates and sports_id not in self.static_sports_ids:
                    candidates[goal_id].add(sports_id)
        for goal_id, sports_id, _ in match_repeated_lineup_identities(
            ((index, goal, sports) for index, (goal, sports) in enumerate(pairs) if not goal.get("incomplete")), unresolved
        ):
            if sports_id not in self.static_sports_ids:
                candidates[goal_id].add(sports_id)
        for goal_id, ids in candidates.items():
            if len(ids) == 1:
                sports_id = next(iter(ids))
                if sum(sports_id in other for other in candidates.values()) == 1:
                    self.database.map_catalog_player(self.season, self.season_id, goal_id, sports_id, now)
