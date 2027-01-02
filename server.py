import argparse
import json
import re
import secrets
import socket
import sqlite3
import ssl
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from threading import BoundedSemaphore, Lock, Thread
from time import monotonic, sleep, time

from ai_context import game_rules, player_context
from ai_recommendations import RecommendationSync, display_opinion, parse_recommendations, recommendation_prompt
from database import Database, hash_password
from google_oauth import GoogleOAuth
from gemini_api import GeminiAPI, GeminiError, GeminiOutputLimit, GeminiRateLimit
from fantasy_team import FantasyTeam
from football_api import FootballAPI, FootballAPIError
from league_standings import confirmed_advance, goal_rows, sports_rows, standings_differences, validate_standings
from load_limits import ConnectionLimiter, RateLimiter
from protocol import MAX_MESSAGE_BYTES, decode_request, validate_request
from player_profile import read_player_profile, summarize_matches
from player_identity import normalize_name
from recommendation_rating import calculate_ratings, match_form, opponent_breakdown
from round_schedule import RoundSchedule
from round_admin import import_cached_fixture, import_fixture, review_fixture, verified_fixture_scores
from security_log import SecurityLog
from sports_api_pro import SportsAPIPro, SportsAPIProError, match_player_statistics, scoring_priority
from api_monitor import observe_provider
from sports_fixture_fallback import SportsFixtureFallback, TEAM_IDS, TEAM_NAMES
from statistics_sync import StatisticsSync
from discipline_sync import DisciplineSync
from catalog_sync import CatalogSync, STARTING_PRICES
from season_scoring import SeasonScoring
from scout_chat import mentioned_players, scout_prompt


class Server:
    MAX_CONNECTIONS = 16

    def __init__(self, host="127.0.0.1", port=5000, database_path=None, cert_directory=None,
                 security_log_path=None, google_oauth=None, sports_api=None):
        self.address = (host, port)
        cert_directory = Path(cert_directory) if cert_directory is not None else Path(__file__).with_name("certs")
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.minimum_version = ssl.TLSVersion.TLSv1_2
        self.tls.load_cert_chain(cert_directory / "server-cert.pem", cert_directory / "server-key.pem")
        self.database = Database(database_path)
        self.google_oauth = google_oauth or GoogleOAuth()
        self.gemini = GeminiAPI()
        self.sports_api = sports_api if sports_api is not None else SportsAPIPro()
        log_path = security_log_path or Path(self.database.path).with_name("security.log")
        self.security_log = SecurityLog(log_path)
        catalog = json.loads(Path(__file__).with_name("players.json").read_text(encoding="utf-8"))
        self.season = catalog["season"]
        self.gemini.observer = self._provider_observer("gemini")
        self.sports_api.observer = self._provider_observer("sports")
        self.sports_api.request_reserve = lambda now: self.database.sports_request_reserve(self.season, now)
        basic = json.loads(Path(__file__).with_name("historical_basic_profiles.json").read_text(encoding="utf-8"))
        self.historical_basic_profiles = basic["players"] if basic["season"] == self.season else {}
        self.goalkeeper_corrections = json.loads(Path(__file__).with_name('historical_goalkeeper_corrections.json').read_text(encoding='utf-8'))
        evidence = json.loads(Path(__file__).with_name("verified_chart_identities.json").read_text(encoding="utf-8"))
        self.chart_evidence = evidence if evidence["season"] == self.season else {}
        self.database.scoring = SeasonScoring()
        with closing(sqlite3.connect(self.database.path)) as connection:
            for key in ("official_scores", "verified_scores"):
                if key in self.chart_evidence:
                    self.chart_evidence[key] = {fixture: self.database.scoring.apply(connection, fixture, scores)
                                                for fixture, scores in self.chart_evidence[key].items()}
        self.database.clear_official_score_verifications(self.chart_evidence.get("official_scores", {}))
        self.fantasy_team = FantasyTeam(dynamic_players=lambda: self.database.catalog_players(self.season),
                                      position_overrides=lambda: self.database.player_position_overrides(self.season))
        if catalog.get("initial_price_model"):
            self.database.rebase_opening_prices(self.fantasy_team.catalog, STARTING_PRICES, catalog["initial_price_model"])
        self._catalog_data = catalog
        self.bench_only_players = {row["player_id"] for row in catalog["players"] if row.get("season_activity") == "bench_only"}
        self.catalog_appearances = {row["player_id"]: (row.get("season_appearances", 0), row.get("season_starts", 0)) for row in catalog["players"]}
        self.round_schedule = RoundSchedule(self.database, catalog["season"], catalog["league_id"])
        self._rating_forms = {}
        self._ratings = {}
        self._rating_snapshot = ({}, {})
        self.sessions = {}
        self._admin_confirmations = {}
        self._sessions_lock = Lock()
        self._standings_lock = Lock()
        self._standings = []
        self._standings_retry_at = 0
        self._standings_stale = False
        self._standings_verification = "pending"
        self._standings_source = "GOAL API"
        self._rating_standings_dirty = False
        self._rating_standings_retry_at = 0
        self._connection_slots = BoundedSemaphore(self.MAX_CONNECTIONS)
        self._source_limits = ConnectionLimiter(max_active=4, burst=40, per_second=5)
        self._account_limits = RateLimiter(burst=12, per_second=2)

    @staticmethod
    def _username(value):
        username = value.strip().lower()
        if not re.fullmatch(r"[A-Za-z0-9_]{3,32}", username):
            raise ValueError("Use 3 to 32 letters, digits or underscores for the username.")
        return username

    def refresh_player_statistics(self, player_id):
        statistics = self.sports_api.player_statistics(player_id)
        self.database.save_player_season_statistics(self.sports_api.SEASON_ID, player_id, statistics)
        return statistics

    def refresh_catalog_player_statistics(self, goal_player_id):
        sports_id = self._sports_player_id(goal_player_id)
        if sports_id is None:
            raise ValueError("No verified SportsAPIPro identity for this player.")
        return self.refresh_player_statistics(sports_id)

    def _sports_player_id(self, goal_player_id):
        for row in self.database.catalog_players(self.season):
            if row["player_id"] == goal_player_id:
                return row["sports_id"]
        mapping = json.loads(Path(__file__).with_name("sports_player_mapping.json").read_text(encoding="utf-8"))
        if mapping["season"] != self.season or mapping["season_id"] != self.sports_api.SEASON_ID:
            raise ValueError("SportsAPIPro player mapping is for a different season.")
        for player in mapping["players"]:
            if player["goal_player_id"] == goal_player_id and player["status"] == "verified":
                return player["sports_player_id"]
        return None

    def generate_ai_text(self, prompt, user_id):
        return self.gemini.generate(prompt, lambda: self.database.reserve_gemini_request(user_id))

    def ai_game_rules(self):
        return game_rules()

    def ask_scout(self, user_id, question, history):
        catalog = self.fantasy_team.catalog
        market = self.database.market_state(user_id, catalog, include_team=True)
        metadata = {row["player_id"]: row for row in
                    (*self.database.catalog_players(self.season), *self._catalog_data["players"])}
        totals = {player: points for player, points, _ in self.database.market_statistics(
            self.season, self.sports_api.SEASON_ID, catalog, self.chart_evidence.get("official_scores", {}))}
        saved = self.database.ai_recommendations(self.season)
        stored = {player: record for player in catalog
                  if (record := self._public_recommendation(player, saved)) is not None}
        players = []
        for player, (base, _, position) in catalog.items():
            data = metadata[player]
            row = {"player_id": player, "name": data.get("name_he") or data["name"], "position": position,
                   "club": data.get("club_he") or data["club"], "season_points": totals.get(player),
                   "price_millions": market["price_units"].get(player, round(base * 10)) / 10}
            if player in stored:
                row["rating"] = self._ratings.get(player)
                row["last_saved_recommendation"] = {key: stored[player][key]
                                                      for key in ("score", "reason", "generated_at", "low_confidence")}
            players.append(row)
        mentioned = [row for row in players if row["name"].casefold() in question.casefold()]
        for row in mentioned[:8]:
            data = self.ai_player_context(row["player_id"])
            row["season_minutes"] = data["season_minutes"]
            row["upcoming_fixtures"] = data["upcoming_fixtures"]
        squad = {"player_ids": market["team"]["player_ids"], "captain_id": market["team"]["captain_id"],
                 "cash_millions": market["cash_units"] / 10} if market["team"] else None
        try:
            answer = self.generate_ai_text(
                scout_prompt(question, history, self.ai_game_rules(), squad, players, stored), user_id)
        except GeminiOutputLimit:
            answer = "התשובה ארוכה מדי להצגה. נסה לשאול על חלק אחד בכל פעם."
        except GeminiError as error:
            raise ValueError(str(error)) from None
        return {"answer": answer, "players": mentioned_players(answer, players)}

    def _update_ratings(self, catalog, changed, now):
        past, upcoming = defaultdict(list), defaultdict(list)
        with closing(sqlite3.connect(self.database.path)) as connection:
            fixtures = connection.execute("""
                SELECT fixture_id, kickoff, home, away, status, round_number
                FROM scheduled_fixtures WHERE season=? ORDER BY kickoff, round_number, fixture_id
            """, (self.season,)).fetchall()
        for fixture, kickoff, home_name, away_name, status, round_number in fixtures:
            home, away = (TEAM_NAMES.get(normalize_name(name)) for name in (home_name, away_name))
            if None in (home, away):
                continue
            for team, rival in ((home, away), (away, home)):
                if status == "FINISHED":
                    past[team].append(fixture)
                elif status == "SCHEDULED" and kickoff is not None and kickoff > now:
                    upcoming[team].append({"rival_id": rival, "rival_name": away_name if team == home else home_name,
                                           "kickoff": kickoff, "round": round_number, "home": team == home})
        standings = self._standings_for_ratings(changed)
        opponents_by_team = {team: opponent_breakdown(upcoming[team], standings) for team in TEAM_IDS.values()}
        unknown_opponents = opponent_breakdown([], standings)

        prices = self.database.market_state(None, catalog)["price_units"]
        forms, rows = {}, {}
        for player, (base, club, position) in catalog.items():
            team = TEAM_IDS.get(club)
            fixtures = tuple(past[team][-6:])
            cached = self._rating_forms.get(player)
            if cached is not None and cached[0] == fixtures and player not in changed:
                form = cached[1]
            else:
                profile = self.player_profile(player, queue_refresh=False)
                games = {game["fixture_id"]: game for row in profile["round_chart"] for game in row["games"]}
                form = match_form(fixtures, games)
            forms[player] = (fixtures, form)
            price = prices.get(player, round(base * 10)) / 10
            opponents = opponents_by_team.get(team, unknown_opponents)
            rows[player] = {
                **form, "position": position,
                "value": form["average"] / price if form["average"] is not None and price else None,
                "opponents": sum(game["weight"] * game["ease"] for game in opponents)
                             / sum(game["weight"] for game in opponents),
                "opponents_missing": any(game["estimated"] for game in opponents),
            }
        ratings = calculate_ratings(rows)
        self._rating_snapshot = (ratings, {player: opponents_by_team.get(TEAM_IDS.get(club), unknown_opponents)
                                          for player, (_, club, _) in catalog.items()})
        self._ratings = ratings
        self._rating_forms = forms

    def _standings_for_ratings(self, changed):
        saved = self.database.last_verified_standings(self.season)
        with self._standings_lock:
            self._rating_standings_dirty |= bool(changed)
            if self._standings and self._standings_verification in ("matched", "verified_advance"):
                current = self._standings
            else:
                current = saved
            now = monotonic()
            if ((self._rating_standings_dirty or not current)
                    and now >= max(self._standings_retry_at, self._rating_standings_retry_at)):
                self._refresh_league_standings()
                # In the background, limit retries when the providers disagree or are unavailable.
                self._rating_standings_retry_at = now + 1800
                if self._standings_verification in ("matched", "verified_advance") and not self._standings_stale:
                    self._rating_standings_dirty = False
                    self._rating_standings_retry_at = 0
                    return self._standings
                return saved
            return current

    def _recommendation_inputs(self, player_ids, now):
        for player_id in player_ids:
            rating = self._ratings.get(player_id)
            if rating is None:
                continue
            data = self.ai_player_context(player_id, now)
            yield {
                "player_id": player_id, "name": data["name"], "position": data["position"],
                "price_millions": data["price_millions"], "upcoming_fixtures": data["upcoming_fixtures"],
                "rating": rating, "recent_fixture_ids": self._rating_forms[player_id][0],
            }

    def _generate_recommendations(self, inputs):
        answer = self.gemini.generate(recommendation_prompt(inputs), self.database.reserve_gemini_background_request,
                                      structured=True)
        return parse_recommendations(answer, [data["player_id"] for data in inputs])

    def _public_recommendation(self, player_id, saved, *, details=False):
        ratings, opponents = self._rating_snapshot
        rating = ratings.get(player_id)
        if rating is None:
            return None
        opinion = saved.get(player_id, {})
        current = opinion.get("opinion_version") == 1
        return {
            "score": rating["score"], "low_confidence": rating["low_confidence"],
            "reason": display_opinion(opinion["reason"], rating) if current else "חוות דעת הסקאוטר ממתינה לעדכון",
            "stale": bool(opinion.get("stale")) if current else False,
            "generated_at": opinion.get("generated_at") if current else None,
            **({"calculation": {**rating, "opponent_fixtures": opponents[player_id]}} if details else {}),
        }

    def _recommendation_loop(self):
        sync = RecommendationSync(self.database, self.season, self._recommendation_inputs, self._generate_recommendations)
        retry_at = 0
        while True:
            try:
                delay = self._refresh_recommendation_batch(sync, allow_gemini=monotonic() >= retry_at)
            except GeminiRateLimit as error:
                retry_at = monotonic() + max(60, error.retry_after if error.retry_after is not None else 3600)
                delay = 15
                print("Gemini paused recommendation refresh due to the provider quota.", flush=True)
            except (GeminiError, sqlite3.Error, ValueError, KeyError) as error:
                delay = 120
                print(f"Gemini recommendation refresh deferred ({type(error).__name__}).", flush=True)
            sleep(delay)

    def _refresh_recommendation_batch(self, sync, *, allow_gemini=True):
        catalog = self.fantasy_team.catalog
        changed = set()

        def fixture_players(home, away):
            clubs = {TEAM_NAMES.get(normalize_name(name)) for name in (home, away)}
            if None in clubs or len(clubs) != 2:
                return None
            players = [player for player, (_, club, _) in catalog.items() if TEAM_IDS.get(club) in clubs]
            changed.update(players)
            return players

        queued = self.database.queue_fixture_recommendations(self.season, fixture_players)
        for player in changed:
            self._rating_forms.pop(player, None)
        self._update_ratings(catalog, changed, time())
        if not allow_gemini:
            return 15
        if queued:
            removed = [player for player in queued if player not in catalog]
            self.database.finish_queued_recommendations(self.season, removed)
            batch = [player for player in queued if player in catalog][:sync.BATCH_SIZE]
            sync.step(batch, time(), queued=True)
            return 15
        saved = self.database.ai_recommendations(self.season)
        missing = [player for player in catalog if saved.get(player, {}).get("opinion_version") != 1][:sync.BATCH_SIZE]
        count = sync.step(missing, time()) if missing else 0
        return 15 if count else 120

    def ai_player_context(self, player_id, now=None):
        profile = self.player_profile(player_id, queue_refresh=False)
        catalog = self.fantasy_team.catalog
        _, club_id, position = catalog[player_id]
        dynamic = self.database.catalog_players(self.season)
        metadata = next(row for row in (*self._catalog_data["players"], *dynamic) if row["player_id"] == player_id)
        team = TEAM_IDS.get(club_id)
        aliases = {name for name, value in TEAM_NAMES.items() if team == value}
        schedule = self.database.ai_upcoming_fixtures(self.season, aliases, time() if now is None else now)
        return player_context(player_id, metadata.get("name_he") or metadata["name"], metadata["club"],
                              position, profile, schedule)

    def player_profile(self, player_id, *, queue_refresh=True):
        catalog = self.fantasy_team.catalog
        player = catalog.get(player_id)
        if player is None:
            raise ValueError("Unknown player ID.")
        sports_id = self._sports_player_id(player_id)
        appearances, starts = self.catalog_appearances.get(player_id, (0, 0))
        new_appearances, new_starts = self.database.catalog_appearance_counts(self.season, player_id)
        appearances += new_appearances
        starts += new_starts
        bench_only = (player_id in self.bench_only_players or player_id not in self.catalog_appearances) and not appearances
        profile = read_player_profile(self.database, self.season, self.sports_api.SEASON_ID,
                                      player_id, sports_id, player[2], bench_only)
        if appearances and (profile["status"] in ("pending", "unmapped") or player_id not in self.catalog_appearances and appearances > profile["statistics"].get("appearances", 0)):
            profile["statistics"].update(appearances=appearances, matchesStarted=starts)
            if profile["status"] in ("season", "history"):
                profile["status"] = "partial"
        if appearances and appearances == profile["statistics"].get("appearances"):
            profile["statistics"].setdefault("matchesStarted", starts)
        if profile["status"] in ("pending", "unmapped"):
            basic = self.historical_basic_profiles.get(player_id, {}).copy()
            for fixture_id, row in self.database.scored_player_statistics(self.season, player_id).items():
                basic[fixture_id] = {**basic.get(fixture_id, {}), **row}
            if basic:
                counts = {}
                stats = summarize_matches([{"statistics": row} for row in basic.values()], counts)
                total = max(appearances, len(basic))
                stats["appearances"] = total
                profile["statistics"].update(stats)
                profile["field_coverage"] = {key: counts.get(key, len(basic)) for key in stats
                                             if key != "appearances" and counts.get(key, len(basic)) < total}
                profile["synced_matches"] = len(basic)
                profile["status"] = "partial"
        prices = self.database.market_state(None, catalog)["price_units"]
        profile["price_millions"] = prices.get(player_id, player[0] * 10) / 10
        team = TEAM_IDS.get(player[1])
        aliases = {name for name, team_id in TEAM_NAMES.items() if team_id == team}
        goalkeeper = player[2] == 'GK'
        correction = self.goalkeeper_corrections
        keeper_saves = correction['goalkeepers'].get(str(sports_id), {}).get('saves')
        verified_saves = {correction['goal_fixture_id']: keeper_saves} if (
            goalkeeper and correction['season_id'] == self.sports_api.SEASON_ID and keeper_saves is not None) else {}
        profile["round_chart"] = self.database.player_round_chart(self.season, self.sports_api.SEASON_ID, player_id,
                                                                sports_id, aliases, self.historical_basic_profiles.get(player_id, {}),
                                                                self.chart_evidence, catalog, include_conceded=goalkeeper or player[2] == 'DEF',
                                                                save_team_ids=TEAM_NAMES if goalkeeper else None, verified_saves=verified_saves,
                                                                fixture_team_ids=TEAM_NAMES)
        disputes = {game['fixture_id'] for row in profile['round_chart'] for game in row['games'] if game['role'] == 'conflict'}
        if queue_refresh and disputes:
            self.database.queue_score_verification(player_id, disputes, time())
        if queue_refresh and sports_id is not None and (profile["status"] in ("pending", "partial", "history") or profile.get("field_coverage")):
            self.database.prioritize_profile_statistics(self.sports_api.SEASON_ID, sports_id, time())
        return profile

    def refresh_match_statistics(self, match_id):
        lineup = self.sports_api.match_lineups(match_id)
        players = match_player_statistics(lineup)
        self.database.save_player_match_statistics(self.sports_api.SEASON_ID, match_id, players)
        return len(players)

    @staticmethod
    def _password_bytes(password):
        if not 8 <= len(password) <= 12:
            return None
        try:
            return password.encode("utf-8")
        except UnicodeError:
            return None

    def _password_account(self, username, password, source_ip):
        user_id, blocked = self.database.authenticate_user(username, self._password_bytes(password))
        if blocked:
            self.security_log.record("login_blocked", source_ip=source_ip, username=username)
            raise ValueError("Too many failed login attempts. Try again in 5 minutes.")
        if user_id is None:
            self.security_log.record("login_failed", source_ip=source_ip, username=username)
            raise ValueError("Incorrect username or password.")
        return user_id

    def _session_response(self, user_id, source_ip):
        token = secrets.token_urlsafe(32)
        with self._sessions_lock:
            now = monotonic()
            self.sessions = {key: session for key, session in self.sessions.items() if session[1] > now}
            self.sessions[token] = (user_id, now + 900)
        self.security_log.record("login_succeeded", source_ip=source_ip, user_id=user_id)
        return {"ok": True, "token": token, "username": self.database.account_username(user_id),
                "team_name": self.database.get_team_name(user_id), "role": self.database.account_role(user_id)}

    def _register_account(self, message, source_ip, *, admin_id=None, role="user"):
        username, password = self._username(message["username"]), message["password"]
        password_bytes = self._password_bytes(password)
        if password_bytes is None:
            raise ValueError("Use a password of 8 to 12 valid characters.")
        if not any(character.isalpha() for character in password) or not any(character.isdecimal() for character in password):
            raise ValueError("Password must contain at least one letter and one digit.")
        salt = secrets.token_bytes(16)
        if not self.database.create_user(username, salt, hash_password(password_bytes, salt), role=role):
            if admin_id is None:
                self.security_log.record("duplicate_registration", source_ip=source_ip, username=username)
            raise ValueError("Username already exists.")
        if admin_id is None:
            self.security_log.record("registration_succeeded", source_ip=source_ip, username=username)
        else:
            event = "admin_account_created" if role == "admin" else "player_account_created"
            self.security_log.record(event, source_ip=source_ip, user_id=admin_id, username=username)
        return {"ok": True}

    def _admin_request(self, action, message, user_id, source_ip):
        if action.startswith("admin_api_"):
            return self._admin_api_request(action, message)
        if action.startswith("admin_game_"):
            return self._admin_game_request(action, message)
        if action in ("create_admin", "admin_create_user"):
            return self._register_account(message, source_ip, admin_id=user_id,
                                          role="admin" if action == "create_admin" else "user")
        if action == "admin_accounts":
            search, offset = message["search"].strip().lower(), message["offset"]
            if len(search) > 32 or not 0 <= offset <= 1_000_000:
                raise ValueError("פרטי החיפוש אינם תקינים.")
            role = message.get("role", "user")
            if role not in ("user", "admin"):
                raise ValueError("סוג חשבון לא תקין.")
            return {"ok": True, **self.database.admin_accounts(search, offset, role)}
        if action == "admin_team_market":
            username = self._username(message["username"])
            account, _, saved, _ = self.database.admin_delete_snapshot(username, "user")
            if saved is not None:
                raise ValueError("כבר יש למשתמש הרכב שמור.")
            return {"ok": True, **self.database.market_state(account, self.fantasy_team.catalog),
                    "catalog_next_offset": 0 if self._catalog_updates() else None}
        if action == "admin_create_team":
            username = self._username(message["username"])
            self.fantasy_team.validate(message["player_ids"], message["captain_id"], check_budget=False)
            self.database.admin_create_team(username, message["name"], message["player_ids"],
                                            message["captain_id"], self.fantasy_team.catalog, season=self.season)
            return {"ok": True}
        session_token = message["token"]
        if action == "admin_prepare_delete":
            username, target = self._username(message["username"]), message["target"]
            if target not in ("user", "team"):
                raise ValueError("סוג המחיקה אינו מוכר.")
            snapshot = self.database.admin_delete_snapshot(username, target)
            confirmation = secrets.token_urlsafe(24)
            with self._sessions_lock:
                now = monotonic()
                self._admin_confirmations = {key: item for key, item in self._admin_confirmations.items() if item[0] > now}
                self._admin_confirmations[session_token] = (now + 120, confirmation, username, target, snapshot)
            return {"ok": True, "confirmation": confirmation, "username": username, "target": target}
        with self._sessions_lock:
            pending = self._admin_confirmations.get(session_token)
            if pending is None or pending[0] <= monotonic() or pending[1] != message["confirmation"]:
                raise ValueError("אישור המחיקה אינו תקין או שפג תוקפו.")
            del self._admin_confirmations[session_token]
        _, _, username, target, snapshot = pending
        removed_id = self.database.admin_delete(username, target, snapshot, self.fantasy_team.catalog)
        if target == "user":
            with self._sessions_lock:
                self.sessions = {key: session for key, session in self.sessions.items() if session[0] != removed_id}
        return {"ok": True, "target": target}

    def _provider_observer(self, provider):
        return lambda operation, state, code, quota: self.database.record_api_result(provider, operation, state, code, quota)

    def _football_api(self, operation="request"):
        observer = self._provider_observer("goal")
        try:
            api = FootballAPI()
        except FootballAPIError:
            with observe_provider(observer, operation, FootballAPIError):
                raise
        api.observer = observer
        return api

    def _admin_api_request(self, action, message):
        if action == "admin_api_settings":
            self.database.save_api_settings({key: value for key, value in message.items() if key not in ("action", "token")})
        elif action == "admin_api_check":
            provider = message["provider"]
            try:
                if provider == "goal":
                    self._football_api("check").check_connection(self.round_schedule.league_id)
                elif provider == "sports":
                    self.sports_api.check_connection()
                elif provider == "gemini":
                    self.gemini.check_connection()
                else:
                    raise ValueError("ספק API לא מוכר.")
            except (FootballAPIError, SportsAPIProError, GeminiError):
                # The connection check already recorded a sanitized outcome.
                pass
        elif action != "admin_api_overview":
            raise ValueError("Unknown API management request.")
        return {"ok": True, **self.database.api_overview(self.season)}

    def _catalog_updates(self):
        dynamic = self.database.catalog_players(self.season)
        if not hasattr(self, "_catalog_data"):
            return dynamic
        positions = self.database.player_position_overrides(self.season)
        rows = {row["player_id"]: row for row in dynamic}
        for row in self._catalog_data["players"]:
            if row["player_id"] in positions:
                rows[row["player_id"]] = row
        return [{**row, "position": positions.get(player, row["position"])} for player, row in sorted(rows.items())]

    def _admin_game_request(self, action, message):
        if action == "admin_game_players":
            search, offset = message["search"].strip().casefold(), message["offset"]
            if len(search) > 80 or not 0 <= offset <= 1_000_000:
                raise ValueError("פרטי החיפוש אינם תקינים.")
            catalog = self.fantasy_team.catalog
            market = self.database.market_state(None, catalog)
            metadata = {row["player_id"]: row for row in
                        (*self.database.catalog_players(self.season), *self._catalog_data["players"])}
            rows = []
            for player_id, (base, _, position) in catalog.items():
                player = metadata[player_id]
                if search in " ".join(player.get(key) or "" for key in ("name", "name_he", "club", "club_he")).casefold():
                    rows.append({"id": player_id, "name": player.get("name_he") or player["name"],
                                 "club": player.get("club_he") or player["club"], "position": position,
                                 "price_units": market["price_units"].get(player_id, round(base * 10))})
            rows.sort(key=lambda row: (row["name"], row["id"]))
            return {"ok": True, "players": rows[offset:offset + 20],
                    "next_offset": offset + 20 if len(rows) > offset + 20 else None}
        if action == "admin_game_update_player":
            self.database.admin_update_player(self.season, message["player_id"], message["price_units"],
                                              message["position"], self.fantasy_team.catalog)
            return {"ok": True}
        if action == "admin_game_rounds":
            return {"ok": True, "rounds": self.database.admin_transfer_rounds(self.season)}
        if action == "admin_game_window":
            self.database.admin_set_transfer_window(self.season, message["round"], message["mode"])
            return {"ok": True, "rounds": self.database.admin_transfer_rounds(self.season)}
        if action == "admin_game_broadcast":
            return {"ok": True, "recipients": self.database.admin_broadcast(message["message"])}
        raise ValueError("Unknown management request.")

    def _authenticate(self, action, message, source_ip=None):
        if action == "register":
            return self._register_account(message, source_ip)
        username = self._username(message["username"])
        return self._session_response(self._password_account(username, message["password"], source_ip), source_ip)

    def _google_authenticate(self, action, message, source_ip):
        try:
            if action == "google_begin":
                return {"ok": True, **self.google_oauth.begin(message["port"])}
            if action == "google_finish":
                subject, email = self.google_oauth.finish(message["state"], message["code"])
                user_id = self.database.google_account(subject)
                if user_id is not None:
                    return self._session_response(user_id, source_ip)
                return {"ok": True, "setup_ticket": self.google_oauth.new_profile(subject, email),
                        "link_required": self.database.google_email_in_use(email)}
            username = self._username(message["username"])
            if action == "google_create":
                def complete(subject, email):
                    return self.database.create_google_user(username, subject, email)
            else:
                def complete(subject, email):
                    user_id = self._password_account(username, message["password"], source_ip)
                    return self.database.link_google_user(user_id, subject, email)
            user_id = self.google_oauth.complete(message["ticket"], complete)
            return self._session_response(user_id, source_ip)
        except ValueError:
            self.security_log.record("google_sign_in_failed", source_ip=source_ip)
            raise

    def _handle_team_request(self, message, source_ip=None):
        try:
            validate_request(message)
        except ValueError:
            self.security_log.record("invalid_request", source_ip=source_ip)
            raise
        action = message["action"]
        admin_action = action == "create_admin" or action.startswith("admin_")
        if action in ("register", "login"):
            return self._authenticate(action, message, source_ip)
        if action in ("google_begin", "google_finish", "google_create", "google_link"):
            return self._google_authenticate(action, message, source_ip)
        if action == "logout":
            token = message.get("token")
            if isinstance(token, str):
                with self._sessions_lock:
                    session = self.sessions.pop(token, None)
                if session is not None:
                    self.security_log.record("logout", source_ip=source_ip, user_id=session[0])
            return {"ok": True}
        if action in ("load_team", "save_team", "round_score", "round_results", "home_overview", "player_profile", "market_statistics", "team_statistics",
                      "create_league", "join_league", "list_leagues", "league_table", "global_table", "set_team_name",
                      "team_statistics_round", "scout_chat", "real_league_table",
                      "rename_league", "remove_league_member", "delete_league", "set_league_manager", "league_notices",
                      "create_admin") or admin_action:
            token = message.get("token")
            with self._sessions_lock:
                session = self.sessions.get(token) if isinstance(token, str) else None
            if session is None or session[1] <= monotonic():
                self.security_log.record("unauthorized_request", source_ip=source_ip)
                raise ValueError("Please log in to access your team.")
            user_id = session[0]
            admin = self.database.account_role(user_id) == "admin"
            if admin_action != admin:
                self.security_log.record("role_access_denied", source_ip=source_ip, user_id=user_id)
                raise ValueError("הפעולה אינה זמינה לסוג החשבון הזה.")
            if not self._account_limits.allow(user_id):
                self.security_log.record("account_request_limit", source_ip=source_ip, user_id=user_id)
                raise ValueError("Too many requests. Please wait a moment and try again.")
        if admin_action:
            return self._admin_request(action, message, user_id, source_ip)
        if action == "set_team_name":
            return {"ok": True, "team_name": self.database.set_team_name(user_id, message["name"])}
        if action == "create_league":
            name = message.get("name")
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > 40 or not name.strip().isprintable():
                raise ValueError("Use a league name with 1 to 40 printable characters.")
            league = self.database.create_league(user_id, name.strip(), self.season)
            return {"ok": True, "league": league}
        if action == "league_notices":
            return {"ok": True, "notices": self.database.league_notices(user_id, message.get("acknowledged"))}
        if action in ("join_league", "league_table", "rename_league", "remove_league_member", "delete_league",
                      "set_league_manager"):
            code = message.get("code")
            if not isinstance(code, str) or not re.fullmatch(r"[0-9A-Fa-f]{12}", code.strip()):
                self.security_log.record("invalid_invitation_code", source_ip=source_ip, user_id=user_id)
                raise ValueError("Invalid invitation code.")
            code = code.strip().upper()
            if action == "set_league_manager":
                self.database.set_league_manager(user_id, code, message["username"], message["is_manager"])
                return {"ok": True}
            if action == "rename_league":
                self.database.rename_league(user_id, code, message["name"])
                return {"ok": True}
            if action == "remove_league_member":
                self.database.remove_league_member(user_id, code, message["username"], message["reason"])
                return {"ok": True}
            if action == "delete_league":
                self.database.delete_league(user_id, code)
                return {"ok": True}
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
            except ValueError as error:
                self.security_log.record("league_access_denied", source_ip=source_ip, user_id=user_id)
                return {"ok": False, "error": str(error), "league_unavailable": True}
        if action == "load_team":
            return {"ok": True, **self.database.market_state(user_id, self.fantasy_team.catalog, include_team=True),
                    "round_player_points": self.database.round_player_points(self.season),
                    "catalog_next_offset": 0 if self._catalog_updates() else None}
        if action == "market_prices":
            return {"ok": True, **self.database.market_state(None, self.fantasy_team.catalog),
                    "catalog_next_offset": 0 if self._catalog_updates() else None}
        if action == "market_statistics":
            offset = message.get("offset", 0)
            if not 0 <= offset <= 1_000_000:
                raise ValueError("Invalid page offset.")
            catalog = sorted(self.fantasy_team.catalog)
            end = offset + 100
            rows = self.database.market_statistics(self.season, self.sports_api.SEASON_ID, catalog[offset:end],
                                                   self.chart_evidence.get("official_scores", {}))
            saved = self.database.ai_recommendations(self.season)
            recommendations = {player: record for player in catalog[offset:end]
                               if (record := self._public_recommendation(player, saved)) is not None}
            return {"ok": True, "players": rows, "next_offset": end if end < len(catalog) else None,
                    "recommendations": recommendations}
        if action == "team_statistics":
            return {"ok": True, **self.database.team_statistics(user_id, self.season)}
        if action == "scout_chat":
            return {"ok": True, **self.ask_scout(user_id, message["question"], message.get("history", []))}
        if action == "team_statistics_round":
            return {"ok": True, **self.database.team_statistics_round(user_id, self.season, message["round"])}
        if action == "catalog_updates":
            offset = message.get("offset", 0)
            if not 0 <= offset <= 1_000_000:
                raise ValueError("Invalid page offset.")
            rows = self._catalog_updates()
            public = [{key: value for key, value in row.items() if key != "sports_id"} for row in rows[offset:offset+30]]
            return {"ok": True, "players": public, "next_offset": offset + 30 if offset + 30 < len(rows) else None}
        if action == "home_overview":
            overview = self.database.home_overview(user_id, self.season)
            team = overview.pop("team")
            overview["player_count"] = len(team["player_ids"]) if team else 0
            market = self.database.market_state(user_id, self.fantasy_team.catalog)
            overview["budget_remaining"] = market["cash_units"] / 10
            overview["team_value_millions"] = market["team_value_units"] / 10
            overview["leagues"] = []
            for league in self.database.list_leagues(user_id)["leagues"][:3]:
                table = self.database.league_table(user_id, league["invite_code"])
                overview["leagues"].append({
                    "name": table["name"], "rank": table["viewer"]["rank"],
                    "points": table["viewer"]["points"],
                })
            return {"ok": True, "overview": overview, "catalog_next_offset": 0 if self._catalog_updates() else None}
        if action == "real_league_table":
            return self.real_league_table()
        if action == "round_results":
            return {"ok": True, "results": self.database.round_results(user_id, self.season, message.get("round")),
                    "catalog_next_offset": 0 if self._catalog_updates() else None}
        if action == "round_score":
            score = self.database.round_score(user_id, message.get("season"), message.get("round"))
            return {"ok": True, "score": score}
        if action == "player_profile":
            player = message["player_id"]
            profile = self.player_profile(player)
            profile["round_points"] = self.database.round_player_points(self.season, player)
            profile["position"] = self.fantasy_team.catalog[player][2]
            profile["recommendation"] = self._public_recommendation(
                player, self.database.ai_recommendations(self.season), details=True)
            return {"ok": True, "profile": profile}
        if action not in ("validate_team", "save_team"):
            raise ValueError("Unknown request.")

        player_ids = message.get("player_ids")
        captain_id = message.get("captain_id")
        total = self.fantasy_team.validate(player_ids, captain_id, check_budget=False)
        if action == "save_team":
            error = self.database.save_team(user_id, player_ids, captain_id, enforce_window=True, catalog=self.fantasy_team.catalog, season=self.season)
            if error:
                raise ValueError(error)
            market = self.database.market_state(user_id, self.fantasy_team.catalog)
            total = (market["team_value_units"] - market["cash_units"]) / 10
            return {"ok": True, "total_millions": total, **market}
        market = self.database.market_state(None, self.fantasy_team.catalog)
        total_units = sum(market["price_units"].get(key, self.fantasy_team.catalog[key][0] * 10) for key in player_ids)
        if total_units > FantasyTeam.BUDGET_MILLIONS * 10:
            raise ValueError(f"The team exceeds the {FantasyTeam.BUDGET_MILLIONS} million starting budget.")
        return {"ok": True, "total_millions": total_units / 10}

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

    def real_league_table(self):
        with self._standings_lock:
            if monotonic() >= self._standings_retry_at:
                self._refresh_league_standings()
            return {"ok": bool(self._standings), "standings": self._standings, "stale": self._standings_stale,
                    "verification": self._standings_verification, "source": self._standings_source}

    def _refresh_league_standings(self):
        sources = (
            ("GOAL API", lambda: goal_rows(self._football_api().league_standings(self.round_schedule.league_id, self.season))),
            ("SportsAPIPro", lambda: sports_rows(self.sports_api.league_standings())),
        )
        valid, read_at = {}, {}
        for name, fetch in sources:
            try:
                rows = fetch()
                valid[name] = validate_standings(rows, self.season)
            except (FootballAPIError, SportsAPIProError, ValueError, KeyError, TypeError) as error:
                self.security_log.record("standings_source_unusable", details={
                    "season": self.season, "source": name, "fetched_at": time(), "error": str(error)})
            else:
                read_at[name] = {"fetched_at": time(), "provider_updated_at": max(
                    (row["updated_at"] for row in rows if isinstance(row.get("updated_at"), str)), default=None)}

        selected = next(iter(valid), None)
        status = "single_source" if selected else "pending"
        if len(valid) < 2:
            self.security_log.record("standings_fallback", details={
                "season": self.season, "sources": read_at, "decision": selected or "keep_last_verified"})
        if len(valid) == 2:
            goal, sports = valid["GOAL API"], valid["SportsAPIPro"]
            differences = standings_differences(goal, sports)
            if not differences:
                status = "matched"
            else:
                fixtures = self.database.finished_standings_fixtures(self.season)
                selected = ("GOAL API" if confirmed_advance(goal, sports, fixtures) else
                            "SportsAPIPro" if confirmed_advance(sports, goal, fixtures) else None)
                status = "verified_advance" if selected else "mismatch"
                self.security_log.record("standings_provider_mismatch", details={
                    "season": self.season, "sources": read_at, "differences": differences,
                    "decision": selected or "keep_last_verified"})

        self._standings_verification = status
        self._standings_retry_at = monotonic() + (600 if status == "matched" else 120)
        self._standings_stale = selected is None
        self._standings_source = selected or "GOAL API"
        if selected:
            self._standings = sorted(valid[selected].values(), key=lambda row: row["rank"])
            if status == "matched":
                self.database.save_verified_standings(self.season, self._standings, time())
        else:
            self._standings = self.database.last_verified_standings(self.season)

    def _schedule_loop(self):
        next_refresh = 0
        while True:
            try:
                self.database.advance_transfer_windows(time())
                self.database.update_player_prices(self.season, self.fantasy_team.catalog)
                if monotonic() >= next_refresh:
                    next_refresh = monotonic() + 600
                    self.round_schedule.refresh(self._football_api())
                    self.database.update_player_prices(self.season, self.fantasy_team.catalog)
                    print("Transfer schedule synchronized.", flush=True)
            except (FootballAPIError, ValueError, sqlite3.Error):
                print("Transfer schedule update failed; existing deadlines are retained.", flush=True)
            sleep(5)

    def _score_loop(self):
        """Import up to four newly finished matches per minute independently of scheduling."""
        retry_at = {}
        chart_retry = {}
        chart_fallback = None
        review_retry = {}
        next_review = 0
        while True:
            try:
                pending = self.database.pending_score_fixtures(self.season)
                ready = [fixture for fixture in pending if retry_at.get(fixture, 0) <= monotonic()]
                if ready:
                    api = fallback = None
                    for fixture_id in ready[:4]:
                        try:
                            league_id = self.round_schedule.league_id
                            if not import_cached_fixture(self.database, fixture_id, league_id):
                                if api is None:
                                    api = self._football_api()
                                    # Unmapped players can contribute to match events. Only verified
                                    # player IDs are returned for fantasy scoring.
                                    fallback = SportsFixtureFallback(self.sports_api, self.database, api, league_id,
                                                                     profile_only=True)
                                priority = scoring_priority.set(True)
                                try:
                                    import_fixture(self.database, api, fixture_id, league_id, fallback)
                                finally:
                                    scoring_priority.reset(priority)
                            retry_at.pop(fixture_id, None)
                            self.database.update_player_prices(self.season, self.fantasy_team.catalog)
                            print("Finished fixture scoring imported.", flush=True)
                        except (FootballAPIError, SportsAPIProError, ValueError, KeyError, TypeError) as error:
                            retry_at[fixture_id] = monotonic() + 600
                            print(f"Fixture {fixture_id} scoring unavailable ({type(error).__name__}); will retry.", flush=True)
                chart_fixture = next((key for key in self.database.pending_profile_scores(self.season)
                                      if chart_retry.get(key, 0) <= monotonic()), None)
                if chart_fixture is not None:
                    try:
                        if chart_fallback is None:
                            chart_fallback = SportsFixtureFallback(self.sports_api, self.database, self._football_api(),
                                                                   self.round_schedule.league_id, profile_only=True)
                        details, points = verified_fixture_scores(chart_fallback.goal_api, chart_fixture, chart_fallback)
                        if details.get("id") != chart_fixture or details.get("leagueYear") != self.season or details.get("leagueId") != self.round_schedule.league_id or not points:
                            raise ValueError("Unverified chart fixture.")
                        self.database.save_profile_scores(chart_fixture, points)
                    except (FootballAPIError, SportsAPIProError, ValueError, KeyError, TypeError):
                        chart_retry[chart_fixture] = monotonic() + 3600
                if monotonic() >= next_review:
                    next_review = monotonic() + 600
                    review = self.database.next_score_verification(self.season, time())
                    if review is None:
                        review = next(((fixture, scope, ()) for fixture, scope in self.database.due_score_reviews(self.season, time())
                                       if review_retry.get(fixture, 0) <= monotonic()), None)
                    if review:
                        fixture, scope, players = review
                        try:
                            api = self._football_api()
                            fallback = SportsFixtureFallback(self.sports_api, self.database, api, self.round_schedule.league_id,
                                                            profile_only=bool(players) and scope == 'profile')
                            priority = scoring_priority.set(scope == "league")
                            try:
                                review_fixture(self.database, api, fixture, self.round_schedule.league_id, self.season, scope,
                                               fallback, pending_players=players)
                            finally:
                                scoring_priority.reset(priority)
                            review_retry.pop(fixture, None)
                        except (FootballAPIError, SportsAPIProError, ValueError, KeyError, TypeError):
                            review_retry[fixture] = monotonic() + 3600
            except (FootballAPIError, sqlite3.Error):
                pass
            sleep(60)

    def _statistics_loop(self):
        try:
            sync = StatisticsSync(self.database, self.sports_api, self.season)
            sync.setup()
            mapping = json.loads(Path(__file__).with_name("sports_player_mapping.json").read_text(encoding="utf-8"))
            audit = json.loads(Path(__file__).with_name("player_activity_audit.json").read_text(encoding="utf-8"))
            recheck = audit.get("latest_full_season_recheck", {}) if audit.get("season") == self.season else {}
            audited = recheck.get("fixture_ids", [])
        except (ValueError, OSError, sqlite3.Error, KeyError, TypeError):
            print("Statistics synchronization could not be initialized.", flush=True)
            return
        discipline = None
        discipline_retry = {}
        catalog_sync = None
        while True:
            try:
                result = sync.step()
                try:
                    if catalog_sync is None:
                        roster_aliases = {alias for aliases in self.chart_evidence.get("goal_roster_aliases", {}).values()
                                          for alias in aliases}
                        duplicate = recheck.get("duplicate_removed", {}).get("alias_id")
                        if duplicate:
                            roster_aliases.add(duplicate)
                        catalog_sync = CatalogSync(self.database, self._football_api(), self._catalog_data,
                                                   self.sports_api.SEASON_ID, mapping["players"], audited,
                                                   recheck.get("removed_players", []), roster_aliases)
                    catalog_sync.step()
                except (FootballAPIError, ValueError, KeyError, TypeError, AttributeError):
                    pass
                if result == "rate_limited":
                    print("Statistics synchronization paused by provider quota.", flush=True)
                pending = self.database.pending_discipline_fixtures(self.season)
                ready = next((fixture for fixture in pending if discipline_retry.get(fixture, 0) <= monotonic()), None)
                if ready is not None:
                    try:
                        if discipline is None:
                            discipline = DisciplineSync(self.database, self._football_api(), self.sports_api,
                                                        self.season, self.round_schedule.league_id)
                        discipline.refresh(ready)
                        discipline_retry.pop(ready, None)
                    except (FootballAPIError, SportsAPIProError, ValueError, KeyError, TypeError):
                        discipline_retry[ready] = monotonic() + 3600
            except sqlite3.Error:
                print("Statistics synchronization will retry.", flush=True)
            sleep(12)

    def serve_forever(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(self.address)
            listener.listen()
            print(f"Listening on {listener.getsockname()}", flush=True)
            Thread(target=self._schedule_loop, daemon=True).start()
            Thread(target=self._score_loop, daemon=True).start()
            Thread(target=self._statistics_loop, daemon=True).start()
            Thread(target=self._recommendation_loop, daemon=True).start()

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
    parser = argparse.ArgumentParser(description="Fantasy XI server")
    parser.add_argument("--host", default="127.0.0.1", help="Address to listen on")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--cert-dir", type=Path)
    args = parser.parse_args()
    try:
        Server(host=args.host, port=args.port, cert_directory=args.cert_dir).serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    except FileNotFoundError as error:
        raise SystemExit(f"Server file missing: {error}. Run generate_tls_certificate.py to set up TLS.") from None
