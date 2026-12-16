import hashlib
import hmac
import json
import re
import secrets
import socket
import sqlite3
import ssl
from pathlib import Path
from time import monotonic

from database import Database
from fantasy_team import FantasyTeam


class Server:
    def __init__(self, host="127.0.0.1", port=5000, database_path=None, cert_directory=None):
        self.address = (host, port)
        cert_directory = Path(cert_directory) if cert_directory is not None else Path(__file__).with_name("certs")
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.minimum_version = ssl.TLSVersion.TLSv1_2
        self.tls.load_cert_chain(cert_directory / "server-cert.pem", cert_directory / "server-key.pem")
        self.fantasy_team = FantasyTeam()
        self.database = Database(database_path)
        self.sessions = {}

    def _authenticate(self, action, message):
        username = message.get("username")
        password = message.get("password")
        if not isinstance(username, str) or not re.fullmatch(r"[A-Za-z0-9_]{3,32}", username):
            raise ValueError("Use 3 to 32 letters, digits or underscores for the username.")
        if not isinstance(password, str) or not 12 <= len(password) <= 128:
            raise ValueError("Use a password of 12 to 128 characters.")
        username = username.lower()
        user = self.database.find_user(username) if action == "login" else None
        salt = user[1] if user else secrets.token_bytes(16)
        try:
            password_bytes = password.encode("utf-8")
        except UnicodeError:
            raise ValueError("Password contains invalid characters.") from None
        password_hash = hashlib.pbkdf2_hmac("sha256", password_bytes, salt, 600_000)
        if action == "register":
            if not self.database.create_user(username, salt, password_hash):
                raise ValueError("Username already exists.")
            return {"ok": True}

        if user is None or not hmac.compare_digest(password_hash, user[2]):
            raise ValueError("Incorrect username or password.")
        now = monotonic()
        self.sessions = {
            token: session for token, session in self.sessions.items() if session[1] > now
        }
        token = secrets.token_urlsafe(32)
        self.sessions[token] = (user[0], now + 900)
        return {"ok": True, "token": token}

    def _handle_team_request(self, message):
        if not isinstance(message, dict):
            raise ValueError("Unknown request.")
        action = message.get("action")
        if action in ("register", "login"):
            return self._authenticate(action, message)
        if action in ("load_team", "save_team"):
            token = message.get("token")
            session = self.sessions.get(token) if isinstance(token, str) else None
            if session is None or session[1] <= monotonic():
                raise ValueError("Please log in to access your team.")
            user_id = session[0]
        if action == "load_team":
            return {"ok": True, "team": self.database.load_team(user_id)}
        if action not in ("validate_team", "save_team"):
            raise ValueError("Unknown request.")

        player_ids = message.get("player_ids")
        captain_id = message.get("captain_id")
        total = self.fantasy_team.validate(player_ids, captain_id)
        if action == "save_team":
            self.database.save_team(user_id, player_ids, captain_id)
        return {"ok": True, "total_millions": total}

    def _reply(self, request):
        if request == b"PING\n":
            return b"PONG\n"
        if not request.endswith(b"\n"):
            return b"ERROR\n"

        try:
            message = json.loads(request.decode("utf-8"))
        except (ValueError, RecursionError):
            return b"ERROR\n"

        try:
            response = self._handle_team_request(message)
        except ValueError as error:
            response = {"ok": False, "error": str(error)}
        except sqlite3.Error:
            response = {"ok": False, "error": "Could not access the team database."}
        return (json.dumps(response) + "\n").encode("utf-8")

    def serve_forever(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(self.address)
            listener.listen()
            print(f"Listening on {listener.getsockname()}", flush=True)

            while True:
                connection, _ = listener.accept()
                with connection:
                    connection.settimeout(5)
                    try:
                        with self.tls.wrap_socket(connection, server_side=True) as secure_connection:
                            with secure_connection.makefile("rb") as messages:
                                request = messages.readline(4097)
                            if len(request) > 4096:
                                secure_connection.sendall(b"ERROR\n")
                            elif request:
                                secure_connection.sendall(self._reply(request))
                    except OSError:
                        print("Client connection interrupted.", flush=True)


if __name__ == "__main__":
    try:
        Server().serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    except FileNotFoundError as error:
        raise SystemExit(f"Server file missing: {error}. Run generate_tls_certificate.py to set up TLS.") from None
