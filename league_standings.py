"""Validate and compare current Ligat Ha'Al standings."""

from collections import defaultdict

from sports_fixture_fallback import TEAM_IDS, TEAM_NAMES, normalize_name


FIELDS = ("rank", "played", "wins", "draws", "losses", "scored", "conceded", "points")


def sports_rows(rows):
    return [
        {"rank": row["position"], "team": row["teamName"], "team_id": row["teamId"],
         "played": row["played"], "wins": row["won"], "draws": row["drawn"], "losses": row["lost"],
         "scored": row["goalsFor"], "conceded": row["goalsAgainst"], "points": row["points"],
         "updated_at": row.get("updatedAt"),
         **({"goal_difference": row["goalDifference"]} if "goalDifference" in row else {})}
        for row in rows
    ]


def goal_rows(rows):
    return [{**row, "team_id": TEAM_IDS.get(row["team_id"])} for row in rows]


def validate_standings(rows, season):
    if (len(rows) != 14 or {row["team_id"] for row in rows} != set(TEAM_IDS.values())
            or {row["rank"] for row in rows} != set(range(1, 15))):
        raise ValueError("Incomplete teams or duplicate ranking.")
    for row in rows:
        if any(type(row[field]) is not int for field in FIELDS):
            raise ValueError(f"Invalid numeric field for team {row['team_id']}.")
        if any(row[field] < 0 for field in FIELDS if field != "points"):
            raise ValueError(f"Negative match or goal total for team {row['team_id']}.")
        played = row["wins"] + row["draws"] + row["losses"]
        deduction = 9 if season == "2026/2027" and row["team_id"] == 61702 else 0
        if row["played"] != played or row["points"] != 3 * row["wins"] + row["draws"] - deduction:
            raise ValueError(f"Inconsistent games or points for team {row['team_id']}.")
        if row.get("goal_difference", row["scored"] - row["conceded"]) != row["scored"] - row["conceded"]:
            raise ValueError(f"Inconsistent goal difference for team {row['team_id']}.")
    for left, right in (("wins", "losses"), ("scored", "conceded")):
        if sum(row[left] for row in rows) != sum(row[right] for row in rows):
            raise ValueError(f"League totals differ for {left} and {right}.")
    return {row["team_id"]: row for row in rows}


def standings_differences(goal, sports):
    return [{"team": goal[team]["team"], "team_id": team, "field": field,
             "goal": goal[team][field], "sports": sports[team][field]}
            for team in goal for field in FIELDS if goal[team][field] != sports[team][field]]


def confirmed_advance(candidate, previous, fixtures):
    """Accept a newer snapshot only when locally known results substantiate it."""
    if (any(row["played"] < previous[team]["played"] for team, row in candidate.items())
            or not any(row["played"] > previous[team]["played"] for team, row in candidate.items())):
        return False
    totals = defaultdict(lambda: [0, 0, 0, 0, 0, 0])
    for home, away, home_goals, away_goals in fixtures:
        clubs = [TEAM_NAMES.get(normalize_name(name)) for name in (home, away)]
        for team, gf, ga in ((clubs[0], home_goals, away_goals), (clubs[1], away_goals, home_goals)):
            values = totals[team]
            values[0] += 1
            values[1] += gf > ga
            values[2] += gf == ga
            values[3] += gf < ga
            values[4] += gf
            values[5] += ga
    return all(list(row[field] for field in FIELDS[1:-1]) == totals[team] for team, row in candidate.items())
