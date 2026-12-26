"""Shared Hebrew recommendation text for player views."""


def recommendation_text(record):
    if not record:
        return "המלצת Gemini עדיין לא זמינה"
    text = f"{record['score']}/10 · {record['reason']}"
    if record.get("stale"):
        text += " · ממתינה לעדכון"
    if record.get("low_confidence"):
        text += " · ודאות נמוכה"
    return text
