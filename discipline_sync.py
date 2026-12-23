"""Season card totals from finished-match incidents, independent of fantasy scoring."""
from collections import defaultdict

from football_api import FootballAPIError
from match_minutes import card_events
from sports_fixture_fallback import SportsFixtureFallback


# SportsAPIPro incident 16367251 and FotMob's match log confirm this booking.
# https://www.fotmob.com/players/1061473/tomer-yosefi
KNOWN_MISSING_GOAL_BOOKING = ("cmu75jgln48qkkm084oboj23o", "cmri0h7dobz95lb070kuaanm4")


def goal_discipline(lineups, cards):
    ids = {}
    for side in ("home", "away"):
        if len(lineups[side]["startingLineups"]) != 11:
            raise ValueError("Incomplete GOAL lineup.")
        for group in ("startingLineups", "substitutes"):
            for player in lineups[side][group]:
                ids[side, str(player["playerKey"])] = player["playerId"]
    events = defaultdict(lambda: (set(), set()))
    for kind, side, key, clock in card_events(cards, lineups):
        events[ids[side, key]][kind == "red card"].add(clock)
    # A dismissal for a second yellow counts as one prior yellow and one red.
    return {player: [len(yellows - reds), len(reds)] for player, (yellows, reds) in events.items()}


def sports_discipline(incidents):
    if not any(row.get("incidentType") == "period" and row.get("text") == "FT" for row in incidents):
        raise ValueError("SportsAPIPro incidents are incomplete.")
    cards = defaultdict(lambda: [0, 0])
    seen = set()
    for row in incidents:
        if row.get("incidentType") != "card" or row.get("rescinded") is True:
            continue
        if not row.get("player") and row.get("manager"):
            continue
        player_id = row["player"]["id"]
        kind = row.get("incidentClass")
        if kind not in ("yellow", "red", "yellowRed") or type(player_id) is not int:
            raise ValueError("Unrecognized SportsAPIPro card.")
        identity = row.get("id")
        if identity is None:
            raise ValueError("Missing card incident ID.")
        if identity in seen:
            continue
        seen.add(identity)
        cards[f"sports:{player_id}"][0 if kind == "yellow" else 1] += 1
    return dict(cards)


class DisciplineSync:
    def __init__(self, database, goal_api, sports_api, season, league_id):
        self.database = database
        self.goal_api = goal_api
        self.sports_api = sports_api
        self.season = season
        self.fallback = SportsFixtureFallback(sports_api, database, goal_api, league_id)

    def refresh(self, fixture_id):
        try:
            cards = goal_discipline(self.goal_api.fixture_lineups(fixture_id)["data"],
                                    self.goal_api.fixture_cards(fixture_id)["data"])
            source = "GOAL API"
            if fixture_id == KNOWN_MISSING_GOAL_BOOKING[0]:
                entry = cards.setdefault(KNOWN_MISSING_GOAL_BOOKING[1], [0, 0])
                entry[0] = max(entry[0], 1)
                source = "GOAL API + SportsAPIPro"
        except (FootballAPIError, ValueError, KeyError, TypeError):
            details = self.goal_api.fixture_details(fixture_id)["data"]
            if details.get("matchStatus") != "FINISHED" or details.get("leagueYear") != self.season:
                raise ValueError("Fixture is not a finished match of this season.")
            match = self.fallback._fixture(details)
            cards = sports_discipline(self.sports_api.match_incidents(match["id"]))
            source = "SportsAPIPro"
        self.database.save_fixture_discipline(self.season, fixture_id, cards, source)
