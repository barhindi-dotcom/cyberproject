"""Reconstruct regulation minutes from GOAL API match data."""

import re


class MatchMinutesError(ValueError):
    """The available match data is insufficient for minutes scoring."""


def _rows(value, name):
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise MatchMinutesError(f"Missing or invalid {name}.")
    return value


def _clock(row):
    match = re.fullmatch(r"(\d{1,2})(?:\s*\+\s*(\d{1,2}))?", str(row.get("time", "")).strip())
    if match is None:
        raise MatchMinutesError("Missing or invalid event minute.")
    minute, added = int(match[1]), int(match[2] or 0)
    if minute > 90 or (match[2] is not None and minute not in (45, 90)):
        raise MatchMinutesError("Event is outside the regulation match clock.")
    return minute, added


def _side_minutes(starters, bench, changes, intervals):
    player_ids = {}
    for row in starters + bench:
        key, player_id = row.get("playerKey"), row.get("playerId")
        if not key or not isinstance(player_id, str) or not player_id or str(key) in player_ids:
            raise MatchMinutesError("Missing or duplicate lineup player identity.")
        player_ids[str(key)] = player_id
    if len(starters) != 11 or len(set(player_ids.values())) != len(player_ids):
        raise MatchMinutesError("Expected 11 distinct starters and unique player IDs.")

    on_pitch = {str(row["playerKey"]): 0 for row in starters}
    spans = {key: [None, None] for key in on_pitch}
    minutes = dict.fromkeys(player_ids, 0)
    played = set(on_pitch)
    sent_off = set()
    for clock, outgoing, incoming in sorted(changes, key=lambda change: change[0]):
        minute = clock[0]
        if outgoing not in player_ids:
            raise MatchMinutesError("Event player is missing from the lineup.")

        if incoming is None:
            sent_off.add(outgoing)
            if outgoing in on_pitch:
                minutes[outgoing] = minute - on_pitch.pop(outgoing)
                spans[outgoing][1] = clock
            continue

        # GOAL API reports the sampled interval substitutions at 46.
        if minute == 46:
            minute = 45
        if outgoing not in on_pitch or incoming not in player_ids or incoming in played | sent_off:
            raise MatchMinutesError("Substitution conflicts with the lineup or earlier events.")
        minutes[outgoing] = minute - on_pitch.pop(outgoing)
        on_pitch[incoming] = minute
        spans[outgoing][1] = clock
        spans[incoming] = [clock, None]
        played.add(incoming)

    for key, entered in on_pitch.items():
        minutes[key] = 90 - entered
    if any(value < 0 for value in minutes.values()):
        raise MatchMinutesError("Events imply negative playing time.")
    if intervals is not None:
        intervals.update((player_ids[key], span) for key, span in spans.items())
    return {player_ids[key]: value for key, value in minutes.items()}, {player_ids[key] for key in played}


def _abbreviated_name(value):
    parts = value.casefold().replace(".", "").split() if isinstance(value, str) else []
    return (parts[0][0], tuple(parts[1:])) if len(parts) >= 2 else None


def _coach_card(row, side, lineups):
    lineup = lineups.get(side)
    coaches = lineup.get("coach", []) if isinstance(lineup, dict) else []
    name = _abbreviated_name(row.get(side + "Fault"))
    return name is not None and any(
        _abbreviated_name(coach.get("lineupPlayer")) == name for coach in coaches
    )


def card_events(cards, lineups):
    """Yield the card type, team, player key and clock from each distinct card."""
    seen = set()
    for row in _rows(cards, "cards"):
        kind = row.get("card")
        if kind not in ("yellow card", "red card"):
            raise MatchMinutesError("Unverified card type; cannot determine dismissals.")
        sides = [side for side in ("home", "away") if row.get(side + "PlayerId") or row.get(side + "Fault")]
        if len(sides) != 1:
            raise MatchMinutesError("Missing or ambiguous card player ID.")
        side = sides[0]
        key = row.get(side + "PlayerId")
        if not key:
            if _coach_card(row, side, lineups):
                continue
            raise MatchMinutesError("Missing card player ID.")
        event = (kind, side, str(key), _clock(row))
        if event not in seen:
            seen.add(event)
            yield event


def reconstruct_minutes(lineups, substitutions, cards):
    """Return minutes by catalog player ID, including zero for unused substitutes."""
    minutes, _ = reconstruct_participation(lineups, substitutions, cards)
    return minutes


def reconstruct_participation(lineups, substitutions, cards, *, intervals=None):
    """Return regulation minutes and the IDs of players who entered the pitch."""
    if not isinstance(lineups, dict) or lineups.get("hasLineups") is False:
        raise MatchMinutesError("Match lineups are unavailable.")
    changes = {"home": [], "away": []}
    for row in _rows(substitutions, "substitutions"):
        side, value = row.get("team"), row.get("substitutionPlayerId")
        if side in changes and row.get('exitPlayerId') and value is None:
            changes[side].append((_clock(row), str(row['exitPlayerId']), None))
            continue
        if side not in ("home", "away") or not isinstance(value, str):
            raise MatchMinutesError("Missing substitution team or player IDs.")
        pair = [key.strip() for key in value.split("|")]
        if len(pair) != 2 or not all(pair):
            raise MatchMinutesError("Expected outgoing and incoming player IDs.")
        changes[side].append((_clock(row), *pair))

    for kind, side, key, clock in card_events(cards, lineups):
        if kind == "red card":
            changes[side].append((clock, key, None))

    minutes = {}
    appeared = set()
    for side, side_changes in changes.items():
        lineup = lineups.get(side)
        if not isinstance(lineup, dict):
            raise MatchMinutesError(f"Missing {side} lineup.")
        starters = _rows(lineup.get("startingLineups"), f"{side} starters")
        bench = _rows(lineup.get("substitutes"), f"{side} bench")
        side_minutes, side_appeared = _side_minutes(starters, bench, side_changes, intervals)
        appeared.update(side_appeared)
        if minutes.keys() & side_minutes.keys():
            raise MatchMinutesError("The same player appears for both teams.")
        minutes.update(side_minutes)
    return minutes, appeared


def minutes_bonus(minutes):
    """Award only the highest applicable regulation-minutes bonus."""
    if type(minutes) is not int or not 0 <= minutes <= 90:
        raise ValueError("Minutes must be an integer between 0 and 90.")
    if minutes == 90:
        return 2
    return int(minutes >= 60)
