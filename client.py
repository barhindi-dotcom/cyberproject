import argparse
import json
import socket
import ssl
from getpass import getpass
from pathlib import Path

from protocol import MAX_MESSAGE_BYTES, MAX_RESPONSE_BYTES
from google_callback import receive_google_code


class Client:
    def __init__(self, host="127.0.0.1", port=5000, trusted_certificate=None):
        self.address = (host, port)
        if trusted_certificate is None:
            trusted_certificate = Path(__file__).with_name("certs") / "server-cert.pem"
        self.tls = ssl.create_default_context(cafile=str(trusted_certificate))
        self.tls.minimum_version = ssl.TLSVersion.TLSv1_2
        self._token = None
        self.team_name = None
        self.username = None
        self.role = None

    def _exchange(self, request, timeout=5):
        if len(request) > MAX_MESSAGE_BYTES:
            raise ValueError("Request is too large.")
        with socket.create_connection(self.address, timeout=timeout) as connection:
            with self.tls.wrap_socket(connection, server_hostname=self.address[0]) as secure_connection:
                secure_connection.sendall(request)
                with secure_connection.makefile("rb") as messages:
                    response = messages.readline(MAX_RESPONSE_BYTES + 1)
        if len(response) > MAX_RESPONSE_BYTES or not response.endswith(b"\n"):
            raise ValueError("Incomplete or oversized server response.")
        return response

    def ping(self):
        if self._exchange(b"PING\n") != b"PONG\n":
            raise ValueError("Server did not return PONG.")
        return "PONG"

    def _team_request(self, action, **fields):
        request = {"action": action, **fields}
        payload = (json.dumps(request, ensure_ascii=False) + "\n").encode("utf-8")
        if action == "google_finish":
            response = self._exchange(payload, timeout=20)
        elif action == "market_statistics":
            response = self._exchange(payload, timeout=15)
        elif action == "real_league_table":
            response = self._exchange(payload, timeout=25)
        elif action == "admin_api_check":
            response = self._exchange(payload, timeout=25)
        elif action == "scout_chat":
            response = self._exchange(payload, timeout=38)
        else:
            response = self._exchange(payload)
        return json.loads(response.decode("utf-8"))

    def validate_team(self, player_ids, captain_id):
        return self._team_request("validate_team", player_ids=player_ids, captain_id=captain_id)

    def register(self, username, password):
        return self._team_request("register", username=username, password=password)

    def create_admin(self, username, password):
        return self._team_request("create_admin", token=self._token, username=username, password=password)

    def admin_request(self, action, **fields):
        return self._team_request(action, token=self._token, **fields)

    def admin_team_market(self, username):
        return self._with_catalog(self.admin_request("admin_team_market", username=username))

    def _accept_session(self, response):
        if response["ok"] and "token" in response:
            self.username = response["username"]
            self._token = response["token"]
            self.team_name = response.get("team_name")
            self.role = response.get("role", "user")
        return response

    def login(self, username, password):
        if self._token is not None:
            self.logout()
        response = self._accept_session(self._team_request("login", username=username, password=password))
        return response["ok"], response.get("error")

    def google_login(self, cancel=None):
        if self._token is not None:
            self.logout()
        response = receive_google_code(lambda port: self._team_request("google_begin", port=port), cancel)
        if not response["ok"]:
            return response
        return self._accept_session(self._team_request("google_finish", state=response["state"], code=response["code"]))

    def google_create(self, ticket, username):
        return self._accept_session(self._team_request("google_create", ticket=ticket, username=username))

    def google_link(self, ticket, username, password):
        return self._accept_session(self._team_request("google_link", ticket=ticket, username=username, password=password))

    def logout(self):
        if self._token is None:
            return {"ok": True}
        response = self._team_request("logout", token=self._token)
        if response["ok"]:
            self._token = None
            self.team_name = None
            self.username = None
            self.role = None
        return response

    def set_team_name(self, name):
        response = self._team_request("set_team_name", token=self._token, name=name)
        if response["ok"]:
            self.team_name = response["team_name"]
        return response

    def save_team(self, player_ids, captain_id):
        return self._team_request(
            "save_team", player_ids=player_ids, captain_id=captain_id, token=self._token
        )

    def load_team(self):
        return self._with_catalog(self._team_request("load_team", token=self._token))

    def team_statistics(self):
        return self._team_request("team_statistics", token=self._token)

    def scout_chat(self, question, history):
        return self._team_request("scout_chat", token=self._token, question=question, history=history)

    def team_statistics_round(self, number):
        return self._team_request("team_statistics_round", token=self._token, round=number)

    def catalog_updates(self):
        players = []
        offset = 0
        while offset is not None:
            response = self._team_request("catalog_updates", offset=offset)
            if not response["ok"]:
                raise ValueError(response["error"])
            players.extend(response["players"])
            offset = response["next_offset"]
        return players

    def market_statistics(self, *, include_recommendations=False):
        players = {}
        recommendations = {}
        offset = 0
        while offset is not None:
            response = self._team_request("market_statistics", token=self._token, offset=offset)
            if not response["ok"]:
                raise ValueError(response["error"])
            players.update({player: (points, ownership) for player, points, ownership in response["players"]})
            recommendations.update(response.get("recommendations", {}))
            offset = response["next_offset"]
        return (players, recommendations) if include_recommendations else players

    def _with_catalog(self, response):
        if response["ok"]:
            response["catalog_updates"] = self.catalog_updates() if response.pop("catalog_next_offset", None) is not None else []
        return response

    def home_overview(self):
        return self._with_catalog(self._team_request("home_overview", token=self._token))

    def round_results(self, round_number=None):
        fields = {} if round_number is None else {"round": round_number}
        return self._with_catalog(self._team_request("round_results", token=self._token, **fields))

    def real_league_table(self):
        return self._team_request("real_league_table", token=self._token)

    def round_score(self, season, round_number):
        return self._team_request(
            "round_score", season=season, round=round_number, token=self._token
        )

    def player_profile(self, player_id):
        return self._team_request("player_profile", token=self._token, player_id=player_id)

    def create_league(self, name):
        return self._team_request("create_league", name=name, token=self._token)

    def join_league(self, code):
        return self._team_request("join_league", code=code, token=self._token)

    def rename_league(self, code, name):
        return self._team_request("rename_league", code=code, name=name, token=self._token)

    def remove_league_member(self, code, username, reason):
        return self._team_request("remove_league_member", code=code, username=username, reason=reason, token=self._token)

    def delete_league(self, code):
        return self._team_request("delete_league", code=code, token=self._token)

    def set_league_manager(self, code, username, is_manager):
        return self._team_request("set_league_manager", code=code, username=username, is_manager=is_manager,
                                  token=self._token)

    def league_notices(self, acknowledged=None):
        fields = {} if acknowledged is None else {"acknowledged": acknowledged}
        return self._team_request("league_notices", token=self._token, **fields)

    def list_leagues(self, offset=0):
        return self._team_request("list_leagues", offset=offset, token=self._token)

    def global_table(self, offset=0):
        return self._team_request("global_table", offset=offset, token=self._token)

    def league_table(self, code, offset=0):
        return self._team_request("league_table", code=code, offset=offset, token=self._token)


def read_players():
    catalog_path = Path(__file__).with_name("players.json")
    with catalog_path.open(encoding="utf-8") as catalog:
        return json.load(catalog)["players"]


def player_name(player):
    return player.get("name_he") or player["name"]


def player_club(player):
    return player.get("club_he") or player["club"]


def choose_team(client, save=False):
    market = client.load_team() if save else client._with_catalog(client._team_request("market_prices"))
    if not market["ok"]:
        raise ValueError(market["error"])
    players = read_players() + market["catalog_updates"]
    for player in players:
        units = market["price_units"].get(player["player_id"])
        if units is not None:
            player["price_millions"] = units / 10
    if save:
        print(f"Team value: {market['team_value_units'] / 10} million; cash: {market['cash_units'] / 10} million.")
    by_number = dict(enumerate(players, start=1))

    for number, player in by_number.items():
        print(
            f"{number:2}. {player_name(player)} | {player_club(player)} | "
            f"{player['position']} | {player['price_millions']} million"
        )

    try:
        numbers = input("Enter 11 player numbers separated by spaces: ").split()
        player_ids = [by_number[int(number)]["player_id"] for number in numbers]
        captain = int(input("Enter the captain's player number: "))
        captain_id = by_number[captain]["player_id"]
    except (KeyError, ValueError):
        raise ValueError("Enter player numbers from the list.") from None

    submit = client.save_team if save else client.validate_team
    response = submit(player_ids, captain_id)
    if response["ok"]:
        status = "Team saved" if save else "Valid team"
        print(f"{status}. Total cost: {response['total_millions']} million.")
    else:
        print(f"Request rejected: {response['error']}")


def show_saved_team(client):
    response = client.load_team()
    if not response["ok"]:
        print(f"Could not load team: {response['error']}")
        return
    team = response["team"]
    if team is None:
        print("No saved team yet.")
        return

    names = {player["player_id"]: player_name(player) for player in read_players() + response.get("catalog_updates", [])}
    print("Saved lineup:")
    for player_id in team["player_ids"]:
        print(f"- {names.get(player_id, player_id)}")
    captain_id = team["captain_id"]
    print(f"Captain: {names.get(captain_id, captain_id)}")


def show_round_score(client, season, round_number):
    response = client.round_score(season, round_number)
    if not response["ok"]:
        raise ValueError(response["error"])
    score = response["score"]
    if score is None:
        print("No locked lineup for this round.")
        return
    names = {player["player_id"]: player_name(player) for player in read_players() + client.catalog_updates()}
    for player_id, points in score["player_points"].items():
        captain = " (captain x2)" if player_id == score["captain_id"] else ""
        print(f"{names.get(player_id, player_id)}{captain}: {points}")
    print(f"Total: {score['total_points']} points from {score['matches_imported']} imported matches.")


def show_league(league):
    print(f"{league['name']} ({league['season']}) | Invite code: {league['invite_code']}")


def show_leagues(client):
    offset = 0
    while offset is not None:
        response = client.list_leagues(offset)
        if not response["ok"]:
            raise ValueError(response["error"])
        if offset == 0 and not response["leagues"]:
            print("You have not joined any private leagues yet.")
        for league in response["leagues"]:
            show_league(league)
        offset = response["next_offset"]


def show_league_table(client, code):
    offset = 0
    while offset is not None:
        response = client.league_table(code, offset)
        if not response["ok"]:
            raise ValueError(response["error"])
        if offset == 0:
            print(f"{response['name']} ({response['season']}) - standings")
        for row in response["standings"]:
            print(f"{row['rank']}. {row['username']}: {row['points']} points")
        offset = response["next_offset"]


def interactive_session(client):
    while True:
        action = input("Choose load, save, leagues or logout: ").strip().lower()
        if action == "logout":
            return
        if action == "load":
            show_saved_team(client)
        elif action == "save":
            choose_team(client, save=True)
        elif action == "leagues":
            show_leagues(client)
        else:
            print("Unknown action.")


def google_sign_in_interactive(client):
    response = client.google_login()
    if response["ok"] and "setup_ticket" in response:
        ticket = response["setup_ticket"]
        link = response["link_required"] or input("Link an existing fantasy account? (y/n): ").lower() == "y"
        username = input("Username: ")
        response = client.google_link(ticket, username, getpass("Password: ")) if link else client.google_create(ticket, username)
    if not response["ok"]:
        raise ValueError(response["error"])
    if not client.team_name:
        response = client.set_team_name(input("Team name: "))
        if not response["ok"]:
            raise ValueError(response["error"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fantasy football client")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--ping", action="store_true", help="Check the server connection")
    actions.add_argument("--register", action="store_true", help="Create an account")
    actions.add_argument("--google-login", action="store_true", help="Sign in with Google and start a session")
    actions.add_argument("--save", action="store_true", help="Choose and save a lineup")
    actions.add_argument("--load", action="store_true", help="Show the saved lineup")
    actions.add_argument("--score", nargs=2, metavar=("SEASON", "ROUND"), help="Show points for a round")
    actions.add_argument("--create-league", metavar="NAME", help="Create a private league")
    actions.add_argument("--join-league", metavar="CODE", help="Join a private league")
    actions.add_argument("--leagues", action="store_true", help="List your private leagues")
    actions.add_argument("--league-table", metavar="CODE", help="Show a private league's standings")
    actions.add_argument("--session", action="store_true", help="Stay logged in until you choose logout")
    args = parser.parse_args()
    client = None
    try:
        client = Client()
        if args.ping:
            print(client.ping())
        elif args.register:
            response = client.register(input("Username: "), getpass("Password (8-12 characters, letter and digit): "))
            if not response["ok"]:
                raise ValueError(response["error"])
            print("Account created. You can sign in now.")
        elif args.google_login:
            google_sign_in_interactive(client)
            interactive_session(client)
        elif args.save or args.load or args.score or args.create_league is not None \
                or args.join_league is not None or args.leagues or args.league_table is not None or args.session:
            username = input("Username: ")
            password = getpass("Password: ")
            logged_in, error = client.login(username, password)
            if not logged_in:
                raise ValueError(error)
            if args.session:
                interactive_session(client)
            elif args.save:
                choose_team(client, save=True)
            elif args.score:
                season, round_number = args.score
                show_round_score(client, season, int(round_number))
            elif args.create_league is not None or args.join_league is not None:
                response = (client.create_league(args.create_league) if args.create_league is not None
                            else client.join_league(args.join_league))
                if not response["ok"]:
                    raise ValueError(response["error"])
                show_league(response["league"])
            elif args.leagues:
                show_leagues(client)
            elif args.league_table is not None:
                show_league_table(client, args.league_table)
            else:
                show_saved_team(client)
        else:
            choose_team(client)
    except (OSError, ValueError, EOFError) as error:
        raise SystemExit(f"Client error: {error}") from None
    finally:
        if client is not None and client._token is not None:
            try:
                response = client.logout()
                if response["ok"] and args.session:
                    print("Logged out.")
                elif not response["ok"]:
                    print("Could not confirm logout with the server.")
            except (OSError, ValueError):
                print("Could not confirm logout with the server.")
