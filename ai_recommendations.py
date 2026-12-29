"""Build recommendation requests and validate Gemini's structured answers."""

import json
import re

from gemini_api import GeminiError
from recommendation_rating import rating_rules


def recommendation_version(data):
    # A new league-wide price median alone does not invalidate unrelated players.
    return json.dumps({key: value for key, value in data.items()
                       if key not in ("schedule_updated_at", "position_median_price_millions")},
                      sort_keys=True, ensure_ascii=False, separators=(",", ":"))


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
        "כתוב חוות דעת קצרה על בחירת כל שחקן לשלושת המחזורים הקרובים. "
        "פתח בהסבר טבעי של הגורמים המרכזיים שכדאי לשקול, בלי תווית קבועה. "
        "אם יש מדד חלש במיוחד, ציין אותו בנוסף להסבר המרכזי. "
        "בסס את חוות הדעת בראש ובראשונה על הציון שחושב בשרת ועל פירוט המדדים. "
        "השתמש בערכי המדדים, במשקלם ובתרומתם כדי להצביע על הגורם המשמעותי ביותר לציון, "
        "או על תקרה שהגבילה אותו. אין לשנות את הציון או לתת ציון חלופי. "
        "אם weakest_low_component אינו null, כתוב במפורש שמדד זה „הוריד את הציון״. "
        "ציין את שם המדד בעברית לפי name_he ואת הערך המנורמל שלו מתוך 100, עם ספרה אחת אחרי הנקודה. "
        "אם cap שווה 10, אין תקרה. אל תשתמש במילים תקרה, הגבלה, הוגבל או מגביל בהקשר של מדד חלש. "
        "מידע חסר הוא null. הסתמך רק על הנתונים בקלט. "
        "החזר מערך JSON בלבד עם player_id ו־reason כמשפט אחד בעברית, עד 160 תווים.\n"
        + json.dumps({"rating_rules": rating_rules(), "players": players}, ensure_ascii=False, allow_nan=False)
    )


def display_opinion(reason, rating):
    weak = rating.get("weakest_low_component")
    if weak is None:
        return reason
    labels = rating_rules()["components"]
    metric = labels[weak["key"]]["name_he"]
    value = f"{weak['normalized']:.1f}"
    if rating["cap"] == 10:
        reason = re.sub(r"הציון הוגבל (?:בגלל|עקב)", "הציון ירד בגלל", reason)
        reason = re.sub(r"מגביל(?:ה)? את הציון", "הוריד את הציון", reason)
    if metric in reason and value in reason and "הוריד את הציון" in reason:
        return reason
    separator = " " if reason.endswith((".", "!", "?")) else ". "
    return f"{reason}{separator}מדד {metric} היה נמוך ({value} מתוך 100) והוריד את הציון."


def parse_recommendations(answer, player_ids):
    try:
        rows = json.loads(answer)
        if type(rows) is not list or len(rows) != len(player_ids):
            raise ValueError
        result = {}
        for row in rows:
            player, reason = row["player_id"], row["reason"]
            if (player not in player_ids or player in result
                    or not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 160
                    or "\n" in reason or not re.search("[א-ת]", reason)):
                raise ValueError
            result[player] = {"reason": reason.strip(), "opinion_version": 1}
        return result
    except (ValueError, TypeError, KeyError):
        raise GeminiError("Gemini returned invalid player recommendations.") from None
