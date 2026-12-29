import unittest
from collections import Counter

from client import read_players
from fantasy_team import FantasyTeam
from squad_screen import FORMATIONS, SquadDraft


class SquadDraftTests(unittest.TestCase):
    def test_random_lineups_match_formation_budget_and_club_limits(self):
        draft = SquadDraft(read_players())
        validator = FantasyTeam()
        for formation in FORMATIONS:
            with self.subTest(formation=formation):
                draft.load(None)
                draft.change_formation(formation)
                draft.generate_random()
                cost = validator.validate(draft.player_ids, draft.captain_id)
                self.assertGreaterEqual(cost, 105)
                self.assertEqual(Counter(draft.players[key]["position"] for key in draft.player_ids),
                                 draft.limits())

    def test_random_lineup_failure_preserves_current_draft(self):
        draft = SquadDraft(read_players())
        draft.generate_random()
        before = (list(draft.player_ids), draft.captain_id)
        draft.budget_units = 1049
        with self.assertRaises(ValueError):
            draft.generate_random()
        self.assertEqual((draft.player_ids, draft.captain_id), before)

    def test_random_fill_keeps_existing_players_and_captain(self):
        draft = SquadDraft(read_players())
        draft.change_formation("3-4-3")
        keeper = next(key for key, player in draft.players.items() if player["position"] == "GK")
        defender = next(key for key, player in draft.players.items() if player["position"] == "DEF")
        draft.add(keeper)
        draft.add(defender)
        draft.set_captain(defender)
        draft.generate_random()
        self.assertEqual(draft.player_ids[:2], [keeper, defender])
        self.assertEqual(draft.captain_id, defender)
        self.assertGreaterEqual(FantasyTeam().validate(draft.player_ids, draft.captain_id), 105)
        self.assertEqual(Counter(draft.players[key]["position"] for key in draft.player_ids), draft.limits())
        with self.assertRaisesRegex(ValueError, "כל העמדות"):
            draft.generate_random()

    def test_selection_formation_captain_and_loading(self):
        draft = SquadDraft(read_players())
        clubs = Counter()
        remaining = draft.limits()
        for player in draft.players.values():
            position, club = player["position"], player["club_id"]
            if remaining[position] and clubs[club] < 2:
                draft.add(player["player_id"])
                remaining[position] -= 1
                clubs[club] += 1
        self.assertEqual(len(draft.player_ids), 11)
        expected_remaining = 120 - sum(draft.players[player]["price_millions"] for player in draft.player_ids)
        self.assertEqual(draft.remaining, expected_remaining)
        captain = draft.player_ids[0]
        draft.set_captain(captain)
        with self.assertRaises(ValueError):
            draft.add(captain)
        with self.assertRaises(ValueError):
            draft.change_formation("3-5-2")
        saved = {"player_ids": list(draft.player_ids), "captain_id": captain}
        draft.remove(captain)
        self.assertIsNone(draft.captain_id)
        self.assertEqual(draft.remaining, expected_remaining + draft.players[captain]["price_millions"])
        draft.load(saved)
        self.assertEqual(draft.player_ids, saved["player_ids"])
        self.assertEqual(draft.captain_id, captain)
        self.assertEqual(draft.formation, "4-4-2")

    def test_club_and_budget_constraints(self):
        players = [
            {"player_id": str(i), "position": "DEF" if i < 3 else "MID",
             "club_id": "club" if i < 3 else f"club{i}", "price_millions": 20}
            for i in range(8)
        ]
        draft = SquadDraft(players)
        draft.add("0")
        draft.add("1")
        with self.assertRaises(ValueError):
            draft.add("2")
        for key in ("3", "4", "5", "6"):
            draft.add(key)
        self.assertEqual(draft.remaining, 0)
        with self.assertRaises(ValueError):
            draft.add("7")

    def test_replacement_uses_sale_price_and_is_atomic(self):
        players = [
            {"player_id": "old", "position": "GK", "club_id": "a", "price_millions": 20},
            {"player_id": "new", "position": "GK", "club_id": "b", "price_millions": 18},
            {"player_id": "wrong", "position": "DEF", "club_id": "c", "price_millions": 5},
        ] + [
            {"player_id": str(i), "position": "MID" if i < 4 else "DEF", "club_id": str(i), "price_millions": 20}
            for i in range(5)
        ]
        draft = SquadDraft(players)
        draft.add("old")
        for i in range(5):
            draft.add(str(i))
        draft.set_captain("old")
        self.assertEqual(draft.remaining, 0)
        self.assertEqual(draft.available_budget("old"), 20)
        with self.assertRaises(ValueError):
            draft.replace("old", "wrong")
        self.assertIn("old", draft.player_ids)
        self.assertEqual(draft.captain_id, "old")
        draft.replace("old", "new")
        self.assertNotIn("old", draft.player_ids)
        self.assertIn("new", draft.player_ids)
        self.assertEqual(draft.remaining, 2)
        self.assertIsNone(draft.captain_id)
