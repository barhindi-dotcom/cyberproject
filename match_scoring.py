"""Score one finished GOAL API fixture without keeping a running total."""

from collections import Counter, defaultdict

from match_minutes import MatchMinutesError, _clock, card_events, minutes_bonus, reconstruct_participation


CLEAN_SHEET_POINTS = {"Goalkeepers": 5, "Defenders": 3, "Midfielders": 0, "Forwards": 0}


class MatchScoringError(ValueError):
    """The available match data cannot be scored reliably."""


def score_match(details, lineups, substitutions, cards, events):
    if not isinstance(details, dict) or details.get("matchStatus") != "FINISHED":
        raise MatchScoringError("Scoring requires a finished match.")
    intervals = {}
    minutes, appeared = reconstruct_participation(lineups, substitutions, cards, intervals=intervals)
    starters = {row['playerId'] for side in ('home', 'away') for row in lineups[side]['startingLineups']}
    positions = {row["playerId"]: row.get("playerPosition") for side in ("home", "away")
                 for group in ("startingLineups", "substitutes") for row in lineups[side][group]}
    sides = ("home", "away")
    player_ids = {
        (side, str(row["playerKey"])): row["playerId"]
        for side in sides
        for group in ("startingLineups", "substitutes")
        for row in lineups[side][group]
    }
    team_sides = {player: side for (side, _), player in player_ids.items()}

    def identify(side, key):
        try:
            return player_ids[side, str(key)]
        except KeyError:
            raise MatchScoringError("An event player could not be matched to the lineup.") from None

    if not isinstance(events, list):
        raise MatchScoringError("Goal events are unavailable.")
    goals, assists, own_goals, goals_per_side = Counter(), Counter(), Counter(), Counter()
    seen_goals = {}
    goal_clocks = defaultdict(list)
    for row in events:
        if not isinstance(row, dict) or row.get("type") != "GOAL" or not row.get("id"):
            raise MatchScoringError("Unverified goal event.")
        event_id = row["id"]
        if event_id in seen_goals:
            if seen_goals[event_id] != row:
                raise MatchScoringError("Conflicting goal events for the same ID.")
            continue
        seen_goals[event_id] = row
        if row.get("info") not in (None, "", "Penalty"):
            raise MatchScoringError("Unverified goal type; review before scoring.")
        scorers = [side for side in sides if row.get(side + "ScorerId")]
        if len(scorers) != 1:
            raise MatchScoringError("Missing or ambiguous scorer.")
        side = scorers[0]
        try:
            goal_clocks[side].append(_clock(row))
        except MatchMinutesError:
            goal_clocks[side].append(None)
        scorer_name = row.get(side + "Scorer")
        # For an own goal, GOAL API puts the conceding player in the
        # scorer fields of the team whose score increased.
        own_goal = isinstance(scorer_name, str) and scorer_name.strip().casefold().endswith("(o.g.)")
        goals_per_side[side] += 1
        if own_goal:
            opponent = "away" if side == "home" else "home"
            own_goals[identify(opponent, row[side + "ScorerId"])] += 1
            continue

        goals[identify(side, row[side + "ScorerId"])] += 1
        assist = row.get(side + "AssistId")
        if assist:
            assists[identify(side, assist)] += 1
        elif row.get(side + "Assist"):
            raise MatchScoringError("An assist has no player ID.")

    for side in sides:
        if str(details.get(side + "TeamFtScore")) != str(goals_per_side[side]):
            raise MatchScoringError("Goal events do not match the full-time score.")

    clean_sheet_points = {}
    for side, opponent in (("home", "away"), ("away", "home")):
        if goals_per_side[opponent] == 0:
            for group in ("startingLineups", "substitutes"):
                for row in lineups[side][group]:
                    player = row["playerId"]
                    if minutes[player] < 60:
                        continue
                    position = row.get("playerPosition")
                    if not isinstance(position, str) or position not in CLEAN_SHEET_POINTS:
                        raise MatchScoringError("Missing or unrecognized position for clean-sheet scoring.")
                    clean_sheet_points[player] = CLEAN_SHEET_POINTS[position]

    player_cards = defaultdict(lambda: (set(), set()))
    for kind, side, key, clock in card_events(cards, lineups):
        yellows, reds = player_cards[identify(side, key)]
        (yellows if kind == "yellow card" else reds).add(clock)

    totals = {}
    for player, played in minutes.items():
        yellows, reds = player_cards[player]
        # GOAL API reports a second yellow as an earlier yellow, then a
        # yellow and a red at the same clock for the same player.
        second_yellow = any(red in yellows and any(yellow < red for yellow in yellows) for red in reds)
        card_points = (-5 if reds else 0) - (0 if second_yellow else len(yellows))
        bonus = minutes_bonus(played)
        hat_trick_bonus = 3 if goals[player] >= 3 else 0
        clean_sheet_bonus = clean_sheet_points.get(player, 0)
        totals[player] = {
            "team_side": team_sides[player],
            "team_score": goals_per_side[team_sides[player]],
            "opponent_score": goals_per_side["away" if team_sides[player] == "home" else "home"],
            "position": {"Goalkeepers": "GK", "Defenders": "DEF", "Midfielders": "MID", "Forwards": "FWD"}.get(positions[player]),
            "minutes": played,
            "appeared": player in appeared,
            "role": "starter" if player in starters else "substitute" if player in appeared else "bench",
            "yellow_cards": 0 if second_yellow else len(yellows),
            "red_cards": int(bool(reds)),
            "second_yellow": second_yellow,
            "minutes_bonus": bonus,
            "goals": goals[player],
            "assists": assists[player],
            "own_goals": own_goals[player],
            "own_goal_points": -2 * own_goals[player],
            "card_points": card_points,
            "hat_trick_bonus": hat_trick_bonus,
            "clean_sheet_bonus": clean_sheet_bonus,
            "total_points": (
                bonus + 3 * goals[player] + 2 * assists[player] + card_points
                + hat_trick_bonus + clean_sheet_bonus - 2 * own_goals[player]
            ),
        }
        if player in intervals:
            entered, exited = intervals[player]
            clocks = goal_clocks['away' if team_sides[player] == 'home' else 'home']
            if entered is None and exited is None:
                totals[player]['goals_conceded_on_pitch'] = len(clocks)
            elif all(clock is not None and clock not in (entered, exited) for clock in clocks):
                totals[player]['goals_conceded_on_pitch'] = sum(
                    (entered is None or entered < clock) and (exited is None or clock < exited) for clock in clocks)
    return totals
