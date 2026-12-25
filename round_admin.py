"""Local commands for locking a round and importing a finished fixture."""

import argparse
import json
from pathlib import Path

from database import Database
from football_api import FootballAPI, FootballAPIError
from sports_api_pro import SportsAPIPro, SportsAPIProError
from sports_fixture_fallback import SportsFixtureFallback


def verified_fixture_scores(api, fixture_id, fallback=None):
    try:
        details, scores = api.fixture_scoring_data(fixture_id)
    except (FootballAPIError, ValueError, KeyError, TypeError):
        if fallback is None:
            raise
        details, scores = fallback.fixture_scoring_data(fixture_id)
    return details, scores


def import_fixture(database, api, fixture_id, league_id, fallback=None):
    details, scores = verified_fixture_scores(api, fixture_id, fallback)
    if details.get("leagueId") != league_id:
        raise ValueError("The match does not belong to the fantasy league.")
    canonical_id = details.get("id")
    round_label = str(details.get("matchRound", ""))
    if not isinstance(canonical_id, str) or not canonical_id or not round_label.isdecimal():
        raise ValueError("The provider did not return a fixture ID and a numeric round.")
    season, round_number = details.get("leagueYear"), int(round_label)
    points = {player_id: row["total_points"] for player_id, row in scores.items()}
    database.record_fixture(canonical_id, season, round_number, points, scores)
    return season, round_number, len(points)


def review_fixture(database, api, fixture_id, league_id, season, scope, fallback=None):
    details, scores = verified_fixture_scores(api, fixture_id, fallback)
    if (details.get('id'), details.get('leagueYear'), details.get('leagueId'), details.get('matchStatus')) != (
        fixture_id, season, league_id, 'FINISHED'
    ) or not scores:
        raise ValueError('Unverified score review.')
    evidence = json.loads(Path(__file__).with_name('verified_chart_identities.json').read_text(encoding='utf-8'))
    if evidence['season'] == season:
        aliases = evidence.get('goal_roster_aliases', {}).get(fixture_id, {})
        normalized = {aliases.get(key, key): row for key, row in scores.items()}
        if len(normalized) != len(scores) or set(normalized) & set(evidence.get('confirmed_absences', {}).get(fixture_id, [])):
            raise ValueError('Recalculated lineup conflicts with verified match identities.')
        scores = normalized
    if scope == 'league':
        database.record_fixture(fixture_id, season, int(details['matchRound']),
                                {key: row['total_points'] for key, row in scores.items()}, scores)
    else:
        database.save_profile_scores(fixture_id, scores)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    lock = commands.add_parser("lock")
    lock.add_argument("season")
    lock.add_argument("round", type=int)
    importer = commands.add_parser("import")
    importer.add_argument("fixture_id")
    history = commands.add_parser("history", help="Show recorded score corrections for a fixture")
    history.add_argument("fixture_id")
    args = parser.parse_args()

    database = Database()
    if args.action == "history":
        print(json.dumps(database.fixture_score_history(args.fixture_id), ensure_ascii=False, indent=2))
        return
    if args.action == "lock":
        count = database.lock_round(args.season, args.round)
        if count is None:
            print("Round already locked.")
        else:
            print(f"Round locked. Saved lineups: {count}.")
        return

    catalog = Path(__file__).with_name("players.json")
    league_id = json.loads(catalog.read_text(encoding="utf-8"))["league_id"]
    api = FootballAPI()
    fallback = SportsFixtureFallback(SportsAPIPro(), database, api, league_id)
    season, round_number, count = import_fixture(database, api, args.fixture_id, league_id, fallback)
    print(f"Fixture imported into {season}, round {round_number}. Scored players: {count}.")


if __name__ == "__main__":
    try:
        main()
    except (FootballAPIError, SportsAPIProError, ValueError) as error:
        raise SystemExit(str(error)) from None
