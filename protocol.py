"""Validate the JSON messages accepted by the fantasy server."""

import json


MAX_MESSAGE_BYTES = 4096
MAX_RESPONSE_BYTES = 98304
LEAGUE_PAGE_SIZE = 10

# Each operation defines the required and optional JSON fields.
REQUEST_FIELDS = {
    "register": ({"username": str, "password": str}, {}),
    "create_admin": ({"token": str, "username": str, "password": str}, {}),
    "admin_create_user": ({"token": str, "username": str, "password": str}, {}),
    "admin_accounts": ({"token": str, "search": str, "offset": int}, {"role": str}),
    "admin_create_team": ({"token": str, "username": str, "name": str, "player_ids": list, "captain_id": str}, {}),
    "admin_team_market": ({"token": str, "username": str}, {}),
    "admin_prepare_delete": ({"token": str, "username": str, "target": str}, {}),
    "admin_confirm_delete": ({"token": str, "confirmation": str}, {}),
    "admin_game_players": ({"token": str, "search": str, "offset": int}, {}),
    "admin_game_update_player": ({"token": str, "player_id": str, "price_units": int, "position": str}, {}),
    "admin_game_rounds": ({"token": str}, {}),
    "admin_game_window": ({"token": str, "round": int, "mode": str}, {}),
    "admin_game_broadcast": ({"token": str, "message": str}, {}),
    "admin_api_overview": ({"token": str}, {}),
    "admin_api_check": ({"token": str, "provider": str}, {}),
    "admin_api_settings": ({"token": str, "gemini_daily": int, "gemini_interval": int,
                            "sports_match_reserve": int, "sports_no_match_reserve": int}, {}),
    "google_begin": ({"port": int}, {}),
    "google_finish": ({"state": str, "code": str}, {}),
    "google_create": ({"ticket": str, "username": str}, {}),
    "google_link": ({"ticket": str, "username": str, "password": str}, {}),
    "login": ({"username": str, "password": str}, {}),
    "logout": ({"token": str}, {}),
    "validate_team": ({"player_ids": list, "captain_id": str}, {}),
    "save_team": ({"token": str, "player_ids": list, "captain_id": str}, {}),
    "set_team_name": ({"token": str, "name": str}, {}),
    "market_prices": ({}, {}),
    "market_statistics": ({"token": str}, {"offset": int}),
    "team_statistics": ({"token": str}, {}),
    "scout_chat": ({"token": str, "question": str}, {"history": list}),
    "team_statistics_round": ({"token": str, "round": int}, {}),
    "catalog_updates": ({}, {"offset": int}),
    "load_team": ({"token": str}, {}),
    "home_overview": ({"token": str}, {}),
    "round_results": ({"token": str}, {"round": int}),
    "real_league_table": ({"token": str}, {}),
    "round_score": ({"token": str, "season": str, "round": int}, {}),
    "player_profile": ({"token": str, "player_id": str}, {}),
    "create_league": ({"token": str, "name": str}, {}),
    "join_league": ({"token": str, "code": str}, {}),
    "rename_league": ({"token": str, "code": str, "name": str}, {}),
    "remove_league_member": ({"token": str, "code": str, "username": str, "reason": str}, {}),
    "delete_league": ({"token": str, "code": str}, {}),
    "set_league_manager": ({"token": str, "code": str, "username": str, "is_manager": bool}, {}),
    "league_notices": ({"token": str}, {"acknowledged": int}),
    "list_leagues": ({"token": str}, {"offset": int}),
    "global_table": ({"token": str}, {"offset": int}),
    "league_table": ({"token": str, "code": str}, {"offset": int}),
}


def unique_fields(pairs):
    message = {}
    for key, value in pairs:
        if key in message:
            raise ValueError("Duplicate JSON field.")
        message[key] = value
    return message


def reject_constant(value):
    raise ValueError("Unsupported JSON number.")


def decode_request(request):
    if len(request) > MAX_MESSAGE_BYTES or not request.endswith(b"\n"):
        raise ValueError("Incomplete or oversized message.")
    return json.loads(
        request.decode("utf-8"),
        object_pairs_hook=unique_fields,
        parse_constant=reject_constant,
    )


def validate_request(message):
    if not isinstance(message, dict):
        raise ValueError("Request must be a JSON object.")
    action = message.get("action")
    if not isinstance(action, str) or action not in REQUEST_FIELDS:
        raise ValueError("Unknown request.")
    required, optional = REQUEST_FIELDS[action]
    if required.keys() - message.keys():
        raise ValueError("Missing required request fields.")
    if message.keys() - (required.keys() | optional.keys() | {"action"}):
        raise ValueError("Unexpected request fields.")
    for field, expected_type in {**required, **optional}.items():
        if field in message and type(message[field]) is not expected_type:
            raise ValueError(f"Invalid type for {field}.")
    # JSON escapes can produce unpaired Unicode surrogates that are not valid UTF-8.
    # Reject them before an error response or a database operation can echo them.
    strings = [value for value in message.values() if isinstance(value, str)]
    if isinstance(message.get("player_ids"), list):
        strings.extend(value for value in message["player_ids"] if isinstance(value, str))
    try:
        for value in strings:
            value.encode("utf-8")
    except UnicodeError:
        raise ValueError("Invalid Unicode text in request.") from None
    if "ticket" in message and not 1 <= len(message["ticket"]) <= 128:
        raise ValueError("Invalid Google account-setup ticket.")
    if "token" in message and not 1 <= len(message["token"]) <= 128:
        raise ValueError("Invalid session token.")
    if "player_id" in message and not 1 <= len(message["player_id"]) <= 128:
        raise ValueError("Invalid player ID.")
    if action == "scout_chat":
        history = message.get("history", [])
        if not 1 <= len(message["question"].strip()) <= 400 or len(history) > 4 or any(
            type(entry) is not dict or set(entry) != {"role", "text"} or entry["role"] not in ("user", "assistant")
            or type(entry["text"]) is not str or not 1 <= len(entry["text"]) <= 280
            for entry in history
        ):
            raise ValueError("Invalid Scout chat message.")
        try:
            for entry in history:
                entry["text"].encode("utf-8")
        except UnicodeError:
            raise ValueError("Invalid Unicode text in chat history.") from None
    if "player_ids" in message:
        if len(message["player_ids"]) != 11:
            raise ValueError("Choose exactly 11 players.")
        if any(
            not isinstance(player_id, str) or not 1 <= len(player_id) <= 128
            for player_id in message["player_ids"]
        ) or not 1 <= len(message["captain_id"]) <= 128:
            raise ValueError("Invalid player or captain ID.")
