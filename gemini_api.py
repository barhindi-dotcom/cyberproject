"""Server-side Gemini text generation for Fantasy XI."""

import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from api_monitor import observe_provider


class GeminiError(RuntimeError):
    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class GeminiOutputLimit(GeminiError):
    provider_responded = True


class GeminiRateLimit(GeminiError):
    def __init__(self, retry_after=None):
        super().__init__("Gemini quota or rate limit reached.", 429)
        self.retry_after = retry_after


class GeminiAPI:
    MODEL = "gemini-3.1-flash-lite"
    CREDENTIAL_SERVICE = "Fantasy XI Gemini"
    observer = None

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
        try:
            key = self.api_key()
        except GeminiError:
            with observe_provider(self.observer, "request", GeminiError):
                raise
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
        with observe_provider(self.observer, "request", GeminiError):
            return self._generate_response(prompt, key, structured)

    def check_connection(self):
        with observe_provider(self.observer, "check", GeminiError):
            request = Request(f"https://generativelanguage.googleapis.com/v1beta/models/{self.MODEL}",
                              headers={"x-goog-api-key": self.api_key()})
            try:
                with urlopen(request, timeout=10) as response:
                    model = json.load(response)
                if (model.get("name") != f"models/{self.MODEL}"
                        or "generateContent" not in model.get("supportedGenerationMethods", [])):
                    raise GeminiError("The configured Gemini model was not verified.")
            except HTTPError as error:
                error.close()
                raise GeminiError("Gemini model check failed.", error.code) from None
            except (OSError, ValueError, TypeError, AttributeError, RecursionError):
                raise GeminiError("Gemini model check failed.") from None

    def _generate_response(self, prompt, key, structured):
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
            raise GeminiError(f"Gemini returned HTTP {code}.", code) from None
        except (URLError, OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
            raise GeminiError("Gemini did not return a readable response.") from None
        if not answer:
            raise GeminiError("Gemini returned no text.")
        return answer
