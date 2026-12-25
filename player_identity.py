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


def match_lineup_identities(goal_lineup, sports_lineup):
    """Compare unique shirt numbers and player names in the same real match and team."""
    matches = []
    for side in ("home", "away"):
        goal_rows = goal_lineup[side]["startingLineups"] + goal_lineup[side]["substitutes"]
        sports_rows = sports_lineup[side]["players"]
        for goal in goal_rows:
            shirt = str(goal.get("lineupNumber") or "")
            if not shirt.isdigit() or sum(str(row.get("lineupNumber")) == shirt for row in goal_rows) != 1:
                continue
            candidates = [row for row in sports_rows if str(row.get("shirtNumber")) == shirt]
            if len(candidates) != 1:
                continue
            sports = candidates[0]["player"]
            goal_names = name_variants(goal.get("lineupPlayer") or "") - {""}
            sports_names = name_variants(sports["name"]) | name_variants(sports.get("shortName") or sports["name"])
            if goal_names & sports_names:
                matches.append((goal.get("playerId"), sports["id"]))
    return matches


def verified_lineup_pairs(goal_lineup, sports_lineup):
    """Match players within an already verified fixture and confirmed lineups."""
    sides = ('home', 'away')
    if sports_lineup.get('confirmed') is not True or goal_lineup.get('hasLineups') is False or 'incomplete' in goal_lineup:
        return []
    starters = set()
    sports_roles = {}
    goal_ids = []
    sports_ids = []
    for side in sides:
        goal = goal_lineup.get(side, {})
        sports = sports_lineup.get(side, {}).get('players', [])
        if len(goal.get('startingLineups', [])) != 11 or sum(row.get('substitute') is False for row in sports) != 11:
            return []
        if any(type(row.get('substitute')) is not bool for row in sports):
            return []
        starters.update(row.get('playerId') for row in goal['startingLineups'])
        goal_ids.extend(row.get('playerId') for row in goal['startingLineups'] + goal.get('substitutes', []))
        sports_ids.extend(row['player']['id'] for row in sports)
        sports_roles.update((row['player']['id'], not row['substitute']) for row in sports)
    if None in goal_ids or len(set(goal_ids)) != len(goal_ids) or len(set(sports_ids)) != len(sports_ids):
        return []
    return [(goal, sports) for goal, sports in match_lineup_identities(goal_lineup, sports_lineup)
            if (goal in starters) == sports_roles[sports]]


def match_repeated_lineup_identities(paired_lineups, catalog_ids=None):
    """Corroborate unique shirt numbers and identical roles across distinct matches."""
    observations = {}
    goal_candidates = {}
    sports_candidates = {}
    for match_id, goal_lineup, sports_lineup in paired_lineups:
        for side in ("home", "away"):
            goal_side = goal_lineup.get(side, {})
            starters = goal_side.get("startingLineups", [])
            substitutes = goal_side.get("substitutes", [])
            goal_rows = starters + substitutes
            sports_rows = sports_lineup.get(side, {}).get("players", [])
            if len(starters) != 11 or sports_lineup.get("confirmed") is not True:
                continue
            for row in goal_rows:
                goal_id = row.get("playerId")
                shirt = str(row.get("lineupNumber") or "")
                if catalog_ids is not None and goal_id not in catalog_ids:
                    continue
                if not goal_id or not shirt.isdigit() or sum(str(r.get("lineupNumber")) == shirt for r in goal_rows) != 1:
                    continue
                candidates = [r for r in sports_rows if str(r.get("shirtNumber")) == shirt]
                if len(candidates) != 1 or candidates[0].get("substitute") is not (row in substitutes):
                    continue
                sports_id = candidates[0]["player"]["id"]
                observations.setdefault((goal_id, sports_id), set()).add(match_id)
                goal_candidates.setdefault(goal_id, set()).add(sports_id)
                sports_candidates.setdefault(sports_id, set()).add(goal_id)
    return [(goal_id, sports_id, match_id) for (goal_id, sports_id), matches in observations.items()
            if len(matches) >= 2 and len(goal_candidates[goal_id]) == len(sports_candidates[sports_id]) == 1
            for match_id in sorted(matches)]


def apply_lineup_evidence(results, observations):
    """A unique matching lineup is independent evidence even if a birthdate differs."""
    by_goal = {}
    by_sports = {}
    for goal_id, sports_id, match_id in observations:
        by_goal.setdefault(goal_id, {}).setdefault(sports_id, set()).add(match_id)
        by_sports.setdefault(sports_id, set()).add(goal_id)
    reserved = {row["sports_player_id"]: row["goal_player_id"] for row in results if row["status"] == "verified"}
    for row in results:
        goal_id = row["goal_player_id"]
        candidates = by_goal.get(goal_id, {})
        if len(candidates) != 1:
            continue
        sports_id, matches = next(iter(candidates.items()))
        if len(by_sports[sports_id]) != 1 or reserved.get(sports_id, goal_id) != goal_id:
            continue
        if row["status"] == "verified" and row["sports_player_id"] != sports_id:
            continue
        row.update(sports_player_id=sports_id, status="verified", lineup_match_ids=sorted(matches))
        row.pop("candidate_ids", None)
        reserved[sports_id] = goal_id
    return results


def audit_duplicate_candidates(catalog, goal_profiles, results):
    """Report possible duplicates for review without merging different catalog records."""
    by_details = {}
    by_sports = {}
    by_goal = {row["goal_player_id"]: row for row in results}
    for row in catalog:
        goal_id = row["player_id"]
        profile = goal_profiles.get(goal_id, {})
        birthdate = profile.get("birthdate")
        shirt = profile.get("number")
        if birthdate and shirt:
            by_details.setdefault((row["club_id"], birthdate, str(shirt)), set()).add(goal_id)
        result = by_goal[goal_id]
        candidates = set(result.get("candidate_ids", []))
        if result["sports_player_id"] is not None:
            candidates.add(result["sports_player_id"])
        for sports_id in candidates:
            by_sports.setdefault(sports_id, set()).add(goal_id)
    groups = {}
    for index, reason in ((by_details, "same GOAL club, birthdate and shirt number"),
                          (by_sports, "shared SportsAPIPro identity candidate")):
        for ids in index.values():
            if len(ids) > 1:
                groups.setdefault(tuple(sorted(ids)), []).append(reason)
    return [{"goal_player_ids": list(ids), "names": [by_goal[goal_id]["name"] for goal_id in ids],
             "evidence": sorted(set(reasons))} for ids, reasons in sorted(groups.items())]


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
