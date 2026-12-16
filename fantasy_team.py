import json
from pathlib import Path


class FantasyTeam:
    TEAM_SIZE = 11
    BUDGET_MILLIONS = 100

    def __init__(self, catalog_path=None):
        if catalog_path is None:
            catalog_path = Path(__file__).with_name("players.json")

        with Path(catalog_path).open(encoding="utf-8") as catalog_file:
            catalog = json.load(catalog_file)

        self._prices_by_id = {}
        for player in catalog["players"]:
            player_id = player["player_id"]
            price = player["price_millions"]
            if player_id in self._prices_by_id:
                raise ValueError(f"Duplicate player ID in the catalog: {player_id}")
            if type(price) is not int or price < 0:
                raise ValueError(f"Invalid price in the catalog for player: {player_id}")
            self._prices_by_id[player_id] = price

    def validate(self, player_ids, captain_id):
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
        for player_id in player_ids:
            if player_id not in self._prices_by_id:
                raise ValueError(f"Unknown player ID: {player_id}")
            total += self._prices_by_id[player_id]

        if total > self.BUDGET_MILLIONS:
            raise ValueError(f"The team costs {total} million. The budget is 100 million.")
        return total
