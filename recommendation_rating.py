"""Deterministic player recommendation scores and their component breakdown."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from math import floor


WEIGHTS = (("points", 35), ("minutes", 30), ("value", 15), ("opponents", 10), ("trend", 10))
SCALE_START, SCALE_END = 10, 95
LOW_COMPONENT_THRESHOLD = 25
OPPONENT_WEIGHTS = (3, 2, 1)
NEUTRAL_OPPONENT_EASE = 50


def convert_rating(weighted):
    return max(1, min(10, 1 + 9 * (weighted - SCALE_START) / (SCALE_END - SCALE_START)))


def opponent_ease(standings):
    if len(standings) < 2:
        return {}
    return {row["team_id"]: opponent_ease_at_rank(row["rank"], len(standings)) for row in standings}


def opponent_ease_at_rank(rank, team_count):
    return 100 * (rank - 1) / (team_count - 1)


def opponent_breakdown(fixtures, standings):
    table = {row["team_id"]: row for row in standings}
    ease = opponent_ease(standings)
    games = []
    for index, weight in enumerate(OPPONENT_WEIGHTS):
        fixture = fixtures[index] if index < len(fixtures) else {}
        rival = fixture.get("rival_id")
        known = rival in ease
        games.append({**fixture, "weight": weight, "rank": table[rival]["rank"] if known else None,
                      "ease": ease.get(rival, NEUTRAL_OPPONENT_EASE), "estimated": not known})
    return games


def rating_rules():
    labels = {"points": "נקודות אחרונות", "minutes": "דקות משחק", "value": "תמורה למחיר",
              "opponents": "נוחות היריבות הקרובות", "trend": "מגמת ניקוד"}
    methods = {
        "points": "סך נקודות הפנטזי לפני כפל קפטן בשלושת משחקי הליגה האחרונים של הקבוצה, כאחוזון בעמדה.",
        "minutes": "דקות בשלושת משחקי הקבוצה האחרונים חלקי 270, באחוזים ובאותו סולם לכל העמדות.",
        "value": "ממוצע נקודות הפנטזי למשחק ששוחק העונה חלקי המחיר הנוכחי במיליונים, כאחוזון בעמדה.",
        "opponents": ("נוחות שלוש היריבות הקרובות לפי המיקום בטבלת ליגת העל המאומתת, "
                      "במשקלים 3, 2, 1 מהקרובה לרחוקה. המקום הראשון מקבל 0 והאחרון 100."),
        "trend": "ההפרש בין נקודות בשלושת המשחקים האחרונים לשלושת המשחקים שקדמו להם, כאחוזון בעמדה.",
    }
    return {
        "components": {key: {"name_he": labels[key], "weight_percent": weight, "method": methods[key]}
                       for key, weight in WEIGHTS},
        "aggregation": "כל מדד מנורמל ל־0–100. התרומה שלו היא הערך המנורמל כפול המשקל חלקי 100. מחברים את התרומות.",
        "conversion": (f"ציון משוקלל עד {SCALE_START} ממופה ל־1, מ־{SCALE_END} ומעלה ל־10, "
                       "וביניהם המיפוי לינארי."),
        "caps": "אחרי ההמרה: עד 3 אם היה מחוץ לסגל בכל חמשת משחקי הקבוצה האחרונים, עד 5 אם נשאר בספסל בכולם.",
        "missing": "אי־שיתוף מאומת הוא אפס. מידע חסר מקבל ערך מנורמל ניטרלי של 50 ומסומן כציון זמני.",
        "weak_component": (f"מדד מנורמל של {LOW_COMPONENT_THRESHOLD} מתוך 100 ומטה נחשב נמוך במיוחד. "
                           "יש לציין את שם המדד הנמוך ביותר ואת הערך שלו. "
                           "מדד חסר או מדד יריבות שמבוסס על לוח חלקי אינו ראיה לחולשה."),
        "display": "הציון הראשי מעוגל למספר שלם. בפירוט מוצג הציון אחרי התקרה עם ספרה אחת אחרי הנקודה.",
    }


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
        weak = min((component for component in components
                    if component["value"] is not None and component["normalized"] <= LOW_COMPONENT_THRESHOLD
                    and not (component["key"] == "opponents" and row["opponents_missing"])),
                   key=lambda component: component["normalized"], default=None)
        ratings[player] = {
            "score": floor(score + .5), "full_score": score, "weighted": weighted,
            "cap": row["cap"], "components": components,
            "weakest_low_component": weak,
            "low_confidence": row["opponents_missing"] or any(component["value"] is None for component in components),
        }
    return ratings
