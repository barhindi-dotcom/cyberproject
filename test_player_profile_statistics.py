import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from database import Database
from discipline_sync import sports_discipline
from player_profile import read_player_profile, summarize_matches
from round_admin import review_fixture


class ProfileStatisticsTests(unittest.TestCase):
    def test_goalkeeper_chart_links_saves_to_the_verified_fixture(self):
        with TemporaryDirectory() as directory:
            db = Database(Path(directory) / 'test.sqlite3')
            season, season_id = '2026/2027', 96740
            db.update_transfer_windows(season, [], 0, fixtures=[
                ('first', season, 1, 100, 'My Club', 'Other', 'FINISHED', 0, 2),
                ('second', season, 2, 90000, 'Other', 'My Club', 'FINISHED', 0, 0),
                ('bench', season, 3, 180000, 'My Club', 'Other', 'FINISHED', 0, 1),
            ])
            for fixture, minutes, conceded in [('first', 45, 1), ('second', 90, 0), ('bench', 0, None)]:
                db.save_profile_scores(fixture, {'keeper': {
                    'appeared': minutes > 0, 'minutes': minutes, 'total_points': 0,
                    'goals_conceded_on_pitch': conceded,
                }})
            for match, number, kickoff, home, away, saves in [
                (11, 1, 100, 1, 2, 4), (12, 1, 100, 3, 4, 99),
                (21, 2, 90000, 2, 1, 0), (31, 3, 180000, 1, 2, 3),
            ]:
                db.discover_statistics_matches(season_id, [{
                    'id': match, 'roundInfo': {'round': number}, 'startTimestamp': kickoff,
                    'homeTeam': {'id': home}, 'awayTeam': {'id': away},
                }], 0)
                db.save_player_match_statistics(season_id, match, {7: {'saves': saves}})
            args = (season, season_id, 'keeper', 7, {'myclub'}, {})
            chart = db.player_round_chart(*args, include_conceded=True, save_team_ids={'myclub': 1, 'other': 2})
            self.assertEqual([row['saves'] for row in chart], [4, 0, None])
            self.assertEqual([row['goals_conceded_on_pitch'] for row in chart], [1, 0, None])
            self.assertNotIn('saves', db.player_round_chart(*args, include_conceded=True)[0])

    def test_defender_chart_displays_verified_on_pitch_concessions(self):
        with TemporaryDirectory() as directory:
            db = Database(Path(directory) / 'test.sqlite3')
            season = '2026/2027'
            db.update_transfer_windows(season, [], 0, fixtures=[
                ('home', season, 1, 100, 'My Club', 'Other', 'FINISHED', 4, 2),
                ('away', season, 2, 200, 'Other', 'My Club', 'FINISHED', 0, 3),
                ('bench', season, 3, 300, 'My Club', 'Other', 'FINISHED', 0, 5),
                ('unknown', season, 4, 400, 'My Club', 'Other', 'FINISHED', 0, None),
            ])
            for fixture in ('home', 'away', 'bench', 'unknown'):
                detail = {'appeared': fixture != 'bench', 'minutes': 0 if fixture == 'bench' else 45, 'total_points': 0}
                if fixture in ('home', 'away'):
                    detail['goals_conceded_on_pitch'] = int(fixture == 'home')
                db.save_profile_scores(fixture, {'player': detail})
            args = (season, 96740, 'player', None, {'myclub'}, {})
            chart = db.player_round_chart(*args, include_conceded=True)
            self.assertEqual([row['goals_conceded_on_pitch'] for row in chart], [1, 0, None, None])
            self.assertNotIn('goals_conceded_on_pitch', db.player_round_chart(*args)[0])

    def test_next_round_reconciles_alias_but_preserves_real_roster_conflict(self):
        with TemporaryDirectory() as directory:
            db = Database(Path(directory) / 'test.sqlite3')
            season = '2026/2027'
            db.update_transfer_windows(season, [], 0, fixtures=[
                ('next', season, 16, 1000, 'My Club', 'Other', 'FINISHED', 0, 0),
                ('parallel', season, 16, 1000, 'Third Club', 'Fourth Club', 'FINISHED', 0, 0),
            ])
            db.create_user('tester', b'salt', b'hash')
            user_id = db.find_user('tester')[0]
            db.save_team(user_id, ['canonical2', 'parallel-player'] + [f'p{i}' for i in range(9)], 'canonical2')
            db.lock_round(season, 16)
            db.record_fixture('parallel', season, 16, {'parallel-player': 3})
            goal, sports = {}, {'confirmed': True}
            for side, offset in (('home', 0), ('away', 100)):
                goal[side] = {'startingLineups': [
                    {'playerId': f'goal{offset+n}', 'lineupNumber': str(n), 'lineupPlayer': f'Player {offset+n}'}
                    for n in range(1, 12)], 'substitutes': []}
                sports[side] = {'players': [
                    {'player': {'id': offset+n, 'name': f'Player {offset+n}'}, 'shirtNumber': n, 'substitute': False}
                    for n in range(1, 12)]}
            sports['home']['players'][1]['player']['name'] = 'Different player'
            db.record_catalog_lineup(season, 'next', 'FINISHED', goal, [], {})
            db.save_sports_fixture_fallback('next', 54321, sports, [])
            initial = {key: {'source': 'SportsAPIPro', 'role': 'starter', 'minutes': 90, 'total_points': 2}
                       for key in ('canonical1', 'canonical2')}
            db.record_fixture('next', season, 16, {key: 2 for key in initial}, initial)
            self.assertEqual(db.round_score(user_id, season, 16)['total_points'], 7)
            accepted = db.player_round_chart(season, 96740, 'canonical1', 1, {'myclub'}, {})[0]
            rejected = db.player_round_chart(season, 96740, 'canonical2', 2, {'myclub'}, {})[0]
            self.assertEqual((accepted['minutes'], accepted['points']), (90, 2))
            self.assertEqual((rejected['games'][0]['role'], rejected['points']), ('conflict', None))
            db.queue_score_verification('canonical2', ['next'], 100)
            reopened = Database(db.path)
            self.assertEqual(reopened.next_score_verification(season, 100), ('next', 'league', ['canonical2']))
            reopened.queue_score_verification('canonical2', ['next'], 101)
            self.assertIsNone(reopened.next_score_verification(season, 101))
            self.assertEqual(reopened.due_score_reviews(season, 9999999999), [])
            api, fallback = Mock(), Mock()
            fallback.mapping = {'players': [{'goal_player_id': 'canonical2', 'sports_player_id': 2, 'status': 'verified'}]}
            details = {'id': 'next', 'leagueId': 'league', 'leagueYear': season, 'matchStatus': 'FINISHED', 'matchRound': 16}
            row = {'role': 'starter', 'minutes': 90, 'total_points': 5, 'goals': 1}
            api.fixture_lineups.return_value = {'data': goal}
            api.fixture_scoring_data.return_value = details, {'goal2': row}
            fallback.fixture_scoring_data.return_value = details, {'canonical2': row}
            with self.assertRaisesRegex(ValueError, 'awaits verification'):
                review_fixture(reopened, api, 'next', 'league', season, 'league', fallback, pending_players=['canonical2'])
            self.assertIsNone(reopened.player_round_chart(season, 96740, 'canonical2', 2, {'myclub'}, {})[0]['points'])
            self.assertEqual(reopened.round_score(user_id, season, 16)['total_points'], 7)
            self.assertEqual(reopened.fixture_score_history('next'), [])
            self.assertEqual(reopened.next_score_verification(season, 3700), ('next', 'league', ['canonical2']))
            sports['home']['players'][1]['player']['name'] = 'Player 2'
            sports['away']['players'][-1]['player']['id'] = 2
            reopened.save_sports_fixture_fallback('next', 54321, sports, [])
            with self.assertRaisesRegex(ValueError, 'awaits verification'):
                review_fixture(reopened, api, 'next', 'league', season, 'league', fallback, pending_players=['canonical2'])
            sports['away']['players'][-1]['player']['id'] = 111
            reopened.save_sports_fixture_fallback('next', 54321, sports, [])
            for _ in range(2):
                review_fixture(reopened, api, 'next', 'league', season, 'league', fallback, pending_players=['canonical2'])
            updated = reopened.player_round_chart(season, 96740, 'canonical2', 2, {'myclub'}, {})[0]
            self.assertEqual((updated['minutes'], updated['points']), (90, 5))
            self.assertIsNone(reopened.next_score_verification(season, 9999999999))
            self.assertEqual(len(reopened.fixture_score_history('next')), 1)
            final = reopened.round_score(user_id, season, 16)
            self.assertEqual((final['matches_imported'], final['total_points']), (2, 13))
            self.assertEqual(reopened.fixture_score_history('parallel'), [])

    def test_round_chart_distinguishes_negative_zero_and_missing(self):
        with TemporaryDirectory() as directory:
            db = Database(Path(directory) / "test.sqlite3")
            season = "2026/2027"
            db.update_transfer_windows(season, [], 0, fixtures=[
                (f"game{number}", season, number, number * 100, "My Club", "Opponent", "FINISHED", 0, 0)
                for number in (1, 2, 3, 4)
            ])
            db.save_profile_scores("game1", {"player": {"appeared": True, "role": "starter", "minutes": 40, "total_points": -5, "red_cards": 1}})
            db.save_profile_scores("game2", {"player": {"appeared": False, "minutes": 0, "total_points": 0}})
            db.discover_statistics_matches(96740, [{"id": 456, "roundInfo": {"round": 4}, "startTimestamp": 400}], 400)
            db.save_player_match_statistics(96740, 456, {12: {"minutesPlayed": 77}})
            chart = db.player_round_chart(season, 96740, "player", 12, {"myclub"}, {},
                                          {"goal_rosters": {"game3": ["another-player"]}})
            self.assertEqual([(row["points"], row["minutes"]) for row in chart], [(-5, 40), (None, None), (None, None), (None, None)])
            self.assertEqual(chart[0]["games"][0]["red_cards"], 1)
            self.assertEqual(chart[1]["games"][0]["role"], "bench")
            self.assertEqual(chart[2]["games"][0]["role"], "absent")
            self.assertEqual(chart[3]["games"][0]["role"], "missing")
            db.save_goal_historical_match_statistics(96740, 456, "game4", {})
            linked = db.player_round_chart(season, 96740, "player", 12, {"myclub"}, {})
            self.assertEqual(linked[-1]["games"][0]["fixture_id"], "game4")
            self.assertEqual(linked[-1]["minutes"], 77)
            self.assertIsNone(linked[-1]["points"])
            db.queue_score_verification("player", ["game4"], 0)
            official = {"game4": {"player": {"role": "starter", "minutes": 78, "total_points": 1}}}
            corrected = db.player_round_chart(season, 96740, "player", 12, {"myclub"}, {},
                                             {"official_scores": official, "goal_rosters": {"game4": []}})
            self.assertEqual((corrected[-1]["points"], corrected[-1]["minutes"]), (1, 78))
            db.clear_official_score_verifications(official)
            self.assertIsNone(db.next_score_verification(season, 400))

    def test_bench_only_transitions_after_first_appearance(self):
        with TemporaryDirectory() as directory:
            db = Database(Path(directory) / "test.sqlite3")
            before = read_player_profile(db, "2026/2027", 96740, "goal123", 123, "MID", True)
            self.assertEqual(before["status"], "bench_only")
            self.assertEqual(before["statistics"], {})
            db.save_player_match_statistics(96740, 1, {123: {"minutesPlayed": 26, "rating": 6.5}})
            after = read_player_profile(db, "2026/2027", 96740, "goal123", 123, "MID", True)
            self.assertEqual(after["statistics"]["appearances"], 1)
            self.assertNotEqual(after["status"], "bench_only")

    def test_missing_match_uses_verified_external_fields_without_rating(self):
        with TemporaryDirectory() as directory:
            db = Database(Path(directory) / "test.sqlite3")
            db.save_player_match_statistics(96740, 16364252, {965235: {"source": "GOAL API", "minutesPlayed": 90}})
            profile = read_player_profile(db, "2026/2027", 96740, "goal123", 965235, "DEF")
            self.assertEqual(profile["statistics"]["keyPasses"], 1)
            self.assertNotIn("rating", profile["statistics"])
            db.save_player_match_statistics(96740, 16364252, {965235: {"keyPass": 2, "minutesPlayed": 90, "rating": 7.2}})
            profile = read_player_profile(db, "2026/2027", 96740, "goal123", 965235, "DEF")
            self.assertEqual(profile["statistics"]["keyPasses"], 2)
            self.assertEqual(profile["statistics"]["rating"], 7.2)

    def test_sparse_key_passes_and_clean_sheets(self):
        matches = [
            {"statistics": {"minutesPlayed": 90, "totalPass": 15, "accuratePass": 10, "keyPass": 2, "goalsConceded": 0, "rating": 8}},
            {"statistics": {"minutesPlayed": 70, "totalPass": 20, "accuratePass": 15, "goalsConceded": 0, "rating": 6}},
            {"statistics": {"minutesPlayed": 45, "totalPass": 5, "accuratePass": 4, "goalsConceded": 0}},
        ]
        stats = summarize_matches(matches)
        self.assertEqual(stats["keyPasses"], 2)
        self.assertEqual(stats["cleanSheet"], 2)
        self.assertEqual(stats["rating"], 7)
        matches.append({"statistics": {"source": "GOAL API", "minutesPlayed": 90}})
        self.assertNotIn("keyPasses", summarize_matches(matches))
        self.assertNotIn("cleanSheet", summarize_matches(matches))
        coverage = {}
        stats = summarize_matches(matches, coverage)
        self.assertEqual(stats["minutesPlayed"], 295)
        self.assertEqual(stats["totalPasses"], 40)
        self.assertEqual(coverage["totalPasses"], 3)
        self.assertEqual(coverage["rating"], 2)
        self.assertNotIn("minutesPlayed", coverage)

    def test_cards_exclude_staff_rescinded_and_duplicate_incidents(self):
        yellow = {"incidentType": "card", "incidentClass": "yellow", "id": 1, "player": {"id": 12}}
        incidents = [
            yellow, yellow,
            {"incidentType": "card", "incidentClass": "yellowRed", "id": 2, "player": {"id": 12}},
            {"incidentType": "card", "incidentClass": "yellow", "id": 3, "manager": {"id": 8}},
            {"incidentType": "card", "incidentClass": "red", "id": 4, "player": {"id": 13}, "rescinded": True},
            {"incidentType": "period", "text": "FT"},
        ]
        self.assertEqual(sports_discipline(incidents), {"sports:12": [1, 1]})
        with self.assertRaises(ValueError):
            sports_discipline(incidents[:-1])
