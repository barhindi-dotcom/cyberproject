import base64
import hashlib
import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen
from unittest.mock import Mock, patch

from database import Database, hash_password
from fantasy_team import FantasyTeam
from google_callback import receive_google_code
from google_oauth import GoogleOAuth
from load_limits import RateLimiter
from server import Server


class GoogleOAuthTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.config = self.path / "client.json"
        self.client_id = "example.apps.googleusercontent.com"
        self.config.write_text(json.dumps({"installed": {"client_id": self.client_id, "client_secret": "test-secret"}}))
        self.oauth = GoogleOAuth(self.config)

    def test_pkce_state_nonce_and_single_use_code(self):
        flow = self.oauth.begin(51234)
        params = {k: v[0] for k, v in parse_qs(urlsplit(flow["url"]).query).items()}
        self.assertEqual(params["redirect_uri"], "http://127.0.0.1:51234/oauth2callback")
        self.assertEqual(params["code_challenge_method"], "S256")
        self.assertEqual(params["state"], flow["state"])
        self.assertEqual(params["scope"], "openid email")
        self.assertNotIn("client_secret", params)
        claims = {"sub": "google1", "email": "one@example.com", "email_verified": True, "nonce": params["nonce"]}
        with patch("google_oauth.requests.post") as post, patch("google_oauth.id_token.verify_oauth2_token", return_value=claims) as verify:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {"id_token": "test-token"}
            with self.assertRaisesRegex(ValueError, "expired"):
                self.oauth.finish("incorrect-state", "code")
            self.assertEqual(self.oauth.finish(flow["state"], "code"), ("google1", "one@example.com"))
            form = post.call_args.kwargs["data"]
            challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
            self.assertEqual(params["code_challenge"], challenge)
            self.assertEqual(verify.call_args.args[2], self.client_id)
            self.assertEqual(verify.call_args.kwargs['clock_skew_in_seconds'], 30)
            self.assertFalse(post.call_args.kwargs["allow_redirects"])
            with self.assertRaisesRegex(ValueError, "expired"):
                self.oauth.finish(flow["state"], "code")
            self.assertEqual(post.call_count, 1)

    def test_wrong_nonce_unverified_email_and_provider_rejection(self):
        for invalid in ("nonce", "email", "token"):
            flow = self.oauth.begin(51234)
            params = {k: v[0] for k, v in parse_qs(urlsplit(flow["url"]).query).items()}
            claims = {"sub": "google1", "email": "one@example.com", "email_verified": invalid != "email",
                      "nonce": "wrong" if invalid == "nonce" else params["nonce"]}
            with patch("google_oauth.requests.post") as post, patch("google_oauth.id_token.verify_oauth2_token", return_value=claims) as verify:
                post.return_value.status_code = 200
                post.return_value.json.return_value = {"id_token": "test-token"}
                if invalid == "token":
                    verify.side_effect = ValueError("bad signature")
                with self.assertRaisesRegex(ValueError, "could not be verified"):
                    self.oauth.finish(flow["state"], "code")

    def test_loopback_callback_checks_state(self):
        received = []
        def begin(port):
            received.append(port)
            return {"ok": True, "state": "valid", "url": "https://accounts.google.com/o/oauth2/v2/auth"}
        def open_browser(url, new):
            def callback():
                for state in ("wrong", "valid"):
                    try:
                        with urlopen(f"http://127.0.0.1:{received[0]}/oauth2callback?state={state}&code=example", timeout=3) as r:
                            r.read()
                    except OSError:
                        pass
            Thread(target=callback, daemon=True).start()
            return True
        with patch("google_callback.webbrowser.open", side_effect=open_browser):
            result = receive_google_code(begin)
        self.assertEqual(result, {"ok": True, "state": "valid", "code": "example"})

    def test_admin_accounts_use_existing_sign_in_and_do_not_play(self):
        server = Server.__new__(Server)
        server.database = Database(self.path / "test.sqlite3")
        server.google_oauth = self.oauth
        server.security_log = Mock()
        server.sessions = {}
        server._sessions_lock = Lock()
        server._account_limits = RateLimiter(30, 2)
        server.season = "2026/2027"

        def request(action, **fields):
            return json.loads(server._reply((json.dumps({"action": action, **fields}) + "\n").encode()))

        credentials = {"username": "founder", "password": "Good1234"}
        self.assertTrue(request("register", **credentials)["ok"])
        player = request("login", **credentials)
        self.assertEqual(player["role"], "user")
        new = {"username": "newadmin", "password": "Demo1234"}
        self.assertFalse(request("create_admin", token=player["token"], **new)["ok"])
        self.assertFalse(request("create_admin", token="invalid", **new)["ok"])
        server.database.bootstrap_admin("founder", b"Good1234")
        admin = request("login", **credentials)
        self.assertEqual(admin["role"], "admin")
        self.assertFalse(request("load_team", token=admin["token"])["ok"])
        self.assertTrue(request("create_admin", token=admin["token"], **new)["ok"])
        self.assertFalse(request("create_admin", token=admin["token"], **new)["ok"])
        with patch.object(self.oauth, "finish", return_value=("admin-google", "admin@example.com")):
            setup = request("google_finish", state="state", code="code")
            linked = request("google_link", ticket=setup["setup_ticket"], **new)
            self.assertEqual(linked["role"], "admin")
            self.assertEqual(request("google_finish", state="state", code="code")["role"], "admin")
        self.assertEqual(server.database.league_table(0, None, season=server.season)["standings"], [])

    def test_admin_user_and_team_management_requires_confirmation(self):
        server = Server.__new__(Server)
        server.database = Database(self.path / "management.sqlite3")
        server.security_log = Mock()
        server.sessions = {}
        server._admin_confirmations = {}
        server._sessions_lock = Lock()
        server._account_limits = RateLimiter(60, 2)
        server.season = "2026/2027"
        server.fantasy_team = FantasyTeam()
        def request(action, **fields):
            return json.loads(server._reply((json.dumps({"action": action, **fields}) + "\n").encode()))

        credentials = {"username": "admin", "password": "Good1234"}
        self.assertTrue(request("register", **credentials)["ok"])
        server.database.bootstrap_admin("admin", b"Good1234")
        auth = {"token": request("login", **credentials)["token"]}
        user = {"username": "player", "password": "Demo1234"}
        self.assertTrue(request("admin_create_user", **auth, **user)["ok"])
        login = request("login", **user)
        self.assertEqual(login["role"], "user")
        self.assertFalse(request("admin_accounts", token=login["token"], search="", offset=0)["ok"])
        from client import read_players
        from squad_screen import SquadDraft
        draft = SquadDraft(read_players())
        with patch("squad_screen.sample", Random(16).sample):
            draft.generate_random()
        team = {"username": "player", "name": "Team", "player_ids": draft.player_ids, "captain_id": draft.captain_id}
        self.assertTrue(request("admin_create_team", **auth, **team)["ok"])
        self.assertFalse(request("admin_create_team", **auth, **team)["ok"])
        user_id = server.database.find_user("player")[0]
        server.database.lock_round(server.season, 1)
        server.database.record_fixture("fixture", server.season, 1, {draft.captain_id: 3})
        self.assertFalse(request("admin_confirm_delete", **auth, confirmation="unprepared")["ok"])
        prepared = request("admin_prepare_delete", **auth, username="player", target="team")
        self.assertIsNotNone(server.database.load_team(user_id))
        self.assertFalse(request("admin_confirm_delete", token=login["token"], confirmation=prepared["confirmation"])["ok"])
        self.assertTrue(request("admin_confirm_delete", **auth, confirmation=prepared["confirmation"])["ok"])
        self.assertFalse(request("admin_confirm_delete", **auth, confirmation=prepared["confirmation"])["ok"])
        self.assertIsNone(server.database.load_team(user_id))
        self.assertEqual(server.database.round_score(user_id, server.season, 1)["total_points"], 6)
        prepared = request("admin_prepare_delete", **auth, username="player", target="user")
        self.assertTrue(request("admin_confirm_delete", **auth, confirmation=prepared["confirmation"])["ok"])
        self.assertFalse(request("login", **user)["ok"])
        self.assertFalse(request("load_team", token=login["token"])["ok"])
        self.assertIsNone(server.database.find_user("player"))
        self.assertEqual(request("admin_accounts", **auth, search="", offset=0)["accounts"], [])
        self.assertEqual(request("admin_accounts", **auth, search="", offset=0, role="admin")["accounts"][0]["username"], "admin")

    def test_google_accounts_and_linking_require_explicit_password(self):
        path = self.path / "test.sqlite3"
        server = Server.__new__(Server)
        server.database = Database(path)
        server.google_oauth = self.oauth
        server.security_log = Mock()
        server.sessions = {}
        server._sessions_lock = Lock()
        def request(action, **fields):
            return json.loads(server._reply((json.dumps({"action": action, **fields}) + "\n").encode()))
        self.assertTrue(request("register", username="legacy", password="Good1234")["ok"])
        legacy_id = server.database.find_user("legacy")[0]
        server.database.save_team(legacy_id, [f"p{i}" for i in range(11)], "p0")
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("UPDATE users SET email = ? WHERE id = ?", ("legacy@example.com", legacy_id))
        with patch.object(self.oauth, "finish", return_value=("google1", "legacy@example.com")):
            setup = request("google_finish", state="state", code="code")
        self.assertTrue(setup["link_required"])
        ticket = setup["setup_ticket"]
        self.assertFalse(request("google_create", ticket=ticket, username="newguy")["ok"])
        self.assertFalse(request("google_link", ticket=ticket, username="legacy", password="Wrong123")["ok"])
        linked = request("google_link", ticket=ticket, username="legacy", password="Good1234")
        self.assertTrue(linked["ok"])
        self.assertEqual(server.sessions[linked["token"]][0], legacy_id)
        self.assertEqual(server.database.load_team(legacy_id)["captain_id"], "p0")
        self.assertFalse(request("google_link", ticket=ticket, username="legacy", password="Good1234")["ok"])
        self.assertTrue(request("login", username="legacy", password="Good1234")["ok"])
        self.assertFalse(request("login", username="legacy@example.com", password="Good1234")["ok"])
        server.database = Database(path)
        with patch.object(self.oauth, "finish", return_value=("google1", "changed@example.com")):
            logged_in = request("google_finish", state="another", code="code")
        self.assertEqual(logged_in["username"], "legacy")
        with patch.object(self.oauth, "finish", return_value=("google2", "fresh@example.com")):
            fresh = request("google_finish", state="third", code="code")
        ticket = fresh["setup_ticket"]
        self.assertFalse(request("google_create", ticket=ticket, username="legacy")["ok"])
        new = request("google_create", ticket=ticket, username="fresh")
        self.assertTrue(new["ok"])
        self.assertFalse(request("login", username="fresh", password="Good1234")["ok"])
        self.assertFalse(request("google_create", ticket=ticket, username="other")["ok"])
        with patch.object(self.oauth, "finish", return_value=("google2", "fresh@example.com")):
            self.assertEqual(request("google_finish", state="again", code="code")["username"], "fresh")

    def test_previous_pending_registration_becomes_regular_account(self):
        path = self.path / "test.sqlite3"
        db = Database(path)
        salt = b"test-salt"
        db.create_user("pending", salt, hash_password(b"Good1234", salt))
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("UPDATE users SET registration_pending=1 WHERE username='pending'")
        reopened = Database(path)
        self.assertEqual(reopened.authenticate_user("pending", b"Good1234"), (1, False))
        self.assertEqual(reopened.league_table(1, None, season="2026/2027")["viewer"]["username"], "pending")
