"""Interactive formation editor for the Fantasy XI desktop client."""

import tkinter as tk
from collections import Counter
from pathlib import Path

import customtkinter as ctk
from PIL import Image, ImageTk

from client import player_club, player_name, read_players
from fantasy_team import FantasyTeam


FORMATIONS = ("3-4-3", "3-5-2", "4-3-3", "4-4-2", "4-5-1", "5-3-2", "5-4-1")
POSITIONS = ("GK", "DEF", "MID", "FWD")


class SquadDraft:
    """Keep the unsaved selection and its formation in the client."""

    def __init__(self, players):
        self.players = {player["player_id"]: player for player in players}
        self.formation = "4-4-2"
        self.player_ids = []
        self.captain_id = None

    @property
    def remaining(self):
        return FantasyTeam.BUDGET_MILLIONS - sum(
            self.players[player_id]["price_millions"] for player_id in self.player_ids
        )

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

    def add(self, player_id):
        player = self.players[player_id]
        if player_id in self.player_ids:
            raise ValueError("השחקן כבר בהרכב")
        chosen = [self.players[key] for key in self.player_ids]
        if sum(row["position"] == player["position"] for row in chosen) >= self.limits()[player["position"]]:
            raise ValueError("אין מקום פנוי בעמדה הזו במערך")
        if sum(row["club_id"] == player["club_id"] for row in chosen) >= FantasyTeam.MAX_PLAYERS_PER_CLUB:
            raise ValueError("מותר לבחור עד שני שחקנים מאותו מועדון")
        if player["price_millions"] > self.remaining:
            raise ValueError("אין מספיק תקציב")
        self.player_ids.append(player_id)

    def remove(self, player_id):
        self.player_ids.remove(player_id)
        if self.captain_id == player_id:
            self.captain_id = None

    def set_captain(self, player_id):
        if player_id not in self.player_ids:
            raise ValueError("יש לבחור קפטן מההרכב")
        self.captain_id = player_id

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


class SquadScreen(ctk.CTkFrame):
    INK = "#101626"
    PANEL = "#152033"
    LINE = "#3C485A"
    ACID = "#DFEF45"
    WHITE = "#F7F2E4"
    MUTED = "#ADB9C9"
    PAGE_SIZE = 18
    CLUB_COLORS = {
        "Beitar Jerusalem": "#F0D12C", "Bnei Sakhnin": "#D63840",
        "Hapoel Be'er Sheva": "#D83B45", "Hapoel Haifa": "#CA3540",
        "Hapoel Jerusalem": "#BE3C42", "Hapoel Petah Tikva": "#3283DA",
        "Hapoel Ramat Gan": "#D94E4E", "Hapoel Tel Aviv": "#D33242",
        "Ironi Kiryat Shmona": "#62A9E7", "Ironi Tiberias": "#E9C841",
        "Maccabi Haifa": "#169455", "Maccabi Netanya": "#E9C43A",
        "Maccabi Petah Tikva": "#285FCA", "Maccabi Tel Aviv": "#F6D137",
    }

    def __init__(self, parent, username, go_home, load_team, save_team, logout):
        super().__init__(parent, fg_color=self.INK, corner_radius=0)
        self.draft = SquadDraft(read_players())
        self._save = save_team
        self._busy = False
        self._page = 0
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._build_header(username, go_home, logout)

        body = ctk.CTkFrame(self, fg_color=self.INK, corner_radius=0)
        body.grid(row=1, column=0, sticky="nsew", padx=14, pady=(8, 0))
        body.grid_columnconfigure(0, weight=0, minsize=306)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)
        self._build_market(body)
        self._build_pitch(body)

        footer = ctk.CTkFrame(self, fg_color="#0B111E", corner_radius=0)
        footer.grid(row=2, column=0, sticky="ew", padx=14, pady=(9, 12))
        self.save_button = ctk.CTkButton(
            footer, text="שמירת הרכב", width=165, height=40, command=self._submit,
            fg_color=self.ACID, hover_color="#C9DA30", text_color=self.INK,
            font=("Segoe UI", 16, "bold"), corner_radius=3,
        )
        self.save_button.pack(side="left", padx=(8, 5), pady=7)
        self.load_button = ctk.CTkButton(
            footer, text="טעינת הרכב", command=load_team, width=110, height=40,
            fg_color=self.PANEL, hover_color=self.LINE, corner_radius=3,
        )
        self.load_button.pack(side="left", padx=5)
        self.status = self._label(footer, "בחר שחקנים מתוך השוק", 13, self.MUTED)
        self.status.pack(side="right", padx=12)
        self._refresh()

    def _label(self, parent, text, size=14, color=None, bold=False):
        return ctk.CTkLabel(parent, text=text, text_color=color or self.WHITE,
                            font=("Segoe UI", size, "bold" if bold else "normal"))

    def _build_header(self, username, go_home, logout):
        header = ctk.CTkFrame(self, fg_color="#0B111E", corner_radius=0)
        header.grid(row=0, column=0, sticky="ew")
        self._label(header, "FANTASY XI", 29, self.ACID, True).pack(side="right", padx=24, pady=14)
        self.home_button = ctk.CTkButton(
            header, text="בית", command=go_home, width=70, height=36, corner_radius=2,
            fg_color="transparent", hover_color=self.PANEL, font=("Segoe UI", 17, "bold"),
        )
        self.home_button.pack(side="right", padx=8)
        active = self._label(header, "הרכב", 17, self.INK, True)
        active.configure(fg_color=self.ACID, width=76, height=36, corner_radius=2)
        active.pack(side="right", padx=8)
        for title in ("ליגות", "תוצאות"):
            self._label(header, title, 17, self.MUTED, True).pack(side="right", padx=10)
        self.logout_button = ctk.CTkButton(
            header, text="התנתקות", command=logout, width=90, height=33,
            fg_color="transparent", border_width=1, border_color=self.LINE, corner_radius=3,
        )
        self.logout_button.pack(side="left", padx=(24, 8))
        self._label(header, username, 15, self.WHITE, True).pack(side="left", padx=12)

    def _build_market(self, parent):
        market = ctk.CTkFrame(parent, fg_color=self.PANEL, corner_radius=3, width=306)
        market.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        market.grid_columnconfigure(0, weight=1)
        market.grid_rowconfigure(4, weight=1)
        market.grid_propagate(False)
        self._label(market, "שוק השחקנים", 23, self.WHITE, True).grid(row=0, column=0, sticky="e", padx=12, pady=8)
        self.search = ctk.CTkEntry(market, placeholder_text="חיפוש שם או מועדון", height=36,
                                  fg_color=self.INK, border_color=self.LINE)
        self.search.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 8))
        self.search.bind("<KeyRelease>", lambda event: self._reset_market())
        self.filter = ctk.CTkSegmentedButton(
            market, values=["ALL", *POSITIONS], command=lambda _: self._reset_market(),
            fg_color=self.INK, selected_color="#526522", selected_hover_color="#63752B",
            unselected_color=self.INK, unselected_hover_color=self.LINE, text_color=self.WHITE,
            text_color_disabled=self.MUTED, font=("Segoe UI", 12, "bold"),
        )
        self.filter.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 8))
        self.filter.set("ALL")
        self._label(market, "שחקן / מועדון                         מחיר", 12, self.MUTED).grid(
            row=3, column=0, sticky="ew", padx=10
        )
        self.market_rows = ctk.CTkScrollableFrame(market, fg_color=self.PANEL, corner_radius=0)
        self.market_rows.grid(row=4, column=0, sticky="nsew", padx=5)
        pages = ctk.CTkFrame(market, fg_color="transparent")
        pages.grid(row=5, column=0, sticky="ew", padx=10, pady=7)
        self.previous = ctk.CTkButton(pages, text="‹", width=35, fg_color=self.LINE,
                                      hover_color="#53647A", command=lambda: self._change_page(-1))
        self.previous.pack(side="left")
        self.next = ctk.CTkButton(pages, text="›", width=35, fg_color=self.LINE,
                                  hover_color="#53647A", command=lambda: self._change_page(1))
        self.next.pack(side="right")
        self.page_label = self._label(pages, "", 12, self.MUTED)
        self.page_label.pack(expand=True)

    def _build_pitch(self, parent):
        pitch = ctk.CTkFrame(parent, fg_color=self.PANEL, corner_radius=3)
        pitch.grid(row=0, column=1, sticky="nsew")
        pitch.grid_columnconfigure(0, weight=1)
        pitch.grid_rowconfigure(1, weight=1)
        stats = ctk.CTkFrame(pitch, fg_color=self.PANEL, corner_radius=0)
        stats.grid(row=0, column=0, sticky="ew", padx=10, pady=6)
        self._label(stats, "ניהול הרכב", 23, self.WHITE, True).pack(side="right", padx=(8, 12))
        self.formation = ctk.CTkOptionMenu(
            stats, values=list(FORMATIONS), command=self._formation_changed, width=93,
            fg_color=self.INK, button_color=self.LINE, button_hover_color=self.LINE,
        )
        self.formation.pack(side="right", padx=7)
        self.formation.set(self.draft.formation)
        self.budget = self._label(stats, "", 17, self.ACID, True)
        self.budget.pack(side="left", padx=(10, 3))
        self._label(stats, "תקציב נותר", 13, self.MUTED).pack(side="left", padx=(0, 10))
        self.count = self._label(stats, "", 15, self.WHITE, True)
        self.count.pack(side="left", padx=10)
        self.canvas = tk.Canvas(pitch, bg="#245126", highlightthickness=0)
        self.canvas.grid(row=1, column=0, sticky="nsew")
        with Image.open(Path(__file__).with_name("assets") / "squad-pitch.png") as image:
            self._pitch_source = image.copy()
        self.canvas.bind("<Configure>", lambda _: self._draw_pitch())
        self._pitch_size = None
        self._label(pitch, "לחיצה על חולצה לבחירת קפטן   •   × להסרת שחקן", 13, self.MUTED).grid(
            row=2, column=0, sticky="e", padx=10, pady=4
        )

    def _matching_players(self):
        query = self.search.get().strip().casefold()
        position = self.filter.get()
        return sorted(
            (row for row in self.draft.players.values()
             if (position == "ALL" or row["position"] == position)
             and any(query in value.casefold() for value in
                     (player_name(row), player_club(row), row["name"], row["club"]))),
            key=lambda row: player_name(row).casefold(),
        )

    def _reset_market(self):
        self._page = 0
        self._render_market()

    def _change_page(self, delta):
        if not self._busy:
            self._page += delta
            self._render_market()

    def _render_market(self):
        rows = self._matching_players()
        pages = max(1, (len(rows) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        self._page = max(0, min(self._page, pages - 1))
        self.page_label.configure(text=f"{self._page + 1}/{pages}   ·   {len(rows)}")
        self.previous.configure(state="normal" if self._page and not self._busy else "disabled")
        self.next.configure(state="normal" if self._page + 1 < pages and not self._busy else "disabled")
        for widget in self.market_rows.winfo_children():
            widget.destroy()
        self._market_buttons = {}
        for player in rows[self._page * self.PAGE_SIZE:(self._page + 1) * self.PAGE_SIZE]:
            row = ctk.CTkFrame(self.market_rows, fg_color=self.INK, corner_radius=2)
            row.pack(fill="x", pady=2)
            selected = player["player_id"] in self.draft.player_ids
            button = ctk.CTkButton(
                row, text="✓" if selected else "+", width=29, height=29, corner_radius=3,
                fg_color=self.ACID, hover_color="#C9DA30", text_color=self.INK,
                state="disabled" if selected or self._busy else "normal",
                command=lambda key=player["player_id"]: self._add(key),
            )
            button.pack(side="left", padx=5)
            self._market_buttons[player["player_id"]] = button
            self._label(row, f"{player['price_millions']}M", 12, self.ACID, True).pack(side="left")
            names = ctk.CTkFrame(row, fg_color="transparent")
            names.pack(side="right", fill="x", expand=True, padx=5)
            self._label(names, player_name(player), 13, self.WHITE, True).pack(anchor="e")
            self._label(names, f"{player_club(player)} · {player['position']}", 10, self.MUTED).pack(anchor="e")
        if not rows:
            self._label(self.market_rows, "לא נמצאו שחקנים", 13, self.MUTED).pack(pady=18)

    def _update_market_buttons(self):
        if not hasattr(self, "_market_buttons"):
            self._render_market()
            return
        for key, button in self._market_buttons.items():
            selected = key in self.draft.player_ids
            button.configure(text="✓" if selected else "+", state="disabled" if selected or self._busy else "normal")

    def _draw_pitch(self):
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width < 10 or height < 10:
            return
        self.canvas.delete("all")
        if self._pitch_size != (width, height):
            self._pitch_image = ImageTk.PhotoImage(self._pitch_source.resize((width, height), Image.Resampling.LANCZOS))
            self._pitch_size = (width, height)
        self.canvas.create_image(0, 0, anchor="nw", image=self._pitch_image)
        limits = self.draft.limits()
        for position, y_fraction, span in (("FWD", .20, .55), ("MID", .40, .69),
                                           ("DEF", .62, .82), ("GK", .83, .50)):
            selected = [key for key in self.draft.player_ids if self.draft.players[key]["position"] == position]
            count = limits[position]
            for index in range(count):
                fraction = .5 if count == 1 else .5 - span / 2 + span * index / (count - 1)
                key = selected[index] if index < len(selected) else None
                self._draw_slot(width * fraction, height * y_fraction, position, key, width, height, index)

    def _draw_slot(self, x, y, position, key, width, height, index):
        canvas = self.canvas
        tag = f"slot-{position}-{index}"
        size = max(15, min(34, height * .060, width * .044))
        if key is None:
            canvas.create_oval(x-size, y-size, x+size, y+size, fill="#153623", outline="#BDD768", width=2, tags=tag)
            canvas.create_text(x, y, text="+", fill=self.ACID, font=("Segoe UI", 18, "bold"), tags=tag)
            canvas.create_text(x, y+size+9, text=position, fill="white", font=("Segoe UI", 9, "bold"), tags=tag)
            canvas.tag_bind(tag, "<Button-1>", lambda event, pos=position: self._filter_position(pos))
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
        canvas.create_text(x, y+size*.8+27, text=f"{player['price_millions']}M", fill="white",
                           font=("Segoe UI", 9, "bold"), tags=tag)
        if key == self.draft.captain_id:
            canvas.create_oval(x-size-8, y-size-8, x-size+12, y-size+12, fill=self.ACID, outline=self.INK, tags=tag)
            canvas.create_text(x-size+2, y-size+2, text="C", fill=self.INK, font=("Segoe UI", 10, "bold"), tags=tag)
        remove_tag = f"remove-{position}-{index}"
        canvas.create_oval(x+size-8, y-size-8, x+size+12, y-size+12, fill="#C64448", outline="white", tags=remove_tag)
        canvas.create_text(x+size+2, y-size+2, text="×", fill="white", font=("Segoe UI", 12, "bold"), tags=remove_tag)
        canvas.tag_bind(tag, "<Button-1>", lambda event, pid=key: self._captain(pid))
        canvas.tag_bind(remove_tag, "<Button-1>", lambda event, pid=key: self._remove(pid))

    def _filter_position(self, position):
        if not self._busy:
            self.filter.set(position)
            self._reset_market()

    def _refresh(self):
        self.budget.configure(text=f"{self.draft.remaining}M")
        self.count.configure(text=f"{len(self.draft.player_ids)}/11")
        self._draw_pitch()
        self._update_market_buttons()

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

    def _add(self, key):
        if self._busy:
            return
        try:
            self.draft.add(key)
        except ValueError as error:
            self.show_error(str(error))
            return
        self._refresh()
        self.status.configure(text="השחקן נוסף להרכב", text_color=self.MUTED)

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

    def render_team(self, team):
        try:
            self.draft.load(team)
        except ValueError as error:
            self.show_error(str(error))
            return
        self.formation.set(self.draft.formation)
        self._refresh()
        self.status.configure(text="ההרכב נטען" if team else "אין הרכב שמור. בחר 11 שחקנים",
                              text_color=self.ACID)

    def saved(self, total):
        self.status.configure(text=f"ההרכב נשמר · עלות {total}M", text_color=self.ACID)

    def show_error(self, error):
        self.status.configure(text=error, text_color="#FFB0A8")

    def set_busy(self, busy):
        self._busy = busy
        for widget in (self.search, self.filter, self.formation, self.home_button, self.logout_button,
                       self.load_button, self.save_button):
            widget.configure(state="disabled" if busy else "normal")
        self._render_market()
        if busy:
            self.status.configure(text="מתחבר לשרת…", text_color=self.MUTED)
