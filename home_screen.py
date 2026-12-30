"""The fantasy team's sports-newspaper home screen."""

from datetime import datetime
from math import ceil
from pathlib import Path
from time import monotonic, time
import tkinter as tk

import customtkinter as ctk

from hebrew_ui import Button, Label
from PIL import Image, ImageOps, ImageTk

from client import player_name, read_players
from game_guide import GameGuide


class HomeScreen(ctk.CTkFrame):
    INK = "#101626"
    PANEL = "#152033"
    LINE = "#3C485A"
    ACID = "#DFEF45"
    WHITE = "#F7F2E4"
    MUTED = "#ADB9C9"

    def __init__(self, parent, username, refresh, logout, open_squad=None, open_leagues=None, open_results=None):
        super().__init__(parent, fg_color=self.INK, corner_radius=0)
        self._player_names = {player["player_id"]: player_name(player) for player in read_players()}
        self._refresh = refresh
        self._window = None
        self._guide = None
        self._last_poll = monotonic()
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(self, fg_color="#0B111E", corner_radius=0, height=64)
        header.grid(row=0, column=0, sticky="ew")
        self._label(header, "FANTASY XI", 29, self.ACID, bold=True, italic=True).pack(
            side="right", padx=(16, 24), pady=14
        )
        for title in ("בית", "הרכב", "ליגות", "תוצאות"):
            if title == "תוצאות" and open_results is not None:
                Button(header, text=title, command=open_results, width=76, height=36,
                              fg_color="transparent", hover_color=self.PANEL, text_color=self.WHITE,
                              font=("Segoe UI", 17, "bold"), corner_radius=2).pack(side="right", padx=10)
                continue
            if title == "ליגות" and open_leagues is not None:
                self.league_button = Button(header, text=title, command=open_leagues, width=76, height=36, fg_color="transparent", hover_color=self.PANEL, text_color=self.WHITE, font=("Segoe UI", 17, "bold"), corner_radius=2)
                self.league_button.pack(side="right", padx=10)
                continue
            if title == "הרכב" and open_squad is not None:
                self.squad_button = Button(
                    header, text=title, command=open_squad, width=76, height=36,
                    fg_color="transparent", hover_color=self.PANEL, text_color=self.WHITE,
                    font=("Segoe UI", 17, "bold"), corner_radius=2,
                )
                self.squad_button.pack(side="right", padx=10)
                continue
            tab = self._label(header, title, 17, self.INK if title == "בית" else self.MUTED, bold=True)
            if title == "בית":
                tab.configure(fg_color=self.ACID, corner_radius=2, width=76, anchor="center", height=36)
            tab.pack(side="right", padx=10)
        self.logout_button = Button(
            header, text="התנתקות", command=logout, width=90, height=33, corner_radius=3,
            fg_color="transparent", border_width=1, border_color=self.LINE,
            text_color=self.WHITE, hover_color=self.PANEL, font=("Segoe UI", 13),
        )
        self.logout_button.pack(side="left", padx=(24, 8))
        self._label(header, username, 15, self.WHITE, bold=True).pack(side="left", padx=12)
        self.refresh_button = Button(
            header, text="רענון", command=refresh, width=70, height=33,
            fg_color=self.ACID, hover_color="#C9DA30", text_color=self.INK,
            corner_radius=3, font=("Segoe UI", 13, "bold"),
        )
        self.refresh_button.pack(side="left", padx=8)

        body = ctk.CTkScrollableFrame(self, fg_color=self.INK, corner_radius=0,
                                      scrollbar_button_color=self.LINE)
        body.grid(row=1, column=0, sticky="nsew")
        body.grid_columnconfigure((0, 1, 2), weight=1, uniform="news")
        hero = ctk.CTkFrame(body, fg_color=self.PANEL, corner_radius=0, height=344)
        hero.grid(row=0, column=0, columnspan=3, sticky="ew", padx=16, pady=(16, 0))
        hero.grid_columnconfigure(0, weight=5, uniform="hero")
        hero.grid_columnconfigure(1, weight=6, uniform="hero")
        hero.grid_rowconfigure(0, weight=1)
        hero.grid_propagate(False)

        self.photo = tk.Canvas(hero, highlightthickness=0, bg=self.INK)
        self.photo.grid(row=0, column=0, sticky="nsew")
        with Image.open(Path(__file__).with_name("assets") / "home-hero.png") as image:
            self._hero_source = image.copy()
        self.photo.bind("<Configure>", self._resize_photo)

        feature = ctk.CTkFrame(hero, fg_color=self.PANEL, corner_radius=0)
        feature.grid(row=0, column=1, sticky="nsew", padx=22, pady=10)
        feature.grid_columnconfigure((0, 1, 2), weight=1, uniform="stats")
        self._label(feature, "הקבוצה שלי", 46, self.WHITE, bold=True).grid(
            row=0, column=1, columnspan=2, sticky="e"
        )
        Button(feature, text="חוקי המשחק", command=self._open_guide, width=106, height=34, corner_radius=3,
               fg_color=self.ACID, hover_color="#C9DA30", text_color=self.INK,
               font=("Segoe UI", 14, "bold")).grid(row=0, column=0, sticky="w")
        self.round_line = self._label(feature, "מחזור —", 18, self.ACID, bold=True)
        self.round_line.grid(row=1, column=2, sticky="e", pady=(0, 8))
        self.import_line = self._label(feature, "", 13, self.MUTED)
        self.import_line.grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 8))
        ctk.CTkFrame(feature, height=2, fg_color=self.ACID, corner_radius=0).grid(
            row=2, column=0, columnspan=3, sticky="ew", pady=(0, 8)
        )
        self.budget = self._stat(feature, 0, "תקציב שנותר")
        self.rank = self._stat(feature, 1, "דירוג בליגה")
        self.points = self._stat(feature, 2, "נקודות במחזור")
        self.players_line = self._label(feature, "", 14, self.MUTED, bold=True)
        self.players_line.grid(row=4, column=2, sticky="e", pady=(3, 0))
        self.season_line = self._label(feature, "", 14, self.MUTED, bold=True)
        self.season_line.grid(row=4, column=0, columnspan=2, sticky="w", pady=(3, 0))
        self.status = self._label(feature, "טוען נתונים…", 13, self.ACID, bold=True)
        self.status.grid(row=5, column=0, columnspan=3, sticky="e", pady=(2, 0))
        self.countdown = self._label(feature, "", 14, self.WHITE, bold=True)
        self.countdown.grid(row=6, column=0, columnspan=3, sticky="e")
        self._timer_job = self.after(1000, self._tick_countdown)

        bottom = ctk.CTkFrame(body, fg_color="transparent")
        bottom.grid(row=1, column=0, columnspan=3, sticky="ew", padx=16, pady=(16, 0))
        bottom.grid_columnconfigure((0, 1, 2), weight=1, uniform="news")
        self.leagues = self._section(bottom, 0, "הליגות שלי")
        self.stars = self._section(bottom, 1, "מצטייני המחזור")
        self.fixtures = self._section(bottom, 2, "לקראת המחזור הבא")

    def _open_guide(self):
        if self._guide is not None and self._guide.winfo_exists():
            self._guide.focus_set()
            return
        self._guide = GameGuide(self.winfo_toplevel())

    def _label(self, parent, text, size, color, bold=False, italic=False):
        font = ctk.CTkFont(family="Segoe UI", size=size, weight="bold" if bold else "normal",
                           slant="italic" if italic else "roman")
        return Label(parent, text=text, text_color=color, font=font,
                            anchor="e", justify="right")

    def _resize_photo(self, event):
        if event.width > 1 and event.height > 1:
            image = ImageOps.fit(self._hero_source, (event.width, event.height), centering=(0.23, 0.35))
            self._photo_image = ImageTk.PhotoImage(image)
            self.photo.delete("all")
            self.photo.create_image(0, 0, image=self._photo_image, anchor="nw")

    def _stat(self, parent, column, title):
        box = ctk.CTkFrame(parent, fg_color="#0C1524", corner_radius=0)
        box.grid(row=3, column=column, sticky="nsew", padx=4)
        self._label(box, title, 14, self.MUTED, bold=True).pack(pady=(10, 0))
        value = self._label(box, "—", 39, self.ACID, bold=True, italic=True)
        value.pack(pady=(0, 8))
        return value

    def _section(self, parent, column, title):
        section = ctk.CTkFrame(parent, fg_color=self.PANEL, corner_radius=0)
        section.grid(row=0, column=column, sticky="nsew", padx=(0, 10) if column < 2 else 0)
        self._label(section, title, 23, self.WHITE, bold=True).pack(anchor="e", padx=13, pady=(10, 6))
        ctk.CTkFrame(section, height=2, fg_color=self.ACID, corner_radius=0).pack(fill="x", padx=13)
        rows = ctk.CTkFrame(section, fg_color="transparent", height=150)
        rows.pack(fill="both", expand=True, padx=13, pady=8)
        return rows

    def _replace_rows(self, parent, entries, empty_text):
        for child in parent.winfo_children():
            child.destroy()
        if not entries:
            self._label(parent, empty_text, 14, self.MUTED).pack(anchor="e", pady=14)
            return
        for title, value in entries:
            row = ctk.CTkFrame(parent, fg_color="transparent")
            row.pack(fill="x", pady=5)
            self._label(row, str(value), 15, self.ACID, bold=True).pack(side="left", padx=(0, 8))
            label = self._label(row, title, 14, self.WHITE, bold=True)
            label.configure(wraplength=205)
            label.pack(side="right", fill="x", expand=True)
            ctk.CTkFrame(parent, height=1, fg_color=self.LINE, corner_radius=0).pack(fill="x")

    def render(self, data):
        round_number = data["latest_round"] if data["latest_round"] is not None else data["next_round"]
        self.round_line.configure(text=f"מחזור {round_number}" if round_number is not None else "מחזור —")
        self.import_line.configure(
            text=f"משחקים שנקלטו: {data['matches_imported']}" if data["latest_round"] is not None else ""
        )
        self.points.configure(text=str(data["round_points"]) if data["round_points"] is not None else "—")
        self.budget.configure(text=f"{data['budget_remaining']}M" if data["budget_remaining"] is not None else "—")
        leagues = data["leagues"]
        self.rank.configure(text=f"#{leagues[0]['rank']}" if leagues else "—")
        self.players_line.configure(text=f"שחקנים: {data['player_count']}/11  |  שווי כולל: {data['team_value_millions']:g}M")
        self.season_line.configure(text=f"נקודות בעונה: {data['season_points']}")
        self._replace_rows(
            self.stars,
            [(self._player_names.get(row["player_id"], row["player_id"]), row["points"])
             for row in data["top_players"]],
            "אין עדיין ניקוד למחזור",
        )
        self._replace_rows(
            self.leagues,
            [(league["name"], f"#{league['rank']}  |  {league['points']}") for league in leagues],
            "עדיין לא הצטרפת לליגה",
        )
        self._replace_rows(
            self.fixtures,
            [(f"{match['home']} – {match['away']}",
              datetime.fromtimestamp(match["kickoff"]).strftime("%d/%m %H:%M"))
             for match in data["upcoming"]],
            "אין משחקים קרובים זמינים",
        )
        if not data["schedule_fresh"]:
            note = "לוח המשחקים ממתין לסנכרון"
        elif data["transfers_locked"]:
            note = "חלון ההעברות סגור"
        else:
            note = "חלון ההעברות פתוח"
        self._window = data
        self._last_poll = monotonic()
        self.status.configure(text=note, text_color=self.ACID)
        self._update_countdown()

    def _update_countdown(self):
        data = self._window
        if data is None or not data["schedule_fresh"]:
            self.countdown.configure(text="")
            return False
        locked = data["transfers_locked"]
        deadline = data.get("transfer_deadline")
        if deadline is None:
            self.countdown.configure(text="ממתין למועד פתיחה" if locked else "אין מועד סגירה קרוב")
            return False
        remaining = ceil(deadline - time())
        if remaining <= 0:
            self.countdown.configure(text="ממתין לעדכון מצב החלון")
            return True
        days, remainder = divmod(remaining, 86400)
        hours, remainder = divmod(remainder, 3600)
        minutes, seconds = divmod(remainder, 60)
        duration = f"{hours:02}:{minutes:02}:{seconds:02}"
        if days:
            duration = f"{days} ימים · {duration}"
        label = "לפתיחה משוערת" if data.get("transfer_deadline_estimated") else "לפתיחה" if locked else "לסגירה"
        self.countdown.configure(text=f"{label} · {duration}")
        return False

    def _tick_countdown(self):
        expired = self._update_countdown()
        current = monotonic()
        if self.winfo_ismapped() and current - self._last_poll >= (10 if expired else 60):
            self._last_poll = current
            self._refresh()
        self._timer_job = self.after(1000, self._tick_countdown)

    def destroy(self):
        self.after_cancel(self._timer_job)
        super().destroy()

    def set_busy(self, busy):
        self.refresh_button.configure(state="disabled" if busy else "normal")
        self.logout_button.configure(state="disabled" if busy else "normal")
        if hasattr(self, "squad_button"):
            self.squad_button.configure(state="disabled" if busy else "normal")
        if busy and self._window is None:
            self.status.configure(text="טוען נתונים…", text_color=self.MUTED)

    def show_error(self, message):
        self.status.configure(text=message, text_color="#FFB0A8")
