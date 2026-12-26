"""Round-by-round team statistics embedded in the squad screen."""

import tkinter as tk
from math import ceil

import customtkinter as ctk

from hebrew_ui import Button
from client import player_name


class TeamStatisticsPanel(ctk.CTkFrame):
    SERIES = (("points", "#DFEF45"), ("leader_points", "#60AFFF"), ("average", "#FFFFFF"))
    TITLES = {"points": "נקודות", "goals": "הבקעות", "conceded": "ספיגות", "clean_sheets": "שערים נקיים"}

    def __init__(self, parent, back, load_round=None):
        super().__init__(parent, fg_color=parent.INK, corner_radius=0)
        self.screen = parent
        self._load_round = load_round
        self.round_panel = None
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        header = ctk.CTkFrame(self, fg_color=parent.PANEL)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        parent._label(header, "סטטיסטיקות קבוצתיות", 23, bold=True).pack(side="right", padx=14, pady=10)
        Button(header, text="חזרה להרכב", command=back, fg_color=parent.LINE).pack(side="left", padx=14)
        self.content = ctk.CTkFrame(self, fg_color=parent.INK)
        self.content.grid(row=1, column=0, sticky="nsew")

    def loading(self):
        self._message("טוען סטטיסטיקות קבוצתיות…")

    def _clear(self):
        self.close_round()
        for child in self.content.winfo_children():
            child.destroy()

    def _message(self, text):
        self._clear()
        self.screen._label(self.content, text, 15).pack(pady=24)

    def receive(self, response):
        if not response["ok"]:
            self._message("לא ניתן לטעון את הסטטיסטיקות. חזור להרכב ונסה שוב.")
            return
        rounds = response["rounds"]
        if not rounds:
            self._message("הסטטיסטיקות יופיעו לאחר שייקלט ניקוד למחזור הראשון.")
            return
        self._clear()
        screen = self.screen
        board = ctk.CTkFrame(self.content, fg_color="transparent")
        board.pack(fill="both", expand=True)
        board.grid_columnconfigure((0, 1), weight=1, uniform="statistics_cards")
        board.grid_rowconfigure((0, 1), weight=1, uniform="statistics_rows")
        board.grid_propagate(False)
        chart = self._card(board, "נקודות לפי מחזור", 0, 1)
        legend = ctk.CTkFrame(chart, fg_color="transparent")
        legend.pack(fill="x", padx=8)
        leader = response.get("leader")
        labels = ("הקבוצה שלי", "מקום ראשון", "ממוצע הליגה")
        for label, (_, color) in zip(labels, self.SERIES):
            screen._label(legend, f"● {label}", 13, color).pack(side="right", padx=8)
        if leader:
            screen._label(chart, f"מוביל הליגה · {leader}", 11, self.SERIES[1][1]).pack(anchor="e", padx=12)
        self._plot(chart, rounds, self.SERIES)

        for row, column, field, color in (
            (0, 0, "goals", "#70DEAB"),
            (1, 1, "conceded", "#FFA085"),
            (1, 0, "clean_sheets", "#62D5E7"),
        ):
            self._plot(self._card(board, f"{self.TITLES[field]} לפי מחזור", row, column), rounds, ((field, color),))

    def close_round(self):
        if self.round_panel is not None:
            self.round_panel.destroy()
            self.round_panel = None

    def _open_round(self, row, field):
        if self.screen._busy:
            return
        self.close_round()
        screen = self.screen
        panel = ctk.CTkFrame(self.content, fg_color=screen.PANEL, border_width=1, border_color=screen.LINE)
        panel.place(relx=.5, rely=.5, relwidth=.84, relheight=.88, anchor="center")
        panel.lift()
        self.round_panel = panel
        self.round_field = field
        header = ctk.CTkFrame(panel, fg_color="transparent")
        header.pack(fill="x", padx=12, pady=8)
        screen._label(header, f"מחזור {row['round']} · {self.TITLES[field]}", 20, screen.ACID, True).pack(side="right")
        Button(header, text="סגור", command=self.close_round, width=72, fg_color=screen.LINE).pack(side="left")
        self.round_body = ctk.CTkScrollableFrame(panel, fg_color=screen.INK)
        self.round_body.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        if field == "points":
            labels = ("הקבוצה שלי", "מקום ראשון", "ממוצע הליגה")
            for label, (key, color) in zip(labels, self.SERIES):
                self._detail_line(label, row[key], color)
        else:
            self._detail_line("סה״כ בגרף", row[field], screen.ACID)
            if field == "conceded":
                screen._label(self.round_body, "לכל שחקן מוצגות הספיגות בזמן ששיחק. סה״כ הגרף סופר שער פעם אחת לכל מועדון.",
                              12, screen.MUTED).pack(anchor="e", padx=8, pady=4)
        self.round_status = screen._label(self.round_body, "טוען פירוט…", 14, screen.MUTED)
        self.round_status.pack(anchor="e", padx=8, pady=5)
        if self._load_round is not None:
            self._load_round(row["round"])

    def _detail_line(self, name, value, color=None):
        row = ctk.CTkFrame(self.round_body, fg_color="transparent")
        row.pack(fill="x", padx=8, pady=2)
        self.screen._label(row, name, 14).pack(side="right")
        self.screen._label(row, "—" if value is None else str(value), 14, color).pack(side="left")

    def receive_round(self, response):
        if self.round_panel is None:
            return
        if not response["ok"]:
            self.round_status.configure(text="לא ניתן לטעון את פירוט המחזור.")
            return
        if not response["locked"]:
            self.round_status.configure(text="אין הרכב שננעל במחזור הזה.")
            return
        if self.round_field == "points":
            points = response["player_points"]
            if not points:
                self.round_status.configure(text="עדיין אין ניקוד להרכב במחזור הזה.")
                return
            self.round_status.configure(text="נקודות לפי שחקן בהרכב שננעל", text_color=self.screen.ACID)
            for player_id, value in points.items():
                name = self._round_player_name(player_id)
                if player_id == response["captain_id"]:
                    self._detail_line(f"{name} · קפטן", f"{value} אחרי כפל ({value // 2} לפני כפל)", self.screen.ACID)
                else:
                    self._detail_line(name, value)
            return
        field = "clean_sheet" if self.round_field == "clean_sheets" else self.round_field
        rows = [row for row in response["players"] if row[field] or row[field] is None]
        if not rows:
            self.round_status.configure(text="אין שחקנים להצגה בקטגוריה הזו." if response["players"] else "אין עדיין נתוני השתתפות למחזור.")
            return
        self.round_status.destroy()
        for row in rows:
            value = row[field] if field != "clean_sheet" else "שער נקי"
            self._detail_line(self._round_player_name(row["id"]), value)

    def _round_player_name(self, player_id):
        player = self.screen.draft.players.get(player_id)
        return player_name(player) if player else player_id

    def _card(self, parent, title, row, column):
        screen = self.screen
        card = ctk.CTkFrame(parent, fg_color=screen.PANEL)
        card.grid(row=row, column=column, sticky="nsew", padx=5, pady=5)
        screen._label(card, title, 19, screen.ACID, True).pack(anchor="e", padx=12, pady=(8, 3))
        return card

    def _plot(self, card, rounds, series):
        canvas = tk.Canvas(card, width=1, height=1, bg=self.screen.INK, highlightthickness=0, cursor="hand2")
        canvas.pack(fill="both", expand=True, padx=8, pady=(3, 8))
        canvas.bind("<Configure>", lambda _: self._draw_chart(canvas, rounds, series))

    def _draw_chart(self, canvas, rounds, series):
        canvas.delete("all")
        width, height = canvas.winfo_width(), canvas.winfo_height()
        left, right, top, bottom = 37, width - 10, 13, height - 23
        if right <= left or bottom <= top:
            return
        values = [row[key] for row in rounds for key, _ in series if row[key] is not None]
        low, high = min([0, *values]), max([1, *values])
        step = (right - left) / len(rounds)
        canvas.bind("<Button-1>", lambda event: self._open_round(rounds[int((event.x - left) / step)], series[0][0])
                    if left <= event.x < right else None)

        def y(value):
            return bottom - (value - low) * (bottom - top) / (high - low)

        ticks = sorted({round(low + (high - low) * index / 4) for index in range(5)})
        for value in ticks:
            canvas.create_line(left, y(value), right, y(value), fill=self.screen.LINE)
            canvas.create_text(left - 4, y(value), text=str(value), fill=self.screen.MUTED, anchor="e")
        label_stride = ceil(25 / step)
        for index, row in enumerate(rounds):
            if index % label_stride == 0:
                canvas.create_text(left + (index + .5) * step, bottom + 12, text=str(row["round"]), fill=self.screen.MUTED)
        for key, color in reversed(series):
            previous = None
            for index, row in enumerate(rounds):
                value = row[key]
                if value is None:
                    previous = None
                    continue
                x, height = left + (index + .5) * step, y(value)
                if previous is not None:
                    canvas.create_line(*previous, x, height, fill=color, width=2, tags=key)
                canvas.create_oval(x - 3, height - 3, x + 3, height + 3, fill=color, outline=color, tags=key)
                previous = x, height
