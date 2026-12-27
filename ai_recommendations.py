"""Build recommendation requests and validate Gemini's structured answers."""

import json
import re

from gemini_api import GeminiError


def recommendation_version(data):
    # A new league-wide price median alone does not invalidate unrelated players.
    return json.dumps({key: value for key, value in data.items()
                       if key not in ("schedule_updated_at", "position_median_price_millions")},
                      sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def recent_match_form(matches):
    recent = matches[-3:]
    points = [match["points"] for match in recent]
    roles = [match["role"] for match in matches[-5:]]
    cap = 10
    if roles == ["absent"] * 5:
        cap = 3
    elif roles == ["bench"] * 5:
        cap = 5
    return {
        "recent_matches": recent,
        "last_five_squad_roles": roles,
        "last_three_fantasy_points": sum(points) if len(points) == 3 and None not in points else None,
        "maximum_score": cap,
    }


class RecommendationSync:
    BATCH_SIZE = 8

    def __init__(self, database, season, collect, generate):
        self.database = database
        self.season = season
        self.collect = collect
        self.generate = generate

    def step(self, player_ids, now, *, queued=False):
        saved = self.database.ai_recommendations(self.season)
        pending = []
        freshness = []
        unchanged = []
        for data in self.collect(player_ids, now):
            player = data["player_id"]
            previous = saved.get(player)
            version = recommendation_version(data)
            stale = previous is None or previous["input_version"] != version
            if previous is not None and bool(previous.get("stale")) != stale:
                freshness.append((player, previous["input_version"], stale))
            if stale:
                pending.append((previous["generated_at"] if previous else -1, player, data, version))
            else:
                unchanged.append(player)
        self.database.update_ai_recommendation_freshness(self.season, freshness)
        if queued:
            self.database.finish_queued_recommendations(self.season, unchanged)
        batch = sorted(pending, key=lambda row: row[:2])[:self.BATCH_SIZE]
        if not batch:
            return 0
        results = self.generate([row[2] for row in batch])
        self.database.save_ai_recommendations(
            self.season, [(player, version, results[player]) for _, player, _, version in batch], now
        )
        if queued:
            self.database.finish_queued_recommendations(self.season, results)
        return len(batch)


def recommendation_prompt(players):
    return (
        "קבע בעצמך ציון המלצה לכל שחקן לפי צפי נקודות הפנטזי בשלושת המחזורים הקרובים. "
        "תן את המשקל הגדול ביותר לסך נקודות הפנטזי בשלושת משחקי הקבוצה האחרונים. "
        "השתמש גם במגמה, עולה או יורדת, לפי סדר הניקוד והדקות מהישן לחדש, ובסיכוי לשחק לפי מצב הסגל. "
        "התחשב במשחקים הקרובים כשיש נתונים. השווה מחיר לחציון באותה עמדה וביחס לצפי הנקודות. "
        "המחיר לבדו יכול לשנות את הציון בנקודה אחת לכל היותר. שחקן זול לא מקבל ציון גבוה רק כי הוא זול. "
        "כבד את maximum_score: עד 3 אם נעדר מהסגל בכל חמשת המשחקים, ועד 5 אם ישב בספסל בכולם בלי לשחק. "
        "מידע חסר הוא null. אל תנחש יריבות, נתונים, חוזק קבוצה או קושי של יריבה שאינם מבוססים על הקלט. "
        "אם חסר ניקוד או לוח משחקים ציין ודאות נמוכה. היעדרות או ספסל מאומתים הם 0 נקודות בפועל. "
        "החזר מערך JSON בלבד, עם אובייקט אחד לכל שחקן ובו player_id, score כמספר שלם מ־1 עד 10, "
        "ו־reason כמשפט אחד קצר בעברית, עד 160 תווים. התייחס לנתונים בלבד.\n"
        + json.dumps(players, ensure_ascii=False, allow_nan=False)
    )


def parse_recommendations(answer, player_ids):
    try:
        rows = json.loads(answer)
        if type(rows) is not list or len(rows) != len(player_ids):
            raise ValueError
        result = {}
        for row in rows:
            player, score, reason = row["player_id"], row["score"], row["reason"]
            if (player not in player_ids or player in result or type(score) is not int or not 1 <= score <= 10
                    or not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 160
                    or "\n" in reason or not re.search("[א-ת]", reason)):
                raise ValueError
            result[player] = {"score": score, "reason": reason.strip()}
        return result
    except (ValueError, TypeError, KeyError):
        raise GeminiError("Gemini returned invalid player recommendations.") from None
