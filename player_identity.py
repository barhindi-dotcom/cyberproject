"""Conservative identity matching between GOAL API and SportsAPIPro."""

import re
import unicodedata
from datetime import datetime, timezone
from difflib import SequenceMatcher


def normalize_name(name):
    text = unicodedata.normalize("NFKD", name.casefold())
    return re.sub(r"[^a-z0-9]", "", text)


def name_variants(name):
    return {normalize_name(name), normalize_name(" ".join(reversed(name.split())))}


def sports_birthdate(player):
    timestamp = player.get("dateOfBirthTimestamp")
    if type(timestamp) is int:
        return datetime.fromtimestamp(timestamp, timezone.utc).date().isoformat()
    return None


def match_players(catalog, goal_profiles, sports_players, club_ids):
    results = []
    for row in catalog:
        goal = goal_profiles.get(row["player_id"], {})
        birthdate = goal.get("birthdate")
        names = name_variants(row["name"]) | name_variants(goal.get("name") or row["name"])
        candidates = []
        possible = []
        for player in sports_players.values():
            aliases = name_variants(player["name"]) | name_variants(player.get("shortName") or player["name"])
            same_name = bool(names & aliases)
            same_club = player["team_id"] == club_ids.get(row["club_id"])
            if same_name and same_club:
                possible.append(player["id"])
            if not birthdate or birthdate != sports_birthdate(player):
                continue
            similar = max(SequenceMatcher(None, a, b).ratio() for a in names for b in aliases)
            if same_name or (same_club and similar >= 0.72):
                candidates.append(player)
        result = {"goal_player_id": row["player_id"], "name": row["name"], "club": row["club"],
                  "sports_player_id": None, "status": "unverified"}
        if len(candidates) == 1:
            result.update(sports_player_id=candidates[0]["id"], status="verified",
                          sports_name=candidates[0]["name"], birthdate=birthdate)
        elif candidates:
            result["status"] = "ambiguous"
        if result["status"] != "verified" and (possible or candidates):
            result["candidate_ids"] = sorted(set(possible) | {player["id"] for player in candidates})
        results.append(result)
    # Duplicate GOAL identities must not silently attach to the same SportsAPIPro identity.
    counts = {}
    for result in results:
        player_id = result["sports_player_id"]
        if player_id is not None:
            counts[player_id] = counts.get(player_id, 0) + 1
    for result in results:
        if counts.get(result["sports_player_id"], 0) > 1:
            result["candidate_ids"] = [result["sports_player_id"]]
            result.update(sports_player_id=None, status="ambiguous")
    return results
