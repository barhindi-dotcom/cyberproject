import json
import re
import secrets
import socket
import sqlite3
import ssl
from pathlib import Path
from threading import BoundedSemaphore, Lock, Thread
from time import monotonic, sleep, time

from database import Database, hash_password
from email_service import EmailDeliveryError, GmailSender, normalize_email
from fantasy_team import FantasyTeam
from football_api import FootballAPI, FootballAPIError
from load_limits import ConnectionLimiter, RateLimiter
from protocol import MAX_MESSAGE_BYTES, decode_request, validate_request
from round_schedule import RoundSchedule
from round_admin import import_fixture
from security_log import SecurityLog


class Server:
    MAX_CONNECTIONS = 16

    def __init__(self, host="127.0.0.1", port=5000, database_path=None, cert_directory=None,
                 security_log_path=None, mail_sender=None):
        self.address = (host, port)
        cert_directory = Path(cert_directory) if cert_directory is not None else Path(__file__).with_name("certs")
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.minimum_version = ssl.TLSVersion.TLSv1_2
        self.tls.load_cert_chain(cert_directory / "server-cert.pem", cert_directory / "server-key.pem")
        self.fantasy_team = FantasyTeam()
        self.database = Database(database_path)
        self._mail_sender = mail_sender
        log_path = security_log_path or Path(self.database.path).with_name("security.log")
        self.security_log = SecurityLog(log_path)
        catalog = json.loads(Path(__file__).with_name("players.json").read_text(encoding="utf-8"))
        self.season = catalog["season"]
        self.round_schedule = RoundSchedule(self.database, catalog["season"], catalog["league_id"])
        self.sessions = {}
        self._sessions_lock = Lock()
        self._connection_slots = BoundedSemaphore(self.MAX_CONNECTIONS)
        self._source_limits = ConnectionLimiter(max_active=4, burst=40, per_second=5)
        self._account_limits = RateLimiter(burst=12, per_second=2)

    def _email_sender(self):
        sender = self._mail_sender or GmailSender.configured()
        if sender is None:
            raise ValueError("Email delivery is not configured. Set up the Gmail sender on the server.")
        return sender

    @staticmethod
    def _verification_code():
        code = f"{secrets.randbelow(1_000_000):06d}"
        salt = secrets.token_bytes(16)
        return code, salt, hash_password(code.encode("ascii"), salt)

    def _send_verification(self, sender, address, code, user_id, source_ip):
        try:
            sender.send_code(address, code)
        except EmailDeliveryError:
            self.security_log.record("email_delivery_failed", source_ip=source_ip, user_id=user_id)
            return {"ok": True, "verification_required": True, "email_sent": False}
        self.security_log.record("email_verification_sent", source_ip=source_ip, user_id=user_id)
        return {"ok": True, "verification_required": True, "email_sent": True}

    def _authenticate(self, action, message, source_ip=None):
        username = message["username"].strip()
        password = message["password"]
        if action == "register" or "@" not in username:
            if not re.fullmatch(r"[A-Za-z0-9_]{3,32}", username):
                self.security_log.record("invalid_username", source_ip=source_ip)
                raise ValueError("Use 3 to 32 letters, digits or underscores for the username.")
        else:
            username = normalize_email(username)
        username = username.lower()
        password_bytes = None
        if 8 <= len(password) <= 12:
            try:
                password_bytes = password.encode("utf-8")
            except UnicodeError:
                pass

        if action == "register":
            address = normalize_email(message["email"])
            if password_bytes is None:
                raise ValueError("Use a password of 8 to 12 valid characters.")
            if not any(character.isalpha() for character in password) or not any(
                character.isdecimal() for character in password
            ):
                raise ValueError("Password must contain at least one letter and one digit.")
            sender = self._email_sender()
            salt = secrets.token_bytes(16)
            password_hash = hash_password(password_bytes, salt)
            code, code_salt, code_hash = self._verification_code()
            try:
                user_id = self.database.register_pending(username, address, salt, password_hash, code_salt, code_hash)
            except ValueError:
                self.security_log.record("duplicate_registration", source_ip=source_ip)
                raise
            return self._send_verification(sender, address, code, user_id, source_ip)

        user_id, blocked = self.database.authenticate_user(username, password_bytes)
        log_identity = {"username": username} if "@" not in username else {}
        if blocked:
            self.security_log.record("login_blocked", source_ip=source_ip, **log_identity)
            raise ValueError("Too many failed login attempts. Try again in 5 minutes.")
        if user_id is None:
            self.security_log.record("login_failed", source_ip=source_ip, **log_identity)
            raise ValueError("Incorrect username/email or password.")
        canonical_username, registration_pending = self.database.account_identity(user_id)

        if action in ("request_email", "resend_email"):
            sender = self._email_sender()
            code, salt, digest = self._verification_code()
            address = self.database.issue_email_code(user_id, salt, digest, message.get("email"))
            return self._send_verification(sender, address, code, user_id, source_ip)
        if action == "verify_email":
            code = message["code"].strip()
            if not re.fullmatch(r"[0-9]{6}", code):
                raise ValueError("Enter the six-digit verification code.")
            error = self.database.verify_email_code(user_id, code)
            if error:
                self.security_log.record("email_verification_failed", source_ip=source_ip, user_id=user_id)
                raise ValueError(error)
            self.security_log.record("email_verified", source_ip=source_ip, user_id=user_id)
            return {"ok": True}
        if registration_pending:
            return {"ok": False, "verification_required": True, "username": canonical_username,
                    "error": "Verify your email before signing in."}

        token = secrets.token_urlsafe(32)
        with self._sessions_lock:
            now = monotonic()
            self.sessions = {
                key: session for key, session in self.sessions.items() if session[1] > now
            }
            self.sessions[token] = (user_id, now + 900)
        self.security_log.record("login_succeeded", source_ip=source_ip, user_id=user_id)
        return {"ok": True, "token": token, "username": canonical_username,
                "team_name": self.database.get_team_name(user_id)}

    def _handle_team_request(self, message, source_ip=None):
        try:
            validate_request(message)
        except ValueError:
            self.security_log.record("invalid_request", source_ip=source_ip)
            raise
        action = message["action"]
        if action in ("register", "login", "request_email", "resend_email", "verify_email"):
            return self._authenticate(action, message, source_ip)
        if action == "logout":
            token = message.get("token")
            if isinstance(token, str):
                with self._sessions_lock:
                    session = self.sessions.pop(token, None)
                if session is not None:
                    self.security_log.record("logout", source_ip=source_ip, user_id=session[0])
            return {"ok": True}
        if action in ("load_team", "save_team", "round_score", "round_results", "home_overview",
                      "create_league", "join_league", "list_leagues", "league_table", "global_table", "set_team_name"):
            token = message.get("token")
            with self._sessions_lock:
                session = self.sessions.get(token) if isinstance(token, str) else None
            if session is None or session[1] <= monotonic():
                self.security_log.record("unauthorized_request", source_ip=source_ip)
                raise ValueError("Please log in to access your team.")
            user_id = session[0]
            if not self._account_limits.allow(user_id):
                self.security_log.record("account_request_limit", source_ip=source_ip, user_id=user_id)
                raise ValueError("Too many requests. Please wait a moment and try again.")
        if action == "set_team_name":
            return {"ok": True, "team_name": self.database.set_team_name(user_id, message["name"])}
        if action == "create_league":
            name = message.get("name")
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > 40 or not name.strip().isprintable():
                raise ValueError("Use a league name with 1 to 40 printable characters.")
            league = self.database.create_league(user_id, name.strip(), self.season)
            return {"ok": True, "league": league}
        if action in ("join_league", "league_table"):
            code = message.get("code")
            if not isinstance(code, str) or not re.fullmatch(r"[0-9A-Fa-f]{12}", code.strip()):
                self.security_log.record("invalid_invitation_code", source_ip=source_ip, user_id=user_id)
                raise ValueError("Invalid invitation code.")
            code = code.strip().upper()
            if action == "join_league":
                try:
                    return {"ok": True, "league": self.database.join_league(user_id, code)}
                except ValueError:
                    self.security_log.record("invalid_invitation_code", source_ip=source_ip, user_id=user_id)
                    raise
        if action in ("list_leagues", "league_table", "global_table"):
            offset = message.get("offset", 0)
            if type(offset) is not int or not 0 <= offset <= 1_000_000:
                raise ValueError("Invalid page offset.")
            if action == "list_leagues":
                return {"ok": True, **self.database.list_leagues(user_id, offset)}
            if action == "global_table":
                return {"ok": True, **self.database.league_table(user_id, None, offset, self.season)}
            try:
                return {"ok": True, **self.database.league_table(user_id, code, offset)}
            except ValueError:
                self.security_log.record("league_access_denied", source_ip=source_ip, user_id=user_id)
                raise
        if action == "load_team":
            return {"ok": True, "team": self.database.load_team(user_id)}
        if action == "home_overview":
            overview = self.database.home_overview(user_id, self.season)
            team = overview.pop("team")
            overview["player_count"] = len(team["player_ids"]) if team else 0
            overview["budget_remaining"] = self.fantasy_team.BUDGET_MILLIONS
            if team:
                try:
                    overview["budget_remaining"] -= self.fantasy_team.validate(team["player_ids"], team["captain_id"])
                except ValueError:
                    overview["budget_remaining"] = None
            overview["leagues"] = []
            for league in self.database.list_leagues(user_id)["leagues"][:3]:
                table = self.database.league_table(user_id, league["invite_code"])
                overview["leagues"].append({
                    "name": table["name"], "rank": table["viewer"]["rank"],
                    "points": table["viewer"]["points"],
                })
            return {"ok": True, "overview": overview}
        if action == "round_results":
            return {"ok": True, "results": self.database.round_results(user_id, self.season, message.get("round"))}
        if action == "round_score":
            score = self.database.round_score(user_id, message.get("season"), message.get("round"))
            return {"ok": True, "score": score}
        if action not in ("validate_team", "save_team"):
            raise ValueError("Unknown request.")

        player_ids = message.get("player_ids")
        captain_id = message.get("captain_id")
        total = self.fantasy_team.validate(player_ids, captain_id)
        if action == "save_team":
            error = self.database.save_team(user_id, player_ids, captain_id, enforce_window=True)
            if error:
                raise ValueError(error)
        return {"ok": True, "total_millions": total}

    def _reply(self, request, source_ip=None):
        if request == b"PING\n":
            return b"PONG\n"
        try:
            message = decode_request(request)
        except (ValueError, RecursionError):
            event = "oversized_message" if len(request) > MAX_MESSAGE_BYTES else "malformed_message"
            self.security_log.record(event, source_ip=source_ip)
            return b"ERROR\n"

        try:
            response = self._handle_team_request(message, source_ip)
        except ValueError as error:
            response = {"ok": False, "error": str(error)}
        except sqlite3.Error:
            response = {"ok": False, "error": "Could not access the team database."}
        return (json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")

    def _read_request(self, connection):
        data = bytearray()
        deadline = monotonic() + 5
        while len(data) <= MAX_MESSAGE_BYTES:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError("Request deadline exceeded.")
            connection.settimeout(remaining)
            chunk = connection.recv(MAX_MESSAGE_BYTES + 1 - len(data))
            if not chunk:
                break
            data.extend(chunk)
            end = data.find(b"\n")
            if end != -1:
                return bytes(data[:end + 1])
        return bytes(data)

    def _serve_connection(self, connection, source_ip):
        try:
            with connection:
                connection.settimeout(5)
                with self.tls.wrap_socket(connection, server_side=True) as secure_connection:
                    request = self._read_request(secure_connection)
                    secure_connection.settimeout(5)
                    if request:
                        secure_connection.sendall(self._reply(request, source_ip))
        except TimeoutError:
            self.security_log.record("connection_timeout", source_ip=source_ip)
        except ssl.SSLError:
            self.security_log.record("tls_error", source_ip=source_ip)
        except OSError:
            self.security_log.record("connection_interrupted", source_ip=source_ip)
            print("Client connection interrupted.", flush=True)
        finally:
            self._source_limits.release(source_ip)
            self._connection_slots.release()

    def _schedule_loop(self):
        next_refresh = 0
        while True:
            try:
                self.database.advance_transfer_windows(time())
                if monotonic() >= next_refresh:
                    next_refresh = monotonic() + 600
                    self.round_schedule.refresh(FootballAPI())
                    print("Transfer schedule synchronized.", flush=True)
            except (FootballAPIError, ValueError, sqlite3.Error):
                print("Transfer schedule update failed; existing deadlines are retained.", flush=True)
            sleep(5)

    def _score_loop(self):
        """Import up to four newly finished matches per minute independently of scheduling."""
        retry_at = {}
        while True:
            try:
                pending = self.database.pending_score_fixtures(self.season)
                ready = [fixture for fixture in pending if retry_at.get(fixture, 0) <= monotonic()]
                if ready:
                    api = FootballAPI()
                    for fixture_id in ready[:4]:
                        try:
                            import_fixture(self.database, api, fixture_id, self.round_schedule.league_id)
                            retry_at.pop(fixture_id, None)
                            print("Finished fixture scoring imported.", flush=True)
                        except FootballAPIError:
                            retry_at[fixture_id] = monotonic() + 600
                            break
                        except (ValueError, KeyError, TypeError):
                            retry_at[fixture_id] = monotonic() + 600
                            print("Fixture scoring unavailable; will retry.", flush=True)
            except (FootballAPIError, sqlite3.Error):
                pass
            sleep(60)

    def serve_forever(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(self.address)
            listener.listen()
            print(f"Listening on {listener.getsockname()}", flush=True)
            Thread(target=self._schedule_loop, daemon=True).start()
            Thread(target=self._score_loop, daemon=True).start()

            while True:
                connection, address = listener.accept()
                source_ip = address[0]
                if not self._connection_slots.acquire(blocking=False):
                    connection.close()
                    self.security_log.record("server_connection_limit", source_ip=source_ip)
                    continue
                if not self._source_limits.acquire(source_ip):
                    self._connection_slots.release()
                    connection.close()
                    self.security_log.record("source_connection_limit", source_ip=source_ip)
                    continue
                try:
                    Thread(target=self._serve_connection, args=(connection, source_ip), daemon=True).start()
                except RuntimeError:
                    connection.close()
                    self._source_limits.release(source_ip)
                    self._connection_slots.release()
                    print("Could not start a client thread.", flush=True)


if __name__ == "__main__":
    try:
        Server().serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    except FileNotFoundError as error:
        raise SystemExit(f"Server file missing: {error}. Run generate_tls_certificate.py to set up TLS.") from None
