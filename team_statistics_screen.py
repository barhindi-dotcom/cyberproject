"""Round-by-round team statistics embedded in the squad screen."""

import tkinter as tk
from math import ceil

import customtkinter as ctk


class TeamStatisticsPanel(ctk.CTkFrame):
    SERIES = (("points", "#DFEF45"), ("leader_points", "#60AFFF"), ("average", "#FFFFFF"))

    def __init__(self, parent, back):
        super().__init__(parent, fg_color=parent.INK, corner_radius=0)
        self.screen = parent
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        header = ctk.CTkFrame(self, fg_color=parent.PANEL)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        parent._label(header, "סטטיסטיקות קבוצתיות", 23, bold=True).pack(side="right", padx=14, pady=10)
        ctk.CTkButton(header, text="חזרה להרכב", command=back, fg_color=parent.LINE).pack(side="left", padx=14)
        self.content = ctk.CTkFrame(self, fg_color=parent.INK)
        self.content.grid(row=1, column=0, sticky="nsew")

    def loading(self):
        self._message("טוען סטטיסטיקות קבוצתיות…")

    def _clear(self):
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

        for title, row, column, field, color in (
            ("הבקעות לפי מחזור", 0, 0, "goals", "#70DEAB"),
            ("ספיגות לפי מחזור", 1, 1, "conceded", "#FFA085"),
            ("שערים נקיים לפי מחזור", 1, 0, "clean_sheets", "#62D5E7"),
        ):
            self._plot(self._card(board, title, row, column), rounds, ((field, color),))

    def _card(self, parent, title, row, column):
        screen = self.screen
        card = ctk.CTkFrame(parent, fg_color=screen.PANEL)
        card.grid(row=row, column=column, sticky="nsew", padx=5, pady=5)
        screen._label(card, title, 19, screen.ACID, True).pack(anchor="e", padx=12, pady=(8, 3))
        return card

    def _plot(self, card, rounds, series):
        canvas = tk.Canvas(card, width=1, height=1, bg=self.screen.INK, highlightthickness=0)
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
