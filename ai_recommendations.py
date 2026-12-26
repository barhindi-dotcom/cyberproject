"""Build recommendation requests and validate Gemini's structured answers."""

import json
import re

from gemini_api import GeminiError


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
