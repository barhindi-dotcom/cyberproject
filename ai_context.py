"""Verified Fantasy XI context shared by the chat and recommendations."""

from fantasy_team import FantasyTeam
from recommendation_rating import rating_rules
from scoring_rules import ASSIST_POINTS, CLEAN_SHEET, GOAL_POINTS


def game_rules():
    return {
        "game": "בוחרים שחקנים מליגת העל ומקבלים נקודות פנטזי לפי הביצועים שלהם במשחקים.",
        "lineup": {
            "size": FantasyTeam.TEAM_SIZE,
            "starting_budget_millions": FantasyTeam.BUDGET_MILLIONS,
            "max_players_per_club": FantasyTeam.MAX_PLAYERS_PER_CLUB,
            "positions": {position: [minimum, maximum]
                          for position, (minimum, maximum, _) in FantasyTeam.POSITION_LIMITS.items()},
            "captain": "הקפטן חייב להיות בהרכב. הניקוד שלו מוכפל, כולל ניקוד שלילי.",
        },
        "scoring": {
            "goal": GOAL_POINTS, "assist": ASSIST_POINTS, "own_goal": -2, "yellow": -1, "red": -5,
            "second_yellow": "הרחקה בצהוב שני מחושבת כאדום בלבד.",
            "minutes": "משתמשים בשעון 0–90. 60–89 דקות מעניקות נקודה אחת, ו־90 דקות מעניקות שתי נקודות בסך הכול.",
            "hat_trick": "שלוש נקודות פעם אחת למשחק על שלושה שערים או יותר.",
            "clean_sheet": {**CLEAN_SHEET, "condition": "לפחות 60 דקות והקבוצה לא ספגה במשחק."},
            "goalkeeper_saves": "נקודה לכל שלוש הצלות.",
            "penalty_won": "שתי נקודות גם אם השחקן שסחט את הפנדל כבש אותו.",
            "win": "נקודה לניצחון הקבוצה אחרי לפחות 60 דקות משחק.",
            "rating": "אחרי לפחות 45 דקות: ציון מתחת ל־6 מוריד 2 נקודות; 7 עד פחות מ־8 מוסיף 1; 8 עד פחות מ־9 מוסיף 2; 9 ומעלה מוסיף 3.",
            "conceded": "מגן ושוער מאבדים 1, 2 או 3 נקודות על 2, 3 או לפחות 4 ספיגות בזמן ששיחקו.",
        },
        "transfers": "ההרכב ננעל 24 שעות לפני תחילת המחזור. ההעברות נפתחות שעתיים אחרי סיומו. בהחלפה מתקבל מלוא מחיר המכירה העדכני.",
        "pricing": "לכל העמדות: שני מחזורים עם יותר מ־7 נקודות גורמים לעלייה של 0.1 מיליון. שני מחזורים עם מינוס 5 נקודות או פחות גורמים לירידה של 0.1 מיליון. נבדק המחזור הנוכחי וארבעת הקודמים. אחרי שינוי, למחזורי העבר אין זיכוי חוזר באותו כיוון. הניקוד הוא לפני כפל קפטן.",
        "data_policy": "ערך null מציין מידע חסר או נתון שממתין לאימות. אפס הוא ערך ידוע. אין להמציא נתונים חסרים.",
        "recommendation_rating": rating_rules(),
    }


def player_context(player_id, name, club, position, profile, schedule):
    rounds = [{
        "round": row["round"], "points": row["points"], "minutes": row["minutes"],
        "participation": [{key: game[key] for key in ("fixture_id", "role", "points", "minutes")}
                          for game in row["games"]],
    } for row in profile["round_chart"]]
    known_points = [row["points"] for row in rounds if row["points"] is not None]
    appearances = [{"fixture_id": game["fixture_id"], "round": row["round"], "opponent": game["opponent"],
                    "points": game["points"], "minutes": game["minutes"]}
                   for row in profile["round_chart"] for game in row["games"]
                   if game["role"] in ("starter", "substitute", "played")]
    return {
        "player_id": player_id, "name": name, "club": club, "position": position, "season": profile["season"],
        "price_millions": profile["price_millions"], "profile_status": profile["status"],
        "statistics_updated_at": profile["updated_at"],
        "recorded_season_points_before_captain": sum(known_points) if known_points else None,
        "rounds_with_recorded_points": len(known_points),
        "season_minutes": profile["statistics"].get("minutesPlayed"),
        "season_minutes_matches_measured": profile.get("field_coverage", {}).get("minutesPlayed"),
        "rounds": rounds,
        "appearances": appearances,
        **schedule,
    }
