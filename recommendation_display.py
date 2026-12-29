"""Shared Hebrew recommendation text for player views."""


def recommendation_text(record, *, include_score=True):
    if not record:
        return "ציון ההמלצה עדיין לא זמין"
    text = f"{record['score']}/10 · {record['reason']}" if include_score else record["reason"]
    if record.get("stale"):
        text += " · ממתינה לעדכון"
    if record.get("low_confidence"):
        text += " · ודאות נמוכה"
    return text
