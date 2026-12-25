"""Round-by-round team statistics embedded in the squad screen."""

import tkinter as tk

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
        self.content = ctk.CTkScrollableFrame(self, fg_color=parent.PANEL)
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
        screen._label(self.content, "נקודות לפי מחזור", 19, screen.ACID, True).pack(anchor="e", padx=12, pady=(10, 3))
        legend = ctk.CTkFrame(self.content, fg_color="transparent")
        legend.pack(fill="x", padx=12)
        leader = response.get("leader")
        labels = ("הקבוצה שלי", f"מקום ראשון · {leader}" if leader else "מקום ראשון", "ממוצע הליגה")
        for label, (_, color) in zip(labels, self.SERIES):
            screen._label(legend, f"● {label}", 13, color).pack(side="right", padx=8)
        canvas = tk.Canvas(self.content, height=220, bg=screen.INK, highlightthickness=0)
        canvas.pack(fill="x", padx=12, pady=(5, 0))
        scrollbar = ctk.CTkScrollbar(self.content, orientation="horizontal", command=canvas.xview)
        scrollbar.pack(fill="x", padx=12)
        canvas.configure(xscrollcommand=scrollbar.set)
        canvas.bind("<Configure>", lambda _: self._draw_chart(canvas, rounds))
        screen._label(self.content, "הממוצע מחושב בכל מחזור לפי ההרכבים שקיבלו ניקוד שונה מאפס.",
                      12, screen.MUTED).pack(anchor="e", padx=12, pady=(0, 10))

        table = ctk.CTkFrame(self.content, fg_color=screen.INK)
        table.pack(fill="x", padx=12, pady=(4, 6))
        table.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="team_stats")
        for column, label in enumerate(("שחקנים עם שער נקי", "שערים שספגנו", "שערים שהבקענו", "מחזור")):
            screen._label(table, label, 14, screen.ACID, True).grid(row=0, column=column, padx=6, pady=7)
        for index, row in enumerate(rounds, start=1):
            for column, field in enumerate(("clean_sheets", "conceded", "goals", "round")):
                value = row[field]
                screen._label(table, "—" if value is None else str(value), 14).grid(
                    row=index, column=column, padx=6, pady=3
                )
        screen._label(self.content, "ספיגות נספרות פעם אחת לכל מועדון שהשתתף דרך שחקן בהרכב שלך בכל משחק.",
                      12, screen.MUTED).pack(anchor="e", padx=12, pady=(0, 10))

    def _draw_chart(self, canvas, rounds):
        canvas.delete("all")
        width = max(canvas.winfo_width(), 74 + len(rounds) * 34)
        canvas.configure(scrollregion=(0, 0, width, 220))
        values = [row[key] for row in rounds for key, _ in self.SERIES if row[key] is not None]
        low, high = min([0, *values]), max([1, *values])
        step = (width - 74) / len(rounds)

        def y(value):
            return 184 - (value - low) * 160 / (high - low)

        for index in range(5):
            value = low + (high - low) * index / 4
            canvas.create_line(45, y(value), width - 12, y(value), fill=self.screen.LINE)
            canvas.create_text(36, y(value), text=f"{value:.1f}".removesuffix(".0"), fill=self.screen.MUTED, anchor="e")
        for index, row in enumerate(rounds):
            canvas.create_text(55 + (index + .5) * step, 202, text=str(row["round"]), fill=self.screen.MUTED)
        for key, color in reversed(self.SERIES):
            previous = None
            for index, row in enumerate(rounds):
                value = row[key]
                if value is None:
                    previous = None
                    continue
                x, height = 55 + (index + .5) * step, y(value)
                if previous is not None:
                    canvas.create_line(*previous, x, height, fill=color, width=2, tags=key)
                canvas.create_oval(x - 3, height - 3, x + 3, height + 3, fill=color, outline=color, tags=key)
                previous = x, height
