import unittest
from collections import Counter

from client import read_players
from squad_screen import SquadDraft


class SquadDraftTests(unittest.TestCase):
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
        self.assertEqual(draft.remaining, 6)
        captain = draft.player_ids[0]
        draft.set_captain(captain)
        with self.assertRaises(ValueError):
            draft.add(captain)
        with self.assertRaises(ValueError):
            draft.change_formation("3-5-2")
        saved = {"player_ids": list(draft.player_ids), "captain_id": captain}
        draft.remove(captain)
        self.assertIsNone(draft.captain_id)
        self.assertGreater(draft.remaining, 6)
        draft.load(saved)
        self.assertEqual(draft.player_ids, saved["player_ids"])
        self.assertEqual(draft.captain_id, captain)
        self.assertEqual(draft.formation, "4-4-2")

    def test_club_and_budget_constraints(self):
        players = [
            {"player_id": str(i), "position": "DEF" if i < 3 else "MID",
             "club_id": "club" if i < 3 else f"club{i}", "price_millions": 20}
            for i in range(7)
        ]
        draft = SquadDraft(players)
        draft.add("0")
        draft.add("1")
        with self.assertRaises(ValueError):
            draft.add("2")
        for key in ("3", "4", "5"):
            draft.add(key)
        self.assertEqual(draft.remaining, 0)
        with self.assertRaises(ValueError):
            draft.add("6")
