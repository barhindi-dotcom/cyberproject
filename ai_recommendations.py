"""Build recommendation requests and validate Gemini's structured answers."""

import json
import re

from gemini_api import GeminiError


def recommendation_version(data):
    # Repeated schedule polls with unchanged fixtures do not invalidate results.
    return json.dumps({key: value for key, value in data.items() if key != "schedule_updated_at"},
                      sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class RecommendationSync:
    BATCH_SIZE = 8

    def __init__(self, database, season, collect, generate):
        self.database = database
        self.season = season
        self.collect = collect
        self.generate = generate

    def step(self, player_ids, now):
        saved = self.database.ai_recommendations(self.season)
        pending = []
        freshness = []
        for data in self.collect(player_ids, now):
            player = data["player_id"]
            previous = saved.get(player)
            version = recommendation_version(data)
            stale = previous is None or previous["input_version"] != version
            if previous is not None and bool(previous.get("stale")) != stale:
                freshness.append((player, previous["input_version"], stale))
            if stale:
                pending.append((previous["generated_at"] if previous else -1, player, data, version))
        self.database.update_ai_recommendation_freshness(self.season, freshness)
        batch = sorted(pending, key=lambda row: row[:2])[:self.BATCH_SIZE]
        if not batch:
            return 0
        results = self.generate([row[2] for row in batch])
        self.database.save_ai_recommendations(
            self.season, [(player, version, results[player]) for _, player, _, version in batch], now
        )
        return len(batch)


def recommendation_prompt(players):
    return (
        "הערך כל שחקן פנטזי לפי צפי נקודות בשלושת המחזורים הקרובים ביחס למחיר ולעמדה. "
        "השתמש במחיר החציוני בעמדה, ביריבות ובבית/חוץ במשחקים הקרובים ובשלוש ההופעות האחרונות. "
        "מידע חסר הוא null. אל תנחש יריבות, נתונים, חוזק קבוצה או קושי של יריבה שאינם מבוססים על הקלט. "
        "אם חסרות הופעות או חסר לוח משחקים ציין ודאות נמוכה. "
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
