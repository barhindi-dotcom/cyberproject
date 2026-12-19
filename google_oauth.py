"""Server-side Google OpenID Connect authorization-code flow."""

import base64
import hashlib
import json
import secrets
from functools import partial
from pathlib import Path
from threading import Lock
from time import monotonic
from urllib.parse import urlencode

import requests
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2 import id_token


CONFIG_PATH = Path(__file__).with_name(".google-oauth-client.json")
AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"


def read_config(path=CONFIG_PATH):
    try:
        config = json.loads(Path(path).read_text(encoding="utf-8"))["installed"]
        client_id = config["client_id"]
        client_secret = config["client_secret"]
        if not isinstance(client_id, str) or not client_id.endswith(".apps.googleusercontent.com"):
            raise ValueError
        if not isinstance(client_secret, str) or not client_secret:
            raise ValueError
    except (OSError, KeyError, TypeError, ValueError):
        raise ValueError("Google sign-in is not configured. Import a Desktop app OAuth client JSON.") from None
    return client_id, client_secret


class GoogleOAuth:
    """Keep one-time OAuth challenges and verified account-setup tickets on the server."""

    def __init__(self, config_path=CONFIG_PATH):
        self.config_path = config_path
        self._lock = Lock()
        self._flows = {}
        self._profiles = {}

    @staticmethod
    def _prune(records, now):
        for key in list(records):
            if records[key][0] <= now:
                del records[key]

    def begin(self, port):
        if type(port) is not int or not 1024 <= port <= 65535:
            raise ValueError("Invalid Google callback port.")
        client_id, secret = read_config(self.config_path)
        redirect_uri = f"http://127.0.0.1:{port}/oauth2callback"
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        with self._lock:
            now = monotonic()
            self._prune(self._flows, now)
            if len(self._flows) >= 256:
                raise ValueError("Too many Google sign-in attempts. Try again shortly.")
            self._flows[state] = (now + 300, redirect_uri, nonce, verifier, client_id, secret)
        url = AUTH_ENDPOINT + "?" + urlencode({
            "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code",
            "scope": "openid email", "state": state, "nonce": nonce, "prompt": "select_account",
            "code_challenge": challenge, "code_challenge_method": "S256",
        })
        return {"state": state, "url": url}

    def finish(self, state, code):
        if not 1 <= len(code) <= 2048 or not 1 <= len(state) <= 128:
            raise ValueError("Invalid Google authorization response.")
        with self._lock:
            flow = self._flows.pop(state, None)
        if flow is None or flow[0] <= monotonic():
            raise ValueError("Google sign-in expired. Start again.")
        _, redirect_uri, nonce, verifier, client_id, secret = flow
        try:
            response = requests.post(TOKEN_ENDPOINT, data={
                "code": code, "client_id": client_id, "client_secret": secret,
                "redirect_uri": redirect_uri, "code_verifier": verifier, "grant_type": "authorization_code",
            }, timeout=8, allow_redirects=False)
            if response.status_code != 200:
                raise ValueError("Google rejected authorization.")
            token = response.json()["id_token"]
            # Allow a small difference between the desktop/server clock and Google's clock.
            claims = id_token.verify_oauth2_token(
                token, partial(Request(), timeout=8), client_id, clock_skew_in_seconds=30
            )
            if claims.get("nonce") != nonce or claims.get("email_verified") is not True:
                raise ValueError("Google identity could not be verified.")
            subject, email = claims["sub"], claims["email"]
            if not isinstance(subject, str) or not 1 <= len(subject) <= 255:
                raise ValueError("Invalid Google account identifier.")
            if not isinstance(email, str) or not 3 <= len(email) <= 254 or "@" not in email:
                raise ValueError("Invalid Google email address.")
        except (requests.RequestException, GoogleAuthError, ValueError, KeyError, TypeError):
            raise ValueError("Google sign-in could not be verified. Please try again.") from None
        return subject, email

    def new_profile(self, subject, email):
        ticket = secrets.token_urlsafe(32)
        with self._lock:
            now = monotonic()
            self._prune(self._profiles, now)
            if len(self._profiles) >= 256:
                raise ValueError("Too many pending sign-ins. Try again shortly.")
            self._profiles[ticket] = (now + 300, subject, email)
        return ticket

    def complete(self, ticket, action):
        with self._lock:
            record = self._profiles.get(ticket)
            if record is None or record[0] <= monotonic():
                self._profiles.pop(ticket, None)
                raise ValueError("Google account setup expired. Start again.")
            result = action(record[1], record[2])
            del self._profiles[ticket]
            return result
