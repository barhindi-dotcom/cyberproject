"""Join verified fixture and player data for the current scoring rules."""

import json
from pathlib import Path

from player_identity import normalize_name
from scoring_rules import rescore_player
from sports_fixture_fallback import TEAM_NAMES


class SeasonScoring:
    def __init__(self):
        def load(name):
            return json.loads(Path(__file__).with_name(name).read_text(encoding="utf-8"))

        catalog = load("players.json")
        mapping = load("sports_player_mapping.json")
        self.season = catalog["season"]
        self.season_id = mapping["season_id"]
        self.positions = {row["player_id"]: row["position"] for row in catalog["players"]}
        self.identities = {row["goal_player_id"]: row["sports_player_id"] for row in mapping["players"]
                           if row["status"] == "verified"}
        self.evidence = load("verified_chart_identities.json")
        self.correction = load("historical_goalkeeper_corrections.json")

    def apply(self, connection, fixture, details):
        game = connection.execute("""
            SELECT season, round_number, kickoff, home, away, home_score, away_score,
                (SELECT sports_match_id FROM sports_fixture_fallback WHERE fixture_id=f.fixture_id),
                (SELECT match_id FROM goal_historical_match_statistics WHERE goal_fixture_id=f.fixture_id AND season_id=?)
            FROM scheduled_fixtures f WHERE fixture_id=?
        """, (self.season_id, fixture)).fetchone()
        if not game or game[0] != self.season:
            return details
        _, number, kickoff, home, away, home_score, away_score, fallback, historical = game
        match = fallback or historical
        if match is None and kickoff is not None:
            candidates = connection.execute("""
                SELECT match_id FROM sports_finished_matches WHERE season_id=? AND round_number=?
                AND kickoff>=? AND kickoff<? AND home_team_id=? AND away_team_id=?
            """, (self.season_id, number, kickoff // 86400 * 86400, (kickoff // 86400 + 1) * 86400,
                  TEAM_NAMES.get(normalize_name(home)), TEAM_NAMES.get(normalize_name(away)))).fetchall()
            if len(candidates) == 1:
                match = candidates[0][0]
        stats = {identifier: json.loads(data) for identifier, data in connection.execute(
            "SELECT player_id, statistics FROM player_match_statistics WHERE season_id=? AND match_id=?",
            (self.season_id, match)
        )}
        fallback_lineup = connection.execute("SELECT lineups FROM sports_fixture_fallback WHERE fixture_id=?",
                                             (fixture,)).fetchone()
        if fallback_lineup:
            lineup = json.loads(fallback_lineup[0])
            for side in ("home", "away"):
                for row in lineup.get(side, {}).get("players", []):
                    identifier = row["player"]["id"]
                    stats[identifier] = {**(row.get("statistics") or {}), **stats.get(identifier, {})}
        dynamic = {player: (json.loads(metadata)["position"], sports) for player, metadata, sports in connection.execute(
            "SELECT player_id, metadata, sports_id FROM season_catalog_players WHERE season=?", (self.season,)
        )}
        positions_at_kickoff = dict(connection.execute("""
            SELECT player_id, position FROM admin_player_positions
            WHERE season=? AND effective_at<=? ORDER BY effective_at
        """, (self.season, kickoff)))
        aliases = self.evidence.get("goal_roster_aliases", {}).get(fixture, {})
        overrides = self.evidence.get("sports_player_overrides", {}).get(fixture, {})
        result = {}
        for original, event in details.items():
            player = aliases.get(original, original)
            if player != original and player in details:
                continue
            position, sports = dynamic.get(player, (self.positions.get(player, event.get("position")), self.identities.get(player)))
            position = positions_at_kickoff.get(player, position)
            sports = overrides.get(player, sports)
            extras = stats.get(sports, {})
            if match == self.correction["sports_match_id"] and self.correction["season_id"] == self.season_id:
                extras = {**self.correction["goalkeepers"].get(str(sports), {}), **extras}
            scores = {"home": (home_score, away_score), "away": (away_score, home_score)}
            own, opponent = scores.get(event.get("team_side"), (None, None))
            if own is None or opponent is None:
                own, opponent = event.get("team_score"), event.get("opponent_score")
            result[player] = rescore_player({**event, "position": position}, position, own, opponent, extras)
        return result
