"""Deterministic player recommendation scores and their component breakdown."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from math import floor


WEIGHTS = (("points", 35), ("minutes", 30), ("value", 15), ("opponents", 10), ("trend", 10))
SCALE_START, SCALE_END = 10, 95


def convert_rating(weighted):
    return max(1, min(10, 1 + 9 * (weighted - SCALE_START) / (SCALE_END - SCALE_START)))


def match_form(fixtures, games):
    def total(ids, field):
        values = [0 if games.get(key, {}).get("role") in ("absent", "bench")
                  else games.get(key, {}).get(field) for key in ids]
        return sum(values) if len(values) == 3 and None not in values else None

    points = total(fixtures[-3:], "points")
    previous = total(fixtures[-6:-3], "points")
    played = [game["points"] for game in games.values()
              if game["role"] in ("starter", "substitute", "played") and game["points"] is not None]
    roles = [games.get(key, {}).get("role") for key in fixtures[-5:]]
    return {
        "points": points, "minutes": total(fixtures[-3:], "minutes"),
        "average": sum(played) / len(played) if played else None,
        "trend": points - previous if points is not None and previous is not None else None,
        "cap": 3 if roles == ["absent"] * 5 else 5 if roles == ["bench"] * 5 else 10,
    }


def calculate_ratings(players):
    pools = defaultdict(list)
    for row in players.values():
        for key in ("points", "value", "trend"):
            if row[key] is not None:
                pools[row["position"], key].append(row[key])
    for pool in pools.values():
        pool.sort()

    ratings = {}
    for player, row in players.items():
        components = []
        for key, weight in WEIGHTS:
            value = row[key]
            if value is None:
                normalized = 50
            elif key == "minutes":
                normalized = 100 * value / 270
            elif key == "opponents":
                normalized = value
            else:
                pool = pools[row["position"], key]
                normalized = 50 * (bisect_left(pool, value) + bisect_right(pool, value)) / len(pool)
            components.append({"key": key, "weight": weight, "value": value,
                               "normalized": normalized, "contribution": normalized * weight / 100})
        weighted = sum(component["contribution"] for component in components)
        stretched = convert_rating(weighted)
        score = min(row["cap"], stretched)
        ratings[player] = {
            "score": floor(score + .5), "full_score": score, "weighted": weighted,
            "cap": row["cap"], "components": components,
            "low_confidence": row["opponents_missing"] or any(component["value"] is None for component in components),
        }
    return ratings
