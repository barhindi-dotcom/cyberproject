"""Current Fantasy XI scoring adjustments for verified match records."""

from match_minutes import minutes_bonus

CLEAN_SHEET = {"GK": 3, "DEF": 2, "MID": 1, "FWD": 0}
GOAL_POINTS = {"GK": 5, "DEF": 4, "MID": 3, "FWD": 3}
ASSIST_POINTS = {"GK": 3, "DEF": 3, "MID": 2, "FWD": 2}

POINT_REASONS = {
    "minutes_60": "60–89 דקות", "minutes_90": "90 דקות",
    "goals": "שערים", "assists": "בישולים", "clean_sheet": "שערים נקיים",
    "win": "ניצחונות עם 60 דקות לפחות", "saves": "שלשות הצלות",
    "penalties": "פנדלים שסחט", "rating": "משחקים עם בונוס או קנס דירוג",
    "hat_trick": "שלושער", "yellow": "צהובים", "red": "אדומים",
    "own_goals": "שערים עצמיים", "conceded": "משחקים עם קנס ספיגות",
}


def match_point_items(event):
    """Return (quantity, points) for every scoring rule in one match."""
    minutes = event.get("minutes")
    tier = minutes_bonus(minutes) if type(minutes) is int else event.get("minutes_bonus", 0)
    position = event.get("position")
    current = "legacy_total_points" in event
    goals, assists = event.get("goals", 0), event.get("assists", 0)
    yellows, reds = event.get("yellow_cards", 0), event.get("red_cards", 0)
    own_goals = event.get("own_goals", 0)
    clean, win = event.get("clean_sheet_bonus", 0), event.get("win_points", 0)
    saves, penalties = event.get("save_points", 0), event.get("penalty_won_points", 0)
    rating, conceded = event.get("rating_points", 0), event.get("conceded_points", 0)
    hat_trick = event.get("hat_trick_bonus", 0)
    return {
        "minutes_60": (int(tier == 1), int(tier == 1)),
        "minutes_90": (int(tier == 2), 2 * int(tier == 2)),
        "goals": (goals, goals * (GOAL_POINTS.get(position, 3) if current else 3)),
        "assists": (assists, assists * (ASSIST_POINTS.get(position, 2) if current else 2)),
        "clean_sheet": (int(bool(clean)), clean),
        "win": (win, win),
        "saves": (saves, saves),
        "penalties": (penalties // 2, penalties),
        "rating": (int(bool(rating)), rating),
        "hat_trick": (int(bool(hat_trick)), hat_trick),
        "yellow": (yellows, -yellows),
        "red": (reds, -5 * reds),
        "own_goals": (own_goals, -2 * own_goals),
        "conceded": (int(bool(conceded)), conceded),
    }


def rescore_player(event, position, own_score, opponent_score, statistics):
    if "total_points" not in event or position not in CLEAN_SHEET:
        return event
    result = dict(event)
    legacy_points = result.setdefault("legacy_total_points", result["total_points"])
    legacy_clean = result.setdefault("legacy_clean_sheet_bonus", result.get("clean_sheet_bonus", 0))
    minutes = event.get("minutes", 0)
    clean = CLEAN_SHEET[position] if minutes >= 60 and (opponent_score == 0 or
                                                        opponent_score is None and legacy_clean > 0) else 0
    saves = statistics.get("saves")
    rating = statistics.get("rating")
    penalties = statistics.get("penaltyWon")
    conceded = event.get("goals_conceded_on_pitch")
    rating_points = 0
    if minutes >= 45 and type(rating) in (int, float):
        rating_points = 3 if rating >= 9 else 2 if rating >= 8 else 1 if rating >= 7 else -2 if rating < 6 else 0
    appeared = event.get("appeared", minutes > 0)
    bonus = {
        "clean_sheet_bonus": clean,
        "save_points": saves // 3 if position == "GK" and appeared and type(saves) is int else 0,
        "penalty_won_points": 2 * penalties if appeared and type(penalties) is int else 0,
        "win_points": int(minutes >= 60 and own_score is not None and opponent_score is not None and own_score > opponent_score),
        "rating_points": rating_points,
        "conceded_points": -min(3, max(0, conceded - 1)) if position in ("GK", "DEF") and appeared and type(conceded) is int else 0,
    }
    result.update(bonus)
    result["total_points"] = legacy_points - legacy_clean + sum(bonus.values()) + (
        (GOAL_POINTS[position] - 3) * event.get("goals", 0) + (ASSIST_POINTS[position] - 2) * event.get("assists", 0)
    )
    return result
