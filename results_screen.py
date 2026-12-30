"""Round results and the personal fantasy lineup's match events."""

from datetime import datetime
from math import ceil
from time import time

import customtkinter as ctk

from hebrew_ui import Button, Label, OptionMenu

from client import player_club, player_name, read_players


class ResultsScreen(ctk.CTkFrame):
    INK = "#101626"
    PANEL = "#182435"
    LINE = "#344359"
    ACID = "#DFEF45"
    WHITE = "#F7F2E4"
    MUTED = "#ADB9C9"

    def __init__(self, parent, username, home, squad, leagues, logout, request, open_profile):
        super().__init__(parent, fg_color=self.INK, corner_radius=0)
        self.request = request
        self.open_profile = open_profile
        self.round_number = None
        self.follow_window = True
        self._window_check = None
        self.showing_table = False
        self.busy = False
        self.players = {player["player_id"]: player for player in read_players()}
        self.clubs = {player["club"]: player_club(player) for player in self.players.values()}
        for abbreviation, full_name in (
            ("H. Beer Sheva", "Hapoel Be'er Sheva"), ("Kiryat Shmona", "Ironi Kiryat Shmona"),
            ("Netanya", "Maccabi Netanya"), ("Sakhnin", "Bnei Sakhnin"),
        ):
            self.clubs[abbreviation] = self.clubs.get(full_name, full_name)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        header = ctk.CTkFrame(self, fg_color="#0B111E", corner_radius=0)
        header.grid(row=0, column=0, sticky="ew")
        self.label(header, "FANTASY XI", 28, self.ACID, True).pack(side="right", padx=20, pady=12)
        for title, command in (("בית", home), ("הרכב", squad), ("ליגות", leagues)):
            self.button(header, title, command).pack(side="right", padx=5)
        self.label(header, "תוצאות", 17, self.INK, True, fg_color=self.ACID).pack(side="right", ipadx=20, ipady=7)
        self.button(header, "התנתקות", logout).pack(side="left", padx=12)
        self.label(header, username, 14).pack(side="left", padx=8)
        self.refresh_button = self.button(header, "רענון", self.refresh)
        self.refresh_button.pack(side="left", padx=5)

        title = ctk.CTkFrame(self, fg_color=self.PANEL, corner_radius=0, border_width=1, border_color=self.LINE)
        title.grid(row=1, column=0, sticky="ew", padx=16, pady=(14, 10))
        self.title_label = self.label(title, "תוצאות המחזור", 29, bold=True)
        self.title_label.pack(side="right", padx=18, pady=12)
        self.table_button = self.button(title, "טבלת ליגת העל", self.toggle_table)
        self.table_button.pack(side="left", padx=14)
        self.round_menu = OptionMenu(title, values=["מחזור —"], command=self.choose_round,
                                            fg_color=self.ACID, button_color="#BFCF36",
                                            button_hover_color="#A6B52D", text_color=self.INK,
                                            font=("Segoe UI", 15, "bold"), width=135, height=36, corner_radius=2)
        self.round_menu.pack(side="left", padx=14)
        self.round_menu.set("מחזור —")

        body = ctk.CTkFrame(self, fg_color="transparent")
        self.results_body = body
        body.grid(row=2, column=0, sticky="nsew", padx=16, pady=(0, 8))
        body.grid_rowconfigure(1, weight=1)
        body.grid_columnconfigure(0, weight=4, uniform="results")
        body.grid_columnconfigure(1, weight=6, uniform="results")
        squad_header = ctk.CTkFrame(body, fg_color=self.PANEL, corner_radius=0)
        squad_header.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.label(squad_header, "השחקנים שלי", 21, bold=True).pack(side="right", padx=13, pady=12)
        self.total = self.label(squad_header, "—", 23, self.ACID, True)
        self.total.pack(side="left", padx=12)
        matches_header = ctk.CTkFrame(body, fg_color=self.PANEL, corner_radius=0)
        matches_header.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        self.label(matches_header, "משחקי ליגת העל", 21, bold=True).pack(side="right", padx=13, pady=12)
        self.match_count = self.label(matches_header, "", 14, self.MUTED)
        self.match_count.pack(side="left", padx=12)
        self.squad_rows = ctk.CTkScrollableFrame(body, fg_color=self.INK, corner_radius=0,
                                                 scrollbar_button_color=self.LINE)
        self.squad_rows.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        self.match_rows = ctk.CTkScrollableFrame(body, fg_color=self.INK, corner_radius=0,
                                                 scrollbar_button_color=self.LINE)
        self.match_rows.grid(row=1, column=1, sticky="nsew", padx=(8, 0))
        self.table_rows = ctk.CTkScrollableFrame(self, fg_color=self.INK, corner_radius=0,
                                                scrollbar_button_color=self.LINE)
        self.table_rows.grid(row=2, column=0, sticky="nsew", padx=16, pady=(0, 8))
        self.table_rows.grid_remove()
        self.status = self.label(self, "", 14, self.MUTED)
        self.status.grid(row=3, column=0, sticky="e", padx=20, pady=(0, 8))

    def label(self, parent, text, size=15, color=None, bold=False, **kwargs):
        return Label(parent, text=text, text_color=color or self.WHITE,
                            font=("Segoe UI", size, "bold" if bold else "normal"), **kwargs)

    def button(self, parent, text, command):
        return Button(parent, text=text, command=command, width=80, height=34,
                             corner_radius=2, font=("Segoe UI", 14, "bold"),
                             fg_color=self.PANEL, text_color=self.WHITE, hover_color=self.LINE)

    def set_busy(self, busy):
        self.busy = busy
        self.round_menu.configure(state="disabled" if busy else "normal")
        self.refresh_button.configure(state="disabled" if busy else "normal")
        self.table_button.configure(state="disabled" if busy else "normal")
        if busy:
            self.status.configure(text="טוען טבלה…" if self.showing_table else "טוען תוצאות…", text_color=self.MUTED)

    def open_rounds(self):
        self.round_number = None
        self.follow_window = True
        self._set_table_view(False)
        self.refresh()

    def toggle_table(self):
        if not self.busy:
            self._set_table_view(not self.showing_table)
            self.refresh()

    def _set_table_view(self, visible):
        self._cancel_window_check()
        self.showing_table = visible
        self.title_label.configure(text="טבלת ליגת העל" if visible else "תוצאות המחזור")
        self.table_button.configure(text="חזרה לתוצאות" if visible else "טבלת ליגת העל")
        if visible:
            self.results_body.grid_remove()
            self.round_menu.pack_forget()
            self.table_rows.grid()
        else:
            self.table_rows.grid_remove()
            self.results_body.grid()
            self.round_menu.pack(side="left", padx=14)

    def refresh(self):
        if not self.busy:
            if self.showing_table:
                self.request("real_league_table")
            else:
                self.request("round_results", None if self.follow_window else self.round_number)

    def choose_round(self, value):
        if not self.busy:
            self.follow_window = False
            self._cancel_window_check()
            self.request("round_results", int(value.split()[-1]))

    def _cancel_window_check(self):
        if self._window_check is not None:
            self.after_cancel(self._window_check)
            self._window_check = None

    def _check_window(self):
        self._window_check = None
        if self.winfo_ismapped() and self.follow_window and not self.showing_table:
            if self.busy:
                self._window_check = self.after(2000, self._check_window)
            else:
                self.refresh()

    def destroy(self):
        self._cancel_window_check()
        super().destroy()

    def receive(self, response):
        if not response["ok"]:
            self.status.configure(text=response.get("error", "טעינת הנתונים נכשלה"), text_color="#FFB0A8")
            if self.round_number is not None:
                self.round_menu.set(f"מחזור {self.round_number}")
            return
        self.players.update({row["player_id"]: row for row in response.get("catalog_updates", [])})
        self.render(response["results"])

    def receive_table(self, response):
        for child in self.table_rows.winfo_children():
            child.destroy()
        if not response["ok"]:
            self.status.configure(text="טבלת ליגת העל לא זמינה כרגע. אפשר לנסות לרענן.", text_color="#FFB0A8")
            return
        titles = ("מקום", "קבוצה", "משחקים", "ניצחונות", "תיקו", "הפסדים", "שערי זכות", "שערי חובה", "הפרש", "נקודות")
        rows = [titles]
        for team in response["standings"]:
            difference = team["scored"] - team["conceded"]
            rows.append((team["rank"], self.club(team["team"]), team["played"], team["wins"], team["draws"],
                         team["losses"], team["scored"], team["conceded"], f"{difference:+d}", team["points"]))
        for index, values in enumerate(rows):
            row = ctk.CTkFrame(self.table_rows, fg_color=self.PANEL, corner_radius=2)
            row.pack(fill="x", pady=2)
            for offset, value in enumerate(values):
                column = len(values) - offset - 1
                row.grid_columnconfigure(column, weight=3 if offset == 1 else 1, uniform="standings")
                self.label(row, str(value), 14, self.ACID if offset in (0, 9) else self.WHITE,
                           bold=index == 0 or offset in (1, 9), anchor="e" if offset == 1 else "center").grid(
                               row=0, column=column, sticky="ew", padx=3, pady=7)
        note = f"מקור הטבלה · {response.get('source', 'GOAL API')}"
        published = max((row["updated_at"] for row in response["standings"] if row.get("updated_at")), default=None)
        if published:
            try:
                note += " · עדכון הספק " + datetime.fromisoformat(published).astimezone().strftime("%d/%m %H:%M")
            except (TypeError, ValueError):
                pass
        verification = response.get("verification")
        if verification == "matched":
            note += " · אומתה מול SportsAPIPro"
        elif verification == "mismatch":
            note += " · נמצאו פערים בין הספקים"
        elif verification == "pending":
            note += " · ממתין לאימות מול SportsAPIPro"
        elif verification == "single_source":
            note += " · אימות מול מקור אחד"
        elif verification == "verified_advance":
            note += " · העדכון תואם לתוצאות שכבר נקלטו"
        if response.get("stale"):
            note += " · מוצגת הטבלה האחרונה שנשמרה"
        self.status.configure(text=note, text_color=self.MUTED)

    def club(self, name):
        return self.clubs.get(name, self.clubs.get(name.replace("Hap. ", "Hapoel "), name))

    def render(self, data):
        self._cancel_window_check()
        if self.follow_window and (deadline := data.get("window_check_at")) is not None:
            delay = min(60_000, max(250, ceil((deadline - time()) * 1000)))
            self._window_check = self.after(delay, self._check_window)
        self.round_number = data["round"]
        self.round_menu.configure(values=[f"מחזור {n}" for n in data["rounds"]] or [f"מחזור {self.round_number}"])
        self.round_menu.set(f"מחזור {self.round_number}")
        for container in (self.match_rows, self.squad_rows):
            for child in container.winfo_children():
                child.destroy()

        matches = data["matches"]
        completed = sum(match["status"] == "FINISHED" for match in matches)
        self.match_count.configure(text=f"{completed}/{len(matches)} הסתיימו")
        for match in matches:
            self.render_match(match, data["frozen"])
        if not matches:
            self.label(self.match_rows, "לוח המשחקים עדיין לא נטען", 16, self.MUTED).pack(pady=30)

        points = data["total_points"]
        self.total.configure(text=f"{points} נק׳" if points is not None else "—")
        players = data["players"]
        if players:
            note = "ההרכב שננעל למחזור" if data["frozen"] else "תצוגת ההרכב הנוכחי לפני הנעילה"
            self.label(self.squad_rows, note, 13, self.MUTED).pack(anchor="e", padx=6, pady=(4, 6))
            for player in players:
                self.render_player(player, data["captain_id"], data["details_count"])
        else:
            self.label(self.squad_rows, "אין הרכב שמור עבור המחזור הזה", 15, self.MUTED,
                       wraplength=250).pack(pady=30)
        note = ""
        if data["frozen"] and completed > data["scheduled_details_count"]:
            note = f"נתוני שחקנים נקלטו עבור {data['scheduled_details_count']} מתוך {completed} משחקים שהסתיימו"
        self.status.configure(text=note, text_color=self.MUTED)

    def render_match(self, match, frozen):
        card = ctk.CTkFrame(self.match_rows, fg_color=self.PANEL, corner_radius=0,
                            border_width=1, border_color=self.LINE)
        card.pack(fill="x", pady=5)
        card.grid_columnconfigure((0, 2), weight=1, uniform="clubs")
        card.grid_columnconfigure(1, weight=0)
        finished = match["status"] == "FINISHED"
        date = datetime.fromtimestamp(match["kickoff"]).strftime("%d/%m  %H:%M") if match["kickoff"] is not None else "מועד טרם נקבע"
        status = {"FINISHED": "הסתיים", "SCHEDULED": "טרם שוחק", "POSTPONED": "נדחה",
                  "CANCELLED": "בוטל", "LIVE": "במשחק"}.get(match["status"], match["status"])
        self.label(card, date, 12, self.MUTED).grid(row=0, column=0, sticky="w", padx=12, pady=(8, 0))
        self.label(card, status, 12, self.ACID if finished else self.MUTED).grid(row=0, column=2, sticky="e", padx=12, pady=(8, 0))
        self.label(card, self.club(match["away"]), 16, bold=True, wraplength=170).grid(row=1, column=0, sticky="ew", padx=8, pady=10)
        self.label(card, self.club(match["home"]), 16, bold=True, wraplength=170).grid(row=1, column=2, sticky="ew", padx=8, pady=10)
        home, away = match["score"]
        score = f"{away}  -  {home}" if home is not None and away is not None else "—"
        self.label(card, score, 26, self.ACID if finished else self.WHITE, True).grid(row=1, column=1, padx=10)
        if finished:
            active = match["active"]
            text = f"{active} משחקני ההרכב שלך שיחקו" if active is not None else (
                "ממתין לנתוני הופעות" if frozen else "אין הרכב שמור למחזור")
            self.label(card, text, 13, self.ACID if active else self.MUTED).grid(row=2, column=0, columnspan=3, pady=(0, 8))

    def render_player(self, row, captain_id, details_count):
        card = ctk.CTkFrame(self.squad_rows, fg_color=self.PANEL, corner_radius=0,
                            border_width=1, border_color=self.LINE)
        card.pack(fill="x", pady=4)
        card.grid_columnconfigure(1, weight=1)
        card.grid_columnconfigure(2, weight=1)
        player = self.players.get(row["id"])
        name = player_name(player) if player else row["id"]
        club = player_club(player) if player else "מועדון לא זמין"
        captain = row["id"] == captain_id
        text = name + ("  (C)" if captain else "")
        name_widget = (Button(card, text=text, command=lambda: self.open_profile(player), anchor="e",
                                     fg_color="transparent", hover_color=self.LINE, text_color=self.WHITE,
                                     font=("Segoe UI", 16, "bold"), height=28) if player else
                       self.label(card, text, 16, self.WHITE, True, anchor="e", wraplength=145))
        name_widget.grid(row=0, column=2, sticky="ew", padx=8, pady=(8, 0))
        self.label(card, club, 12, self.MUTED, anchor="e", wraplength=145).grid(row=1, column=2, sticky="ew", padx=8, pady=(0, 8))
        points = row["points"]
        self.label(card, f"{points:+d}" if points is not None else "—", 23,
                   self.ACID if points is None or points >= 0 else "#FF928A", True).grid(
                       row=0, column=0, rowspan=2, padx=10)
        events = self.event_text(row["stats"])
        if not events:
            events = ["אין אירועים במשחקים שנקלטו" if details_count else "ממתין לנתוני משחקים"]
        if captain and points is not None:
            events.append("קפטן ×2")
        self.label(card, "  |  ".join(events), 13, self.MUTED, anchor="e", justify="right",
                   wraplength=155).grid(row=0, column=1, rowspan=2, sticky="ew", padx=6, pady=8)

    @staticmethod
    def event_text(stats):
        events = []
        if stats.get("appearances"):
            events.append(f"{stats.get('minutes', 0)} דקות")
        for key, label, value in (
            ("bonus_60", "60–89 דקות", 1), ("bonus_90", "90 דקות", 2),
            ("goals", "שער", 3), ("assists", "בישול", 2), ("yellow_cards", "צהוב", -1),
            ("red_cards", "אדום", -5), ("own_goals", "שער עצמי", -2),
        ):
            count = stats.get(key, 0)
            if count:
                points = count * value + stats.get(f"{key}_points_adjustment", 0)
                events.append(f"{label} ×{count} ({points:+d})")
        if stats.get("second_yellow"):
            events.append("הרחקה בצהוב שני")
        for key, label in (
            ("hat_trick_bonus", "שלושער"), ("clean_sheet_bonus", "שער נקי"),
            ("win_points", "בונוס ניצחון"), ("save_points", "הצלות"),
            ("penalty_won_points", "סחיטת פנדל"), ("rating_points", "דירוג משחק"),
            ("conceded_points", "ספיגות"),
        ):
            if stats.get(key):
                events.append(f"{label} ({stats[key]:+d})")
        return events
