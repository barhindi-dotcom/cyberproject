"""Server-side Gemini text generation for Fantasy XI."""

import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class GeminiError(RuntimeError):
    pass


class GeminiOutputLimit(GeminiError):
    pass


class GeminiRateLimit(GeminiError):
    def __init__(self, retry_after=None):
        super().__init__("Gemini quota or rate limit reached.")
        self.retry_after = retry_after


class GeminiAPI:
    MODEL = "gemini-3.1-flash-lite"
    CREDENTIAL_SERVICE = "Fantasy XI Gemini"

    @classmethod
    def api_key(cls):
        key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not key:
            try:
                import keyring

                key = (keyring.get_password(cls.CREDENTIAL_SERVICE, "api_key") or "").strip()
            except Exception:
                raise GeminiError("Could not read the Gemini credential.") from None
        if not key or not key.isascii() or not key.isprintable():
            raise GeminiError("Gemini API key is missing or invalid.")
        return key

    def generate(self, prompt, reserve_request, *, structured=False):
        key = self.api_key()
        if not reserve_request():
            raise GeminiError("The local Gemini request budget has been reached.")
        try:
            return self._generate(prompt, key, structured)
        except GeminiOutputLimit:
            if structured:
                raise
        return self._generate(
            "הניסיון הקודם נעצר בגלל מגבלת אורך. כתוב תשובה חדשה ושלמה, עד 60 מילים או עד 11 שורות קצרות להרכב. "
            "תן את העיקר מיד וסיים את המשפט האחרון.\n" + prompt,
            key, structured=False,
        )

    def _generate(self, prompt, key, structured):
        request = Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.MODEL}:generateContent",
            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
            data=json.dumps({
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": ({"maxOutputTokens": 2048, "responseMimeType": "application/json"}
                                     if structured else {"maxOutputTokens": 768}),
            }).encode("utf-8"),
        )
        try:
            with urlopen(request, timeout=15) as response:
                payload = json.load(response)
            candidate = payload["candidates"][0]
            finish_reason = candidate.get("finishReason")
            if finish_reason in ("MAX_TOKENS", "CONTINUATION"):
                raise GeminiOutputLimit("Gemini reached its output length limit.")
            if finish_reason != "STOP":
                raise GeminiError("Gemini did not complete the response.")
            parts = candidate["content"]["parts"]
            answer = "".join(part.get("text", "") for part in parts if not part.get("thought")).strip()
        except HTTPError as error:
            code = error.code
            retry_after = error.headers.get("Retry-After", "") if error.headers else ""
            error.close()
            if code == 429:
                raise GeminiRateLimit(int(retry_after) if retry_after.isdecimal() else None) from None
            raise GeminiError(f"Gemini returned HTTP {code}.") from None
        except (URLError, OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
            raise GeminiError("Gemini did not return a readable response.") from None
        if not answer:
            raise GeminiError("Gemini returned no text.")
        return answer
