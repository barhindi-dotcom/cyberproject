"""Interactive formation editor for the Fantasy XI desktop client."""

import re
import tkinter as tk
from collections import Counter
from pathlib import Path
from random import choice, sample
from time import time

import customtkinter as ctk

from hebrew_ui import Button, CheckBox, Entry, Label, OptionMenu
from PIL import Image, ImageTk

from client import player_club, player_name, read_players
from fantasy_team import FantasyTeam
from recommendation_display import recommendation_text
from team_statistics_screen import TeamStatisticsPanel


FORMATIONS = ("3-4-3", "3-5-2", "4-3-3", "4-4-2", "4-5-1", "5-3-2", "5-4-1")
POSITIONS = ("GK", "DEF", "MID", "FWD")
CLUB_SEARCH_WORDS = {"תא": "תל אביב", "פת": "פתח תקווה", "בש": "באר שבע", "תקוה": "תקווה"}


def search_text(value):
    value = re.sub(r"""['"׳״‘’“”]""", "", value.casefold())
    return " ".join(CLUB_SEARCH_WORDS.get(word, word) for word in re.findall(r"[^\W_]+", value))


class SquadDraft:
    """Keep the unsaved selection and its formation in the client."""

    RANDOM_MINIMUM_UNITS = 1050

    def __init__(self, players):
        self.players = {player["player_id"]: dict(player) for player in players}
        self.market_statistics = {}
        self.recommendations = {}
        self.base_prices = {key: round(row["price_millions"] * 10) for key, row in self.players.items()}
        self.budget_units = FantasyTeam.BUDGET_MILLIONS * 10
        self.formation = "4-4-2"
        self.player_ids = []
        self.captain_id = None

    @property
    def remaining(self):
        return (self.budget_units - sum(round(self.players[player_id]["price_millions"] * 10)
                                        for player_id in self.player_ids)) / 10

    def apply_market(self, market):
        self.budget_units = market["team_value_units"]
        if "market_statistics" in market:
            self.market_statistics = market["market_statistics"]
        if "recommendations" in market:
            self.recommendations = market["recommendations"]
        for row in market.get("catalog_updates", []):
            key = row["player_id"]
            self.players[key] = dict(row)
            self.base_prices[key] = round(row["price_millions"] * 10)
        for key, player in self.players.items():
            units = market["price_units"].get(key, self.base_prices[key])
            player["price_millions"] = units / 10

    def limits(self, formation=None):
        defenders, midfielders, forwards = map(int, (formation or self.formation).split("-"))
        return dict(zip(POSITIONS, (1, defenders, midfielders, forwards)))

    def change_formation(self, formation):
        if formation not in FORMATIONS:
            raise ValueError("מערך לא חוקי")
        counts = Counter(self.players[player]["position"] for player in self.player_ids)
        if any(counts[position] > limit for position, limit in self.limits(formation).items()):
            raise ValueError("יש להסיר שחקנים לפני שינוי המערך")
        self.formation = formation

    def available_budget(self, outgoing=None):
        return round(self.remaining + (self.players[outgoing]["price_millions"] if outgoing else 0), 1)

    def validate_selection(self, player_id, outgoing=None):
        player = self.players[player_id]
        if player_id in self.player_ids:
            raise ValueError("השחקן כבר בהרכב")
        if outgoing is not None:
            if outgoing not in self.player_ids or self.players[outgoing]["position"] != player["position"]:
                raise ValueError("יש לבחור שחקן באותה עמדה")
        chosen = [self.players[key] for key in self.player_ids if key != outgoing]
        if sum(row["position"] == player["position"] for row in chosen) >= self.limits()[player["position"]]:
            raise ValueError("אין מקום פנוי בעמדה הזו במערך")
        if sum(row["club_id"] == player["club_id"] for row in chosen) >= FantasyTeam.MAX_PLAYERS_PER_CLUB:
            raise ValueError("מותר לבחור עד שני שחקנים מאותו מועדון")
        if player["price_millions"] > self.available_budget(outgoing):
            raise ValueError("אין מספיק תקציב")

    def add(self, player_id):
        self.validate_selection(player_id)
        self.player_ids.append(player_id)

    def replace(self, outgoing, incoming):
        self.validate_selection(incoming, outgoing)
        self.player_ids[self.player_ids.index(outgoing)] = incoming
        if self.captain_id == outgoing:
            self.captain_id = None

    def remove(self, player_id):
        self.player_ids.remove(player_id)
        if self.captain_id == player_id:
            self.captain_id = None

    def set_captain(self, player_id):
        if player_id not in self.player_ids:
            raise ValueError("יש לבחור קפטן מההרכב")
        self.captain_id = player_id

    def generate_random(self):
        selected = set(self.player_ids)
        current = [self.players[key] for key in self.player_ids]
        position_counts = Counter(player["position"] for player in current)
        club_counts = Counter(player["club_id"] for player in current)
        missing = {position: count - position_counts[position] for position, count in self.limits().items()}
        if not any(missing.values()):
            raise ValueError("כל העמדות במערך כבר מלאות")
        current_cost = sum(round(player["price_millions"] * 10) for player in current)
        pools = {position: [] for position in missing}
        for key, player in self.players.items():
            units = round(player["price_millions"] * 10)
            if (key not in selected and units <= self.budget_units - current_cost
                    and club_counts[player["club_id"]] < FantasyTeam.MAX_PLAYERS_PER_CLUB):
                pools[player["position"]].append((key, player["club_id"], units))
        if self.budget_units < self.RANDOM_MINIMUM_UNITS:
            raise ValueError("נדרש תקציב של לפחות 105 מיליון ליצירת הרכב אקראי")
        if any(len(pools[position]) < count for position, count in missing.items()):
            raise ValueError("אין מספיק שחקנים זמינים למערך שנבחר")
        for _ in range(5000):
            squad = [row for position, count in missing.items() for row in sample(pools[position], count)]
            cost = current_cost + sum(units for _, _, units in squad)
            if not self.RANDOM_MINIMUM_UNITS <= cost <= self.budget_units:
                continue
            if max((club_counts + Counter(club for _, club, _ in squad)).values()) > FantasyTeam.MAX_PLAYERS_PER_CLUB:
                continue
            self.player_ids.extend(key for key, _, _ in squad)
            if self.captain_id is None:
                self.captain_id = choice(self.player_ids)
            return
        raise ValueError("לא נמצא הרכב אקראי מתאים למערך ולתקציב")

    def load(self, team):
        if team is None:
            self.player_ids = []
            self.captain_id = None
            self.formation = "4-4-2"
            return
        ids = team["player_ids"]
        if any(player_id not in self.players for player_id in ids):
            raise ValueError("ההרכב השמור כולל שחקנים שאינם במאגר הנוכחי")
        counts = Counter(self.players[player]["position"] for player in ids)
        formation = "-".join(str(counts[position]) for position in ("DEF", "MID", "FWD"))
        if formation not in FORMATIONS or counts["GK"] != 1 or len(set(ids)) != 11:
            raise ValueError("לא ניתן להציג את המערך השמור")
        self.player_ids = list(ids)
        self.captain_id = team["captain_id"] if team["captain_id"] in ids else None
        self.formation = formation


class TransferMarket(ctk.CTkToplevel):
    PAGE_SIZE = 12
    ALL_CLUBS = "כל הקבוצות"
    SORT_BY_NAME = "מיון לפי שם"
    SORT_LOW_TO_HIGH = "מחיר מהזול ליקר"
    SORT_HIGH_TO_LOW = "מחיר מהיקר לזול"
    SORT_POINTS = "נקודות מהגבוה לנמוך"
    SORT_OWNERSHIP_HIGH = "אחוז בחירה מהגבוה לנמוך"
    SORT_OWNERSHIP_LOW = "אחוז בחירה מהנמוך לגבוה"
    SORT_AI_HIGH = "דירוג AI מהגבוה לנמוך"
    SORT_AI_LOW = "דירוג AI מהנמוך לגבוה"
    ALL_AI_SCORES = "כל דירוגי ה־AI"
    AI_MINIMUMS = {f"דירוג AI לפחות {score}/10": score for score in range(1, 11)}

    def __init__(self, screen, position, outgoing=None):
        super().__init__(screen)
        self.screen = screen
        self.position = position
        self.outgoing = outgoing
        self.page = 0
        self.title("שוק העברות")
        self.geometry("690x510")
        self.minsize(550, 460)
        self.configure(fg_color=screen.INK)
        self.transient(screen.winfo_toplevel())
        self.protocol("WM_DELETE_WINDOW", screen._close_dialog)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        header = ctk.CTkFrame(self, fg_color=screen.PANEL, corner_radius=3)
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=12)
        mode = "החלפת שחקן" if outgoing else "בחירת שחקן"
        screen._label(header, f"{mode} · {position}", 24, screen.WHITE, True).pack(
            side="right", padx=14, pady=12
        )
        self.budget_label = screen._label(header, f"{screen.draft.available_budget(outgoing)}M", 26, screen.ACID, True)
        self.budget_label.pack(side="left", padx=(14, 4))
        screen._label(header, "כסף זמין", 14, screen.MUTED, True).pack(side="left")
        details = ctk.CTkFrame(self, fg_color="transparent")
        details.grid(row=1, column=0, sticky="ew", padx=20)
        if outgoing:
            player = screen.draft.players[outgoing]
            screen._label(details, f"מכירה: {player_name(player)}", 15, screen.MUTED, True).pack(side="right")
            self.sale_label = screen._label(details, f"+{player['price_millions']}M", 15, screen.ACID, True)
            self.sale_label.pack(side="left")
            screen._label(details, "זיכוי מכירה", 13, screen.MUTED).pack(side="left", padx=6)
        else:
            screen._label(details, "בחר שחקן בעמדה זו מתוך המאגר", 15, screen.MUTED, True).pack(side="right")
        filters = ctk.CTkFrame(self, fg_color="transparent")
        filters.grid(row=2, column=0, sticky="ew", padx=16, pady=10)
        filters.grid_columnconfigure(1, weight=1)
        self.club_ids = {player_club(player): player["club_id"] for player in screen.draft.players.values()}
        self.club_filter = OptionMenu(
            filters, values=[self.ALL_CLUBS, *sorted(self.club_ids, key=str.casefold)],
            width=180, height=40, fg_color=screen.PANEL, button_color=screen.LINE,
            command=lambda _: self._reset(),
        )
        self.club_filter.set(self.ALL_CLUBS)
        self.club_filter.grid(row=0, column=0, padx=(0, 8))
        self.search = Entry(
            filters, placeholder_text="חיפוש לפי שם שחקן או קבוצה", height=40,
            fg_color=screen.PANEL, border_color=screen.LINE, justify="right",
        )
        self.search.grid(row=0, column=1, sticky="ew")
        self.search.bind("<KeyRelease>", lambda _: self._reset())
        self.sort_order = OptionMenu(
            filters, values=[self.SORT_BY_NAME, self.SORT_LOW_TO_HIGH, self.SORT_HIGH_TO_LOW,
                             self.SORT_POINTS, self.SORT_OWNERSHIP_HIGH, self.SORT_OWNERSHIP_LOW,
                             self.SORT_AI_HIGH, self.SORT_AI_LOW],
            width=205, height=34, fg_color=screen.PANEL, button_color=screen.LINE,
            command=lambda _: self._reset(),
        )
        self.sort_order.set(self.SORT_BY_NAME)
        self.sort_order.grid(row=1, column=0, padx=(0, 8), pady=(8, 0))
        self.affordable_only = CheckBox(
            filters, text="רק שחקנים בתקציב הזמין", command=self._reset,
        )
        self.affordable_only.grid(row=1, column=1, sticky="e", pady=(8, 0))
        self.ai_filter = OptionMenu(
            filters, values=[self.ALL_AI_SCORES, *self.AI_MINIMUMS], width=205, height=34,
            fg_color=screen.PANEL, button_color=screen.LINE, command=lambda _: self._reset(),
        )
        self.ai_filter.set(self.ALL_AI_SCORES)
        self.ai_filter.grid(row=2, column=0, padx=(0, 8), pady=(8, 0))
        self.rows = ctk.CTkScrollableFrame(self, fg_color=screen.PANEL, corner_radius=3)
        self.rows.grid(row=3, column=0, sticky="nsew", padx=16)
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=4, column=0, sticky="ew", padx=16, pady=10)
        self.previous = Button(footer, text="‹", width=38, fg_color=screen.LINE,
                                      command=lambda: self._change_page(-1))
        self.previous.pack(side="left", padx=4)
        self.next = Button(footer, text="›", width=38, fg_color=screen.LINE,
                                  command=lambda: self._change_page(1))
        self.next.pack(side="left", padx=4)
        self.page_label = screen._label(footer, "", 13, screen.MUTED)
        self.page_label.pack(side="left", padx=10)
        Button(footer, text="ביטול", command=screen._close_dialog,
                      fg_color=screen.LINE, width=90).pack(side="right")
        self._render()

    def matching_players(self):
        query = search_text(self.search.get())
        club_id = self.club_ids.get(self.club_filter.get())
        draft = self.screen.draft
        budget = draft.available_budget(self.outgoing) if self.affordable_only.get() else None
        order = self.sort_order.get()
        minimum_score = TransferMarket.AI_MINIMUMS.get(self.ai_filter.get())

        def sort_key(player):
            name = player_name(player).casefold()
            if order in (TransferMarket.SORT_AI_HIGH, TransferMarket.SORT_AI_LOW):
                recommendation = draft.recommendations.get(player["player_id"])
                if recommendation is None:
                    return float("inf"), name
                score = recommendation["score"]
                return (-score if order == TransferMarket.SORT_AI_HIGH else score), name
            points, ownership = draft.market_statistics.get(player["player_id"], (0, 0))
            metric = {
                TransferMarket.SORT_LOW_TO_HIGH: player["price_millions"],
                TransferMarket.SORT_HIGH_TO_LOW: -player["price_millions"],
                TransferMarket.SORT_POINTS: -points,
                TransferMarket.SORT_OWNERSHIP_HIGH: -ownership,
                TransferMarket.SORT_OWNERSHIP_LOW: ownership,
            }.get(order, 0)
            return metric, name

        return sorted(
            (player for player in draft.players.values()
             if player["position"] == self.position and player["player_id"] != self.outgoing
             and (club_id is None or player["club_id"] == club_id)
             and (budget is None or player["price_millions"] <= budget)
             and (minimum_score is None or draft.recommendations.get(player["player_id"], {}).get("score", 0) >= minimum_score)
             and any(query in search_text(value) for value in
                     (player_name(player), player_club(player), player["name"], player["club"]))),
            key=sort_key,
        )

    def _reset(self):
        self.page = 0
        self._render()

    def _change_page(self, delta):
        self.page += delta
        self._render()

    def _render(self):
        screen = self.screen
        self.budget_label.configure(text=f"{screen.draft.available_budget(self.outgoing)}M")
        if self.outgoing:
            self.sale_label.configure(text=f"+{screen.draft.players[self.outgoing]['price_millions']}M")
        players = self.matching_players()
        pages = max(1, (len(players) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        self.page = max(0, min(self.page, pages - 1))
        self.page_label.configure(text=f"{self.page + 1}/{pages}  ·  {len(players)}")
        self.previous.configure(state="normal" if self.page else "disabled")
        self.next.configure(state="normal" if self.page + 1 < pages else "disabled")
        for child in self.rows.winfo_children():
            child.destroy()
        self.buttons = {}
        for player in players[self.page*self.PAGE_SIZE:(self.page+1)*self.PAGE_SIZE]:
            key = player["player_id"]
            row = ctk.CTkFrame(self.rows, fg_color=screen.INK, corner_radius=3)
            row.pack(fill="x", pady=3)
            reason = None
            try:
                screen.draft.validate_selection(key, self.outgoing)
            except ValueError as error:
                reason = str(error)
            button = Button(
                row, text="בחר" if reason is None else "לא זמין", width=80, height=34,
                fg_color=screen.LINE if reason else screen.ACID, hover_color="#C9DA30",
                text_color=screen.MUTED if reason else screen.INK,
                state="disabled" if reason else "normal",
                command=lambda pid=key: screen._apply_transfer(pid, self.outgoing),
            )
            button.pack(side="left", padx=10, pady=7)
            self.buttons[key] = button
            screen._label(row, f"{player['price_millions']}M", 17, screen.ACID, True).pack(side="left")
            stats = screen.draft.market_statistics.get(key)
            points = "—" if stats is None else str(stats[0])
            ownership = "—" if stats is None else f"{stats[1]:.1f}".rstrip("0").rstrip(".") + "%"
            metrics = ctk.CTkFrame(row, fg_color="transparent")
            metrics.pack(side="left", padx=12)
            screen._label(metrics, f"{points} נק׳ עונה", 13, screen.WHITE).pack(anchor="e")
            screen._label(metrics, f"נבחר ב־{ownership}", 12, screen.MUTED).pack(anchor="e")
            details = ctk.CTkFrame(row, fg_color="transparent")
            details.pack(side="right", fill="x", expand=True, padx=10, pady=3)
            Button(details, text=player_name(player), command=lambda row=player: screen.open_profile(row, (), self),
                          height=25, anchor="e", fg_color="transparent", hover_color=screen.LINE,
                          text_color=screen.WHITE, font=("Segoe UI", 16, "bold")).pack(anchor="e")
            screen._label(details, reason or player_club(player), 12, screen.MUTED).pack(anchor="e")
            record = screen.draft.recommendations.get(key)
            if record:
                Button(details, text=f"{record['score']}/10", anchor="e", height=24, width=54,
                       fg_color="transparent", hover_color=screen.LINE, text_color=screen.ACID,
                       command=lambda selected=player: screen.open_profile(
                           selected, (), self, show_calculation=True)).pack(anchor="e")
            recommendation = screen._label(details, recommendation_text(record, include_score=False),
                                           12, screen.ACID)
            recommendation.configure(wraplength=220, justify="right")
            recommendation.pack(anchor="e")
        if not players:
            screen._label(self.rows, "לא נמצא שחקן מתאים", 15, screen.MUTED).pack(pady=20)


class SquadScreen(ctk.CTkFrame):
    INK = "#101626"
    PANEL = "#152033"
    LINE = "#3C485A"
    ACID = "#DFEF45"
    WHITE = "#F7F2E4"
    MUTED = "#ADB9C9"
    CLUB_COLORS = {
        "Beitar Jerusalem": "#F0D12C", "Bnei Sakhnin": "#D63840",
        "Hapoel Be'er Sheva": "#D83B45", "Hapoel Haifa": "#CA3540",
        "Hapoel Jerusalem": "#BE3C42", "Hapoel Petah Tikva": "#3283DA",
        "Hapoel Ramat Gan": "#D94E4E", "Hapoel Tel Aviv": "#D33242",
        "Ironi Kiryat Shmona": "#62A9E7", "Ironi Tiberias": "#E9C841",
        "Maccabi Haifa": "#169455", "Maccabi Netanya": "#E9C43A",
        "Maccabi Petah Tikva": "#285FCA", "Maccabi Tel Aviv": "#F6D137",
    }

    def __init__(self, parent, username, go_home, load_team, save_team, logout, open_profile, open_leagues=None,
                 open_results=None, refresh_market=None, load_statistics=None, load_statistics_round=None):
        super().__init__(parent, fg_color=self.INK, corner_radius=0)
        self.draft = SquadDraft(read_players())
        self._save = save_team
        self._load = load_team
        self.open_profile = open_profile
        self.refresh_market = refresh_market
        self._load_statistics = load_statistics
        self._busy = False
        self._dialog = None
        self._round_points = {}
        self._round_points_timer = None
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._build_header(username, go_home, logout, open_leagues, open_results)

        body = ctk.CTkFrame(self, fg_color=self.INK, corner_radius=0)
        self._pitch_body = body
        body.grid(row=1, column=0, sticky="nsew", padx=14, pady=(8, 0))
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(0, weight=1)
        self._build_pitch(body)

        footer = ctk.CTkFrame(self, fg_color="#0B111E", corner_radius=0)
        self._pitch_footer = footer
        footer.grid(row=2, column=0, sticky="ew", padx=14, pady=(9, 12))
        self.save_button = Button(
            footer, text="שמירת הרכב", width=165, height=40, command=self._submit,
            fg_color=self.ACID, hover_color="#C9DA30", text_color=self.INK,
            font=("Segoe UI", 16, "bold"), corner_radius=3,
        )
        self.save_button.pack(side="left", padx=(8, 5), pady=7)
        self.load_button = Button(
            footer, text="ביטול שינויים", command=self._confirm_discard, width=125, height=40,
            fg_color=self.PANEL, hover_color=self.LINE, corner_radius=3,
        )
        self.load_button.pack(side="left", padx=5)
        self.random_button = Button(
            footer, text="מילוי עמדות אקראי", command=self._generate_random, width=148, height=40,
            fg_color=self.PANEL, hover_color=self.LINE, text_color=self.ACID, corner_radius=3,
        )
        self.random_button.place(relx=.5, rely=.5, anchor="center")
        self.statistics = TeamStatisticsPanel(self, self._show_pitch, load_statistics_round)
        self.status = self._label(footer, "לחץ על עמדה במגרש לבחירת שחקן", 13, self.MUTED)
        self.status.pack(side="right", padx=12)
        self._refresh()

    def _show_statistics(self):
        if self._busy:
            return
        self._pitch_body.grid_remove()
        self._pitch_footer.grid_remove()
        self.statistics.grid(row=1, column=0, sticky="nsew", padx=14, pady=(8, 12))
        self.statistics.loading()
        self._load_statistics()

    def _show_pitch(self):
        self.statistics.close_round()
        self.statistics.grid_remove()
        self._pitch_body.grid()
        self._pitch_footer.grid()

    def _label(self, parent, text, size=14, color=None, bold=False):
        return Label(parent, text=text, text_color=color or self.WHITE,
                            font=("Segoe UI", size, "bold" if bold else "normal"))

    def _build_header(self, username, go_home, logout, open_leagues, open_results):
        header = ctk.CTkFrame(self, fg_color="#0B111E", corner_radius=0)
        header.grid(row=0, column=0, sticky="ew")
        self._label(header, "FANTASY XI", 29, self.ACID, True).pack(side="right", padx=24, pady=14)
        self.home_button = Button(
            header, text="בית", command=go_home, width=70, height=36, corner_radius=2,
            fg_color="transparent", hover_color=self.PANEL, font=("Segoe UI", 17, "bold"),
        )
        self.home_button.pack(side="right", padx=8)
        active = self._label(header, "הרכב", 17, self.INK, True)
        active.configure(fg_color=self.ACID, width=76, height=36, corner_radius=2)
        active.pack(side="right", padx=8)
        for title in ("ליגות", "תוצאות"):
            if title == "תוצאות" and open_results is not None:
                Button(header, text=title, command=open_results, width=76, height=36,
                              fg_color="transparent", hover_color=self.PANEL, text_color=self.WHITE,
                              font=("Segoe UI", 17, "bold"), corner_radius=2).pack(side="right", padx=8)
            elif title == "ליגות" and open_leagues is not None:
                Button(header, text=title, command=open_leagues, width=76, height=36, fg_color="transparent", hover_color=self.PANEL, text_color=self.WHITE, font=("Segoe UI", 17, "bold"), corner_radius=2).pack(side="right", padx=8)
            else:
                self._label(header, title, 17, self.MUTED, True).pack(side="right", padx=10)
        self.logout_button = Button(
            header, text="התנתקות", command=logout, width=90, height=33,
            fg_color="transparent", border_width=1, border_color=self.LINE, corner_radius=3,
        )
        self.logout_button.pack(side="left", padx=(24, 8))
        self._label(header, username, 15, self.WHITE, True).pack(side="left", padx=12)

    def _build_pitch(self, parent):
        pitch = ctk.CTkFrame(parent, fg_color=self.PANEL, corner_radius=3)
        pitch.grid(row=0, column=0, sticky="nsew")
        pitch.grid_columnconfigure(0, weight=1)
        pitch.grid_rowconfigure(1, weight=1)
        stats = ctk.CTkFrame(pitch, fg_color=self.PANEL, corner_radius=0)
        stats.grid(row=0, column=0, sticky="ew", padx=10, pady=6)
        stats.grid_columnconfigure((0, 2), weight=1, uniform="pitch_controls")
        budget_controls = ctk.CTkFrame(stats, fg_color="transparent")
        budget_controls.grid(row=0, column=0, sticky="w")
        lineup_controls = ctk.CTkFrame(stats, fg_color="transparent")
        lineup_controls.grid(row=0, column=2, sticky="e")
        self._label(lineup_controls, "ניהול הרכב", 23, self.WHITE, True).pack(side="right", padx=(8, 12))
        if self._load_statistics is not None:
            self.statistics_button = Button(
                stats, text="סטטיסטיקות קבוצתיות", command=self._show_statistics,
                width=165, height=36, fg_color=self.LINE, hover_color=self.INK,
            )
            self.statistics_button.grid(row=0, column=1, padx=8)
        self.formation = OptionMenu(
            lineup_controls, values=list(FORMATIONS), command=self._formation_changed, width=93,
            fg_color=self.INK, button_color=self.LINE, button_hover_color=self.LINE,
        )
        self.formation.pack(side="right", padx=7)
        self.points_round = self._label(lineup_controls, "", 13, self.MUTED)
        self.points_round.pack(side="right", padx=7)
        self.formation.set(self.draft.formation)
        self.budget = self._label(budget_controls, "", 17, self.ACID, True)
        self.budget.pack(side="left", padx=(10, 3))
        self._label(budget_controls, "כסף בקופה", 15, self.MUTED, True).pack(side="left", padx=(0, 10))
        self.count = self._label(budget_controls, "", 15, self.WHITE, True)
        self.count.pack(side="left", padx=10)
        self.canvas = tk.Canvas(pitch, bg=self.INK, highlightthickness=0)
        self.canvas.grid(row=1, column=0, sticky="nsew")
        with Image.open(Path(__file__).with_name("assets") / "squad-pitch.png") as image:
            self._pitch_source = image.copy()
        self.canvas.bind("<Configure>", lambda _: self._draw_pitch())
        self._pitch_size = None
        self._label(pitch, "לחץ על עמדה לבחירת שחקן, או על שחקן להחלפה ובחירת קפטן", 13, self.MUTED).grid(
            row=2, column=0, sticky="e", padx=10, pady=4
        )

    def _draw_pitch(self):
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width < 10 or height < 10:
            return
        self.canvas.delete("all")
        pitch_width = min(width, int(height * 2.45))
        left = (width - pitch_width) / 2
        if self._pitch_size != (pitch_width, height):
            self._pitch_image = ImageTk.PhotoImage(self._pitch_source.resize((pitch_width, height), Image.Resampling.LANCZOS))
            self._pitch_size = (pitch_width, height)
        self.canvas.create_image(left, 0, anchor="nw", image=self._pitch_image)
        limits = self.draft.limits()
        for position, y_fraction, span in (("FWD", .20, .55), ("MID", .40, .69),
                                           ("DEF", .62, .82), ("GK", .83, .50)):
            selected = [key for key in self.draft.player_ids if self.draft.players[key]["position"] == position]
            count = limits[position]
            for index in range(count):
                fraction = .5 if count == 1 else .5 - span / 2 + span * index / (count - 1)
                key = selected[index] if index < len(selected) else None
                self._draw_slot(left + pitch_width * fraction, height * y_fraction, position, key, pitch_width, height, index)

    def _draw_slot(self, x, y, position, key, width, height, index):
        canvas = self.canvas
        tag = f"slot-{position}-{index}"
        size = max(15, min(34, height * .060, width * .044))
        if key is None:
            canvas.create_oval(x-size, y-size, x+size, y+size, fill="#153623", outline="#BDD768", width=2, tags=tag)
            canvas.create_text(x, y, text="+", fill=self.ACID, font=("Segoe UI", 18, "bold"), tags=tag)
            canvas.create_text(x, y+size+9, text=position, fill="white", font=("Segoe UI", 9, "bold"), tags=tag)
            canvas.tag_bind(tag, "<Button-1>", lambda event, pos=position: self._open_market(pos))
            return
        player = self.draft.players[key]
        color = self.CLUB_COLORS.get(player["club"], "#4169AA")
        points = [(-.5,-1),(-1.1,-.65),(-1.0,-.12),(-.64,-.25),(-.64,.85),
                  (.64,.85),(.64,-.25),(1.0,-.12),(1.1,-.65),(.5,-1),(.22,-.75),(-.22,-.75)]
        canvas.create_polygon(
            [coord for dx, dy in points for coord in (x+dx*size, y+dy*size)],
            fill=color, outline="#EFF5F2", width=2, tags=tag,
        )
        canvas.create_text(x, y-1, text=position, fill="#102027" if color.startswith("#F") or color.startswith("#E") else "white",
                           font=("Segoe UI", 9, "bold"), tags=tag)
        label_width = min(105, width * .16)
        display_name = player_name(player)
        name = display_name if len(display_name) <= 17 else display_name[:16] + "…"
        canvas.create_rectangle(x-label_width/2, y+size*.8, x+label_width/2, y+size*.8+19,
                                fill=self.INK, outline=self.LINE, tags=tag)
        canvas.create_text(x, y+size*.8+9, text=name, fill="white", font=("Segoe UI", 9, "bold"), tags=tag)
        score = self._round_points.get(key)
        score_label = f"{score:+d}" if score else ("0" if score == 0 else "—")
        canvas.create_text(x, y+size*.8+27, text=f"{player['price_millions']}M  |  {score_label}",
                           fill=self.ACID if score is not None else "white",
                           font=("Segoe UI", 9, "bold"), tags=tag)
        if key == self.draft.captain_id:
            canvas.create_oval(x-size-8, y-size-8, x-size+12, y-size+12, fill=self.ACID, outline=self.INK, tags=tag)
            canvas.create_text(x-size+2, y-size+2, text="C", fill=self.INK, font=("Segoe UI", 10, "bold"), tags=tag)
        canvas.tag_bind(tag, "<Button-1>", lambda event, pid=key: self._open_player_actions(pid))

    def _close_dialog(self):
        if self._dialog is not None:
            self._dialog.destroy()
            self._dialog = None

    def _confirm_discard(self):
        if self._busy:
            return
        self._close_dialog()
        dialog = ctk.CTkToplevel(self)
        dialog.title("ביטול שינויים בהרכב")
        dialog.geometry("430x235")
        dialog.resizable(False, False)
        dialog.configure(fg_color=self.INK)
        dialog.transient(self.winfo_toplevel())
        dialog.protocol("WM_DELETE_WINDOW", self._close_dialog)
        self._label(dialog, "לבטל את השינויים?", 24, self.WHITE, True).pack(pady=(24, 6))
        message = self._label(dialog, "השינויים שלא נשמרו יימחקו, וההרכב האחרון ששמרת ייטען מחדש.",
                              14, self.MUTED)
        message.configure(wraplength=345, justify="center")
        message.pack(padx=20, pady=(0, 18))
        buttons = ctk.CTkFrame(dialog, fg_color="transparent")
        buttons.pack(fill="x", padx=24)

        def confirm():
            self._close_dialog()
            self._load()

        dialog.confirm_button = Button(
            buttons, text="כן, בטל שינויים", command=confirm,
            fg_color=self.ACID, hover_color="#C9DA30", text_color=self.INK, height=39,
        )
        dialog.confirm_button.pack(side="left", expand=True, fill="x", padx=(0, 5))
        dialog.cancel_button = Button(
            buttons, text="המשך עריכה", command=self._close_dialog,
            fg_color=self.PANEL, hover_color=self.LINE, height=39,
        )
        dialog.cancel_button.pack(side="right", expand=True, fill="x", padx=(5, 0))
        self._show_dialog(dialog)

    def _generate_random(self):
        if self._busy:
            return
        try:
            self.draft.generate_random()
        except ValueError as error:
            self.show_error(str(error))
            return
        self._refresh()
        self.status.configure(text="העמדות הפנויות מולאו · הטיוטה מוכנה לשמירה", text_color=self.ACID)

    def _show_dialog(self, dialog):
        self._dialog = dialog
        dialog.update_idletasks()
        parent = self.winfo_toplevel()
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - dialog.winfo_width()) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - dialog.winfo_height()) // 2)
        x = min(x, max(0, parent.winfo_screenwidth() - dialog.winfo_width() - 20))
        y = min(y, max(0, parent.winfo_screenheight() - dialog.winfo_height() - 90))
        dialog.geometry(f"+{x}+{y}")
        dialog.grab_set()
        dialog.lift()

    def _open_market(self, position, outgoing=None):
        if not self._busy:
            self._close_dialog()
            self._show_dialog(TransferMarket(self, position, outgoing))
            if self.refresh_market is not None:
                self.refresh_market()

    def _open_player_actions(self, key):
        if self._busy:
            return
        self._close_dialog()
        player = self.draft.players[key]
        self.open_profile(player, (
            ("החלפת שחקן", lambda: self._open_market(player["position"], key)),
            ("בחר כקפטן" if key != self.draft.captain_id else "הקפטן הנוכחי", lambda: self._captain(key)),
            ("הסר שחקן", lambda: self._remove(key)),
        ))

    def _apply_transfer(self, incoming, outgoing=None):
        if self._busy:
            return
        try:
            if outgoing is None:
                self.draft.add(incoming)
            else:
                self.draft.replace(outgoing, incoming)
        except ValueError as error:
            self.show_error(str(error))
            return
        self._close_dialog()
        self._refresh()
        self.status.configure(text="השחקן הוחלף" if outgoing else "השחקן נוסף להרכב", text_color=self.ACID)

    def _refresh(self):
        self.budget.configure(text=f"{self.draft.remaining}M")
        self.count.configure(text=f"{len(self.draft.player_ids)}/11  |  שווי כולל: {self.draft.budget_units / 10:g}M")
        self._draw_pitch()

    def _formation_changed(self, formation):
        if self._busy:
            return
        try:
            self.draft.change_formation(formation)
        except ValueError as error:
            self.formation.set(self.draft.formation)
            self.show_error(str(error))
            return
        self._refresh()
        self.status.configure(text="המערך עודכן", text_color=self.MUTED)

    def _remove(self, key):
        if not self._busy:
            self.draft.remove(key)
            self._refresh()
            self.status.configure(text="השחקן הוסר מההרכב", text_color=self.MUTED)

    def _captain(self, key):
        if not self._busy:
            self.draft.set_captain(key)
            self._draw_pitch()
            self.status.configure(text=f"קפטן: {player_name(self.draft.players[key])}", text_color=self.ACID)

    def _submit(self):
        if self._busy:
            return
        if len(self.draft.player_ids) != 11 or self.draft.captain_id is None:
            self.show_error("יש לבחור 11 שחקנים וקפטן")
            return
        self._save(list(self.draft.player_ids), self.draft.captain_id)

    def render_team(self, team, market=None):
        if market is not None:
            self.draft.apply_market(market)
            self._apply_round_points(market)
        try:
            self.draft.load(team)
        except ValueError as error:
            self.show_error(str(error))
            return
        self.formation.set(self.draft.formation)
        self._refresh()
        self.status.configure(text="ההרכב נטען" if team else "אין הרכב שמור. בחר 11 שחקנים",
                              text_color=self.ACID)

    def saved(self, total, market=None):
        if market is not None:
            self.draft.apply_market(market)
            self._refresh()
        self.status.configure(text=f"ההרכב נשמר · עלות: {total} מיליון", text_color=self.ACID)

    def apply_market(self, market):
        self.draft.apply_market(market)
        self._apply_round_points(market)
        self._refresh()
        if isinstance(self._dialog, TransferMarket) and self._dialog.winfo_exists():
            self._dialog._render()

    def _apply_round_points(self, market):
        if data := market.get("round_player_points"):
            self._round_points = data["points"]
            self.points_round.configure(text=f"נקודות מחזור {data['round']}")
            if self._round_points_timer is not None:
                self.after_cancel(self._round_points_timer)
            deadline = data.get("window_check_at")
            delay = min(60000, max(1000, int((deadline - time()) * 1000) + 250)) if deadline else 60000
            self._round_points_timer = self.after(delay, self._refresh_round_points)

    def _refresh_round_points(self):
        self._round_points_timer = None
        if self.refresh_market is not None and self.winfo_viewable():
            self._round_points_timer = self.after(60000, self._refresh_round_points)
            self.refresh_market(points_only=True)

    def show_error(self, error):
        self.status.configure(text=error, text_color="#FFB0A8")

    def set_busy(self, busy):
        self._busy = busy
        if self._load_statistics is not None:
            self.statistics_button.configure(state="disabled" if busy else "normal")
        for widget in (self.formation, self.home_button, self.logout_button,
                       self.load_button, self.save_button, self.random_button):
            widget.configure(state="disabled" if busy else "normal")
        if busy:
            self.status.configure(text="מתחבר לשרת…", text_color=self.MUTED)
