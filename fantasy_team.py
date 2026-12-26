import json
from pathlib import Path


class FantasyTeam:
    TEAM_SIZE = 11
    BUDGET_MILLIONS = 120
    MAX_PLAYER_PRICE_MILLIONS = 20
    MAX_PLAYERS_PER_CLUB = 2
    POSITION_LIMITS = {
        "GK": (1, 1, "goalkeepers"),
        "DEF": (3, 5, "defenders"),
        "MID": (3, 5, "midfielders"),
        "FWD": (1, 3, "forwards"),
    }

    def __init__(self, catalog_path=None, dynamic_players=None):
        if catalog_path is None:
            catalog_path = Path(__file__).with_name("players.json")

        with Path(catalog_path).open(encoding="utf-8") as catalog_file:
            catalog = json.load(catalog_file)

        self._players_by_id = {}
        self._dynamic_players = dynamic_players
        for player in catalog["players"]:
            player_id = player["player_id"]
            price = player["price_millions"]
            club_id = player.get("club_id")
            position = player.get("position")
            if player_id in self._players_by_id:
                raise ValueError(f"Duplicate player ID in the catalog: {player_id}")
            if type(price) not in (int, float) or not price >= 0 or price * 2 % 1:
                raise ValueError(f"Invalid price in the catalog for player: {player_id}")
            if price > self.MAX_PLAYER_PRICE_MILLIONS:
                raise ValueError(
                    f"Player {player_id} exceeds the {self.MAX_PLAYER_PRICE_MILLIONS} million price cap."
                )
            if not isinstance(club_id, str) or not club_id.strip():
                raise ValueError(f"Missing club ID in the catalog for player: {player_id}")
            if not isinstance(position, str) or position not in self.POSITION_LIMITS:
                raise ValueError(f"Invalid position in the catalog for player: {player_id}")
            self._players_by_id[player_id] = (price, club_id, position)

    @property
    def catalog(self):
        players = self._players_by_id.copy()
        if self._dynamic_players is not None:
            for row in self._dynamic_players():
                players.setdefault(row["player_id"], (row["price_millions"], row["club_id"], row["position"]))
        return players

    def validate(self, player_ids, captain_id, *, check_budget=True):
        """Return the total price in millions, or raise ValueError for an invalid team."""
        if not isinstance(player_ids, (list, tuple)) or len(player_ids) != self.TEAM_SIZE:
            raise ValueError("Choose exactly 11 players.")
        if any(not isinstance(player_id, str) for player_id in player_ids):
            raise ValueError("Player IDs must be strings.")
        if len(set(player_ids)) != self.TEAM_SIZE:
            raise ValueError("Choose 11 different players.")
        if captain_id not in player_ids:
            raise ValueError("Choose a captain from the selected players.")

        total = 0
        catalog = self.catalog
        players_per_club = {}
        players_per_position = dict.fromkeys(self.POSITION_LIMITS, 0)
        for player_id in player_ids:
            if player_id not in catalog:
                raise ValueError(f"Unknown player ID: {player_id}")
            price, club_id, position = catalog[player_id]
            players_per_club[club_id] = players_per_club.get(club_id, 0) + 1
            if players_per_club[club_id] > self.MAX_PLAYERS_PER_CLUB:
                raise ValueError(f"Choose at most {self.MAX_PLAYERS_PER_CLUB} players from the same club.")
            total += price
            players_per_position[position] += 1

        for position, (minimum, maximum, name) in self.POSITION_LIMITS.items():
            count = players_per_position[position]
            if not minimum <= count <= maximum:
                limit = str(minimum) if minimum == maximum else f"{minimum} to {maximum}"
                raise ValueError(f"Choose {limit} {name}. Your team has {count}.")

        if check_budget and total > self.BUDGET_MILLIONS:
            raise ValueError(f"The team costs {total} million. The budget is {self.BUDGET_MILLIONS} million.")
        return total
