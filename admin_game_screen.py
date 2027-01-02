"""System-admin controls for the game, transfers, and player announcements."""

from decimal import Decimal, InvalidOperation
from tkinter import messagebox

import customtkinter as ctk

from admin_theme import ADMIN_BACKGROUND, ADMIN_PANEL, ADMIN_SURFACE, draw_admin_background
from hebrew_ui import Button, Entry, Label, OptionMenu, SegmentedButton, rtl_text


class AdminGameScreen(ctk.CTkFrame):
    TABS = ("מחירים ועמדות", "חלון העברות", "הודעה לשחקנים")
    POSITIONS = {"שוער": "GK", "הגנה": "DEF", "קישור": "MID", "התקפה": "FWD"}
    MODES = {"auto": "לפי לוח המשחקים", "open": "פתוח ידנית", "closed": "סגור ידנית"}

    def __init__(self, parent, request, back, *, busy):
        super().__init__(parent, fg_color=ADMIN_BACKGROUND)
        draw_admin_background(self)
        self.request = request
        self.busy = busy
        self.panel = None
        self.editor = None
        self.search = ""
        self.offset = 0
        self.rounds = {}
        self.round_number = None
        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.pack(fill="x", padx=16, pady=10)
        Button(toolbar, text="חזרה", width=80, command=back).pack(side="left")
        self.tabs = SegmentedButton(toolbar, values=list(self.TABS), command=self.select)
        self.tabs.pack(side="right")
        self.status = Label(self, text="", text_color="#DFEF45", wraplength=620)
        self.status.pack(side="bottom", pady=8)

    def select(self, tab):
        if self.busy():
            self.tabs.set(self.active_tab)
            return
        self.active_tab = tab
        self.tabs.set(tab)
        self.status.configure(text="")
        if self.panel is not None:
            self.panel.destroy()
        self.panel = ctk.CTkFrame(self, fg_color=ADMIN_PANEL)
        self.panel.pack(fill="both", expand=True, padx=16)
        if tab == self.TABS[0]:
            self.show_players()
        elif tab == self.TABS[1]:
            self.show_windows()
        else:
            self.show_broadcast()

    def show_players(self):
        bar = ctk.CTkFrame(self.panel, fg_color="transparent")
        bar.pack(fill="x", padx=12, pady=10)
        query = Entry(bar, placeholder_text="שם שחקן או קבוצה", width=240)
        query.insert(0, self.search)
        query.pack(side="right", padx=5)

        def search():
            if not self.busy():
                self.search = query.get()
                self.load_players(0)

        query.bind("<Return>", lambda _event: search())
        Button(bar, text="חיפוש", width=80, command=search).pack(side="right")
        self.rows = ctk.CTkScrollableFrame(self.panel, fg_color=ADMIN_SURFACE)
        self.rows.pack(fill="both", expand=True, padx=12)
        nav = ctk.CTkFrame(self.panel, fg_color="transparent")
        nav.pack(fill="x", padx=12, pady=8)
        self.previous = Button(nav, text="הקודם", width=80, command=lambda: self.load_players(self.offset - 20))
        self.previous.pack(side="right", padx=4)
        self.next = Button(nav, text="הבא", width=80)
        self.next.pack(side="right")
        self.load_players(self.offset)

    def load_players(self, offset):
        if not self.busy():
            self.offset = offset
            self.request("admin_game_players", {"search": self.search, "offset": offset})

    def render_players(self, data):
        for widget in self.rows.winfo_children():
            widget.destroy()
        if not data["players"]:
            Label(self.rows, text="לא נמצאו שחקנים").pack(pady=16)
        for player in data["players"]:
            position = next(name for name, key in self.POSITIONS.items() if key == player["position"])
            row = ctk.CTkFrame(self.rows, fg_color=ADMIN_PANEL)
            row.pack(fill="x", padx=3, pady=3)
            Label(row, text=f"{player['name']} · {player['club']} · {position} · {player['price_units'] / 10:.1f}M").pack(
                side="right", padx=10, pady=6)
            Button(row, text="עריכה", width=80, command=lambda item=player: self.edit_player(item)).pack(side="left", padx=6)
        self.previous.configure(state="normal" if self.offset else "disabled")
        offset = data["next_offset"]
        self.next.configure(state="normal" if offset is not None else "disabled",
                            command=lambda: self.load_players(offset))

    def close_editor(self):
        if self.editor is not None:
            self.editor.destroy()
            self.editor = None

    def edit_player(self, player):
        if self.busy() or self.editor is not None:
            return
        self.editor = ctk.CTkToplevel(self, fg_color=ADMIN_BACKGROUND)
        draw_admin_background(self.editor)
        self.editor.title(player["name"])
        self.editor.geometry("390x280")
        self.editor.transient(self.winfo_toplevel())
        self.editor.protocol("WM_DELETE_WINDOW", self.close_editor)
        Label(self.editor, text=f"עריכת {player['name']}").pack(pady=(14, 6))
        Label(self.editor, text="מחיר במיליונים, עד ספרה אחת אחרי הנקודה").pack()
        price = Entry(self.editor, width=220)
        price.insert(0, f"{player['price_units'] / 10:.1f}")
        price.pack(pady=6)
        position = OptionMenu(self.editor, values=list(self.POSITIONS), width=150)
        position.set(next(name for name, key in self.POSITIONS.items() if key == player["position"]))
        position.pack(pady=6)
        self.editor_status = Label(self.editor, text="", text_color="#FFB0A8", wraplength=340)
        self.editor_status.pack(pady=5)

        def save():
            if self.busy():
                return
            try:
                amount = Decimal(price.get().strip().replace(",", "."))
                if not amount.is_finite() or not Decimal("0.1") <= amount <= 20 or amount * 10 % 1:
                    raise InvalidOperation
            except InvalidOperation:
                self.editor_status.configure(text="הזינו מחיר בין 0.1 ל־20, בקפיצות של 0.1.")
                return
            self.request("admin_game_update_player", {"player_id": player["id"], "price_units": int(amount * 10),
                                                       "position": self.POSITIONS[position.get()]})

        Button(self.editor, text="שמירה", command=save).pack(pady=6)
        self.editor.grab_set()

    def show_windows(self):
        Label(self.panel, text="שליטה בחלון ההעברות למחזור נבחר").pack(pady=(18, 8))
        Label(self.panel, text="הבחירה הידנית תישאר עד שתבחרו חזרה ללוח האוטומטי.").pack()
        self.round_menu = OptionMenu(self.panel, values=["בחרו מחזור"], command=self.choose_round)
        self.round_menu.pack(pady=7)
        self.window_status = Label(self.panel, text="")
        self.window_status.pack(pady=6)
        for mode, title in (("open", "פתיחה ידנית"), ("closed", "סגירה ונעילת הרכבים"), ("auto", "חזרה ללוח האוטומטי")):
            Button(self.panel, text=title, width=210, command=lambda value=mode: self.change_window(value)).pack(pady=5)
        self.request("admin_game_rounds", {})

    def choose_round(self, value):
        if value.isdecimal():
            self.round_number = int(value)
            self.window_status.configure(text=self.MODES[self.rounds[self.round_number]])

    def change_window(self, mode):
        if self.busy() or self.round_number not in self.rounds:
            return
        self.request("admin_game_window", {"round": self.round_number, "mode": mode})

    def show_broadcast(self):
        Label(self.panel, text="שליחת הודעה לכל השחקנים", font=("Segoe UI", 21, "bold")).pack(pady=(18, 8))
        Label(self.panel, text="שחקנים שאינם מחוברים יקבלו את ההודעה בכניסה הבאה.").pack()
        self.message = ctk.CTkTextbox(self.panel, height=160, wrap="word")
        self.message.pack(fill="x", padx=24, pady=12)
        Button(self.panel, text="שליחת הודעה", command=self.send_broadcast).pack(pady=6)

    def send_broadcast(self):
        if self.busy():
            return
        text = self.message.get("1.0", "end-1c").strip()
        if not 1 <= len(text) <= 600:
            self.status.configure(text="יש להזין הודעה באורך 1 עד 600 תווים.")
        elif messagebox.askyesno("שליחת הודעה", rtl_text("לשלוח את ההודעה לכל השחקנים?"), parent=self):
            self.request("admin_game_broadcast", {"message": text})

    def receive(self, action, data):
        if not data["ok"]:
            error = data.get("error") or "הפעולה נכשלה."
            (self.editor_status if self.editor is not None else self.status).configure(text=error)
        elif action == "admin_game_players":
            self.render_players(data)
        elif action == "admin_game_update_player":
            self.close_editor()
            self.status.configure(text="פרטי השחקן נשמרו.")
            self.load_players(self.offset)
        elif action in ("admin_game_rounds", "admin_game_window"):
            self.rounds = {row["round"]: row["mode"] for row in data["rounds"]}
            values = [str(number) for number in self.rounds]
            self.round_menu.configure(values=values or ["אין מחזורים"])
            self.round_menu.set(str(self.round_number) if self.round_number in self.rounds else "בחרו מחזור")
            self.choose_round(self.round_menu.get())
            if action == "admin_game_window":
                self.status.configure(text="הגדרת החלון נשמרה.")
        elif action == "admin_game_broadcast":
            self.message.delete("1.0", "end")
            self.status.configure(text=f"ההודעה נשלחה ל־{data['recipients']} שחקנים.")
