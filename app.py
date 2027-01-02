"""Desktop sign-in and registration screen for Fantasy XI."""

import argparse
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from tkinter import messagebox

import customtkinter as ctk

from hebrew_ui import Button, CheckBox, Entry, Label, SegmentedButton, rtl_text

from admin_users_screen import AdminUsersScreen
from admin_game_screen import AdminGameScreen
from admin_api_screen import AdminApiScreen
from admin_theme import ADMIN_BACKGROUND, ADMIN_PANEL, draw_admin_background
from client import Client
from home_screen import HomeScreen
from squad_screen import SquadScreen
from league_screen import LeagueScreen
from results_screen import ResultsScreen
from player_profile_screen import PlayerProfileDialog
from scout_screen import ScoutPanel, scout_avatar


class App(ctk.CTk):
    BACKGROUND = "#101626"
    PANEL = "#152033"
    FIELD = "#202D41"
    ACCENT = "#DFEF45"
    TEXT = "#F7F2E4"
    MUTED = "#ADB9C9"
    ERROR = "#FFB0A8"

    def __init__(self, client=None):
        super().__init__()
        self.title("Fantasy XI")
        self.geometry("940x640")
        self.minsize(820, 580)
        self.configure(fg_color=self.BACKGROUND)
        self.client = client
        self.scout = None
        self.scout_button = None
        self.home = None
        self.admin = None
        self.admin_users = None
        self.admin_game = None
        self.admin_api = None
        self.squad = None
        self.leagues = None
        self.results = None
        self.player_profile_dialog = None
        self._profile_return_dialog = None
        self._profile_retries = 0
        self._profile_refresh_timer = None
        self._profile_waiting = False
        self.team_name_dialog = None
        self.google_setup_dialog = None
        self._google_cancel = Event()
        self._page = "login"
        self._busy = False
        self._market_refresh = None
        self._market_revision = 0
        self._closing = False
        self._logged_in = False
        self._login_name = ""
        self._notice_ack = None
        self._results = Queue()
        self.protocol("WM_DELETE_WINDOW", self._close_window)
        self.bind("<Return>", lambda event: self._submit())
        self._build()
        self.after(1000, self._poll_league_notices)

    def _poll_league_notices(self):
        if self._closing:
            return
        if not self._logged_in or self._page == "admin" or self._busy or self.grab_current() is not None:
            self.after(2000, self._poll_league_notices)
            return
        client = self.client
        token = client._token
        acknowledged = self._notice_ack[1] if self._notice_ack and self._notice_ack[0] == token else None
        result = Queue()

        def fetch():
            try:
                result.put(client.league_notices(acknowledged))
            except (OSError, ValueError):
                result.put({"ok": False})

        def receive():
            if self._closing:
                return
            try:
                response = result.get_nowait()
            except Empty:
                self.after(100, receive)
                return
            delay = 30000
            if response.get("ok") and self._logged_in and self.client is client and client._token == token:
                self._notice_ack = None
                if response["notices"]:
                    notice = response["notices"][0]
                    if not self._busy and self.grab_current() is None:
                        if "message" in notice:
                            messagebox.showinfo("הודעה ממנהל המשחק", rtl_text(notice["message"]), parent=self)
                        else:
                            deadline = datetime.fromtimestamp(notice["rejoin_at"]).strftime("%d/%m/%Y %H:%M")
                            message = f"הוסרת מהליגה {notice['league_name']}."
                            if notice["reason"]:
                                message += f"\nסיבת ההוצאה: {notice['reason']}"
                            message += f"\nאפשר להצטרף שוב החל מ־{deadline} לפי שעון המכשיר."
                            messagebox.showinfo("עדכון מהליגה", rtl_text(message), parent=self)
                        self._notice_ack = (token, notice["id"])
                    delay = 1000
            self.after(delay, self._poll_league_notices)

        Thread(target=fetch, daemon=True).start()
        self.after(100, receive)

    def _build(self):
        self.grid_columnconfigure(0, weight=1, uniform="columns")
        self.grid_columnconfigure(1, weight=1, uniform="columns")
        self.grid_rowconfigure(0, weight=1)

        brand = ctk.CTkFrame(self, fg_color="#1C3048", corner_radius=10)
        self.brand = brand
        brand.grid(row=0, column=0, sticky="nsew", padx=(24, 12), pady=24)
        brand.grid_columnconfigure(0, weight=1)
        brand.grid_rowconfigure(1, weight=1)
        Label(
            brand, text="FANTASY XI", font=("Segoe UI", 19, "bold"),
            text_color=self.ACCENT, anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=35, pady=(34, 0))
        brand_center = ctk.CTkFrame(brand, fg_color="transparent")
        brand_center.grid(row=1, column=0, sticky="ew", padx=35)
        Label(
            brand_center, text="Build your\nstarting XI.", justify="left",
            font=("Segoe UI", 48, "bold"), text_color=self.TEXT, anchor="w",
        ).pack(fill="x")
        Label(
            brand_center, text="Pick your squad, earn points and compete with friends.",
            font=("Segoe UI", 16), text_color=self.MUTED, justify="left",
            wraplength=290, anchor="w",
        ).pack(fill="x", pady=(20, 0))
        Label(
            brand, text="ISRAELI PREMIER LEAGUE", font=("Segoe UI", 13, "bold"),
            text_color=self.MUTED, anchor="w",
        ).grid(row=2, column=0, sticky="ew", padx=35, pady=(0, 34))

        card = ctk.CTkFrame(self, fg_color=self.PANEL, corner_radius=10)
        self.card = card
        card.grid(row=0, column=1, sticky="nsew", padx=(12, 24), pady=24)
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(0, weight=1)

        content = ctk.CTkFrame(card, fg_color="transparent")
        content.grid(row=0, column=0, sticky="ew", padx=30)
        self.form = ctk.CTkFrame(content, fg_color="transparent")
        self.form.pack(fill="x")

        self.mode = SegmentedButton(
            self.form, values=["Sign in", "Create account"], command=self._change_mode,
            height=40, corner_radius=10, font=("Segoe UI", 13, "bold"),
            fg_color=self.FIELD, selected_color="#40536A",
            selected_hover_color="#4B6079", unselected_color=self.FIELD,
            unselected_hover_color="#31425A", text_color=self.TEXT,
        )
        self.mode.pack(fill="x", pady=(0, 23))
        self.mode.set("Sign in")
        self.heading = Label(
            self.form, text="", font=("Segoe UI", 28, "bold"),
            text_color=self.TEXT, anchor="w",
        )
        self.heading.pack(fill="x")
        self.subtitle = Label(
            self.form, text="", font=("Segoe UI", 14), text_color=self.MUTED,
            anchor="w", justify="left", wraplength=310,
        )
        self.subtitle.pack(fill="x", pady=(4, 22))

        self.username_caption, self.username = self._entry(self.form, "Username", "Enter username")
        _, self.password = self._entry(self.form, "Password", "Enter password", show="•")
        self.show_password = CheckBox(
            self.form, text="Show password", command=self._toggle_password,
            font=("Segoe UI", 12), text_color=self.MUTED, fg_color=self.ACCENT,
            checkmark_color=self.BACKGROUND, hover_color="#C9DA30", checkbox_width=19,
            checkbox_height=19,
        )
        self.show_password.pack(anchor="w", pady=(0, 16))
        self.submit_button = Button(
            self.form, text="", command=self._submit, height=46, corner_radius=11,
            font=("Segoe UI", 15, "bold"), fg_color=self.ACCENT,
            hover_color="#C9DA30", text_color=self.BACKGROUND,
        )
        self.submit_button.pack(fill="x")
        self.google_button = Button(
            self.form, text="Continue with Google", command=self._google_sign_in, height=44,
            corner_radius=8, fg_color="#F5F7FA", hover_color="#DCE3ED", text_color="#202124",
            font=("Segoe UI", 15, "bold"),
        )
        self.google_button.pack(fill="x", pady=(12, 0))
        self.cancel_google_button = Button(
            self.form, text="Cancel Google sign-in", command=self._google_cancel.set,
            fg_color="transparent", hover_color=self.FIELD, text_color=self.MUTED,
        )

        self.status = Label(
            content, text="", font=("Segoe UI", 13), text_color=self.MUTED,
            anchor="w", justify="left", wraplength=310, height=44,
        )
        self.status.pack(fill="x", pady=(12, 0))
        self._change_mode("Sign in")

    def _entry(self, parent, label, placeholder, show=None):
        caption = Label(
            parent, text=label, font=("Segoe UI", 13, "bold"),
            text_color=self.TEXT, anchor="w",
        )
        caption.pack(fill="x", pady=(0, 5))
        entry = Entry(
            parent, placeholder_text=placeholder, show=show or "", height=44,
            font=("Segoe UI", 15), corner_radius=10, fg_color=self.FIELD,
            border_color="#3C485A", text_color=self.TEXT,
            placeholder_text_color=self.MUTED,
        )
        entry.pack(fill="x", pady=(0, 15))
        return caption, entry

    def _change_mode(self, mode):
        if self._busy:
            return
        if mode == "Create account":
            self.heading.configure(text="Create your account")
            self.subtitle.configure(text="Choose a username and an 8–12 character password with a letter and digit.")
            self.submit_button.configure(text="Create account")
        else:
            self.heading.configure(text="Welcome back")
            self.subtitle.configure(text="Sign in with your username or Google account.")
            self.submit_button.configure(text="Sign in")
        self.password.delete(0, "end")
        self.status.configure(text="")

    def _toggle_password(self):
        self.password.configure(show="" if self.show_password.get() else "•")

    def _submit(self):
        if self._busy or self._logged_in or self.google_setup_dialog is not None:
            return
        username = self.username.get().strip()
        password = self.password.get()
        if not username or not password:
            self.status.configure(text="Enter your username and password.", text_color=self.ERROR)
            return
        kind = "register" if self.mode.get() == "Create account" else "login"
        self._start_request(kind, username, password)

    def _google_sign_in(self):
        if not self._busy and not self._logged_in and self.google_setup_dialog is None:
            self._google_cancel.clear()
            self._start_request("google_login", self._google_cancel)
            self.cancel_google_button.pack(fill="x", pady=(4, 0))
            self.status.configure(text="Complete Google sign-in in your browser.", text_color=self.MUTED)

    def _show_google_setup(self, ticket, link_required):
        dialog = ctk.CTkToplevel(self)
        self.google_setup_dialog = dialog
        dialog.title("Set up Google account")
        dialog.geometry("420x350")
        dialog.configure(fg_color=self.PANEL)
        dialog.transient(self)
        dialog.grab_set()
        Label(dialog, text="Your Fantasy XI account", font=("Segoe UI", 22, "bold"),
                     text_color=self.ACCENT).pack(pady=(20, 6))
        if link_required:
            Label(dialog, text="This email is already associated with a fantasy account. Link it using its password.",
                         wraplength=345, text_color=self.MUTED).pack(pady=5)
        else:
            Label(dialog, text="Choose a username for your new team or link your existing account.",
                         wraplength=345, text_color=self.MUTED).pack(pady=5)
        mode = SegmentedButton(dialog, values=["New account", "Link existing"])
        mode.pack(pady=8)
        mode.set("Link existing" if link_required else "New account")
        if link_required:
            mode.configure(state="disabled")
        username = Entry(dialog, width=305, height=40, placeholder_text="Username")
        username.pack(pady=6)
        password = Entry(dialog, width=305, height=40, placeholder_text="Existing password", show="•")
        if link_required:
            password.pack(pady=6)
        def change_mode(value):
            if value == "Link existing":
                password.pack(after=username, pady=6)
            else:
                password.delete(0, "end")
                password.pack_forget()
        mode.configure(command=change_mode)
        self.google_setup_status = Label(dialog, text="", wraplength=350, text_color=self.ERROR)
        self.google_setup_status.pack(pady=5)
        def submit():
            if self._busy:
                return
            if mode.get() == "Link existing":
                self._start_request("google_link", ticket, username.get().strip(), password.get())
            else:
                self._start_request("google_create", ticket, username.get().strip())
        Button(dialog, text="Continue", command=submit, fg_color=self.ACCENT,
                      text_color=self.BACKGROUND, hover_color="#C9DA30", height=38).pack(pady=8)
        dialog.protocol("WM_DELETE_WINDOW", lambda: self._close_google_setup() if not self._busy else None)
        username.focus_set()

    def _close_google_setup(self):
        if self.google_setup_dialog is not None:
            self.google_setup_dialog.destroy()
            self.google_setup_dialog = None

    def _logout(self):
        if not self._busy and self._logged_in:
            self._start_request("logout")

    def _refresh_home(self):
        if not self._busy and self._logged_in:
            self._start_request("overview")

    def _ask_team_name(self):
        dialog = ctk.CTkToplevel(self)
        self.team_name_dialog = dialog
        dialog.title("שם הקבוצה שלי")
        dialog.geometry("420x260")
        dialog.resizable(False, False)
        dialog.configure(fg_color=self.PANEL)
        dialog.transient(self)
        dialog.grab_set()
        dialog.protocol("WM_DELETE_WINDOW", self._logout)
        Label(dialog, text="איך נקרא לקבוצה שלך?", font=("Segoe UI", 24, "bold"),
                     text_color=self.ACCENT).pack(pady=(24, 8))
        Label(dialog, text="השם יופיע בטבלאות הדירוג (עד 30 תווים)", text_color=self.MUTED).pack()
        entry = Entry(dialog, width=330, height=42, justify="right",
                             placeholder_text="שם הקבוצה", font=("Segoe UI", 16))
        entry.pack(pady=15)
        self.team_name_status = Label(dialog, text="", text_color=self.ERROR)
        self.team_name_status.pack()
        def submit():
            if not self._busy:
                name = entry.get().strip()
                if not 1 <= len(name) <= 30:
                    self.team_name_status.configure(text="יש להזין שם בין 1 ל־30 תווים")
                    return
                self._start_request("set_team_name", name)
        Button(dialog, text="המשך למשחק", command=submit, fg_color=self.ACCENT,
                      text_color=self.BACKGROUND, hover_color="#C9DA30", height=38).pack(pady=8)
        entry.bind("<Return>", lambda event: submit())
        entry.focus_set()

    def _close_team_name(self):
        if self.team_name_dialog is not None:
            self.team_name_dialog.destroy()
            self.team_name_dialog = None

    def _show_home(self):
        self.brand.grid_remove()
        self.card.grid_remove()
        scaling = self._get_window_scaling()
        width = min(1240, int((self.winfo_screenwidth() - 40) / scaling))
        height = min(780, int((self.winfo_screenheight() - 100) / scaling))
        self.minsize(min(880, width), min(580, height))
        self.geometry(f"{width}x{height}")
        self.home = HomeScreen(self, self._login_name, self._refresh_home, self._logout, self._show_squad, self._show_leagues, self._show_results)
        self.home.grid(row=0, column=0, columnspan=2, sticky="nsew")
        self._page = "home"
        if self.scout_button is None:
            self.scout_button = Button(
                self, text="", image=scout_avatar(49), width=61, height=61, corner_radius=15,
                fg_color="#171A3B", border_width=2, border_color=self.ACCENT,
                hover_color="#344359", command=self._toggle_scout,
            )
            self.scout_button.place(relx=1, rely=1, x=-16, y=-16, anchor="se")
        self._raise_scout()

    def _show_admin(self):
        self.brand.grid_remove()
        self.card.grid_remove()
        self._page = "admin"
        self.admin = ctk.CTkFrame(self, fg_color=ADMIN_BACKGROUND, corner_radius=0)
        self.admin.grid(row=0, column=0, columnspan=2, sticky="nsew")
        header = ctk.CTkFrame(self.admin, fg_color=ADMIN_PANEL, corner_radius=0)
        header.pack(fill="x")
        Label(header, text="ניהול מערכת", font=("Segoe UI", 27, "bold"), text_color=self.ACCENT).pack(
            side="right", padx=22, pady=15)
        Button(header, text="התנתקות", command=self._logout).pack(side="left", padx=18)
        dashboard = ctk.CTkFrame(self.admin, fg_color=ADMIN_BACKGROUND)
        dashboard.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        draw_admin_background(dashboard)

        def show_home():
            if not self._busy:
                for panel in (self.admin_users, self.admin_game, self.admin_api):
                    if panel is not None:
                        panel.pack_forget()
                dashboard.pack(fill="both", expand=True, padx=14, pady=(0, 14))

        def show_accounts(role="user"):
            if self._busy:
                return
            dashboard.pack_forget()
            if self.admin_game is not None:
                self.admin_game.pack_forget()
            if self.admin_api is not None:
                self.admin_api.pack_forget()
            if self.admin_users is not None:
                self.admin_users.destroy()
            back = show_home if role == "user" else show_accounts
            self.admin_users = AdminUsersScreen(
                self.admin, self._start_request, back, busy=lambda: self._busy, role=role,
                open_managers=(lambda: show_accounts("admin")) if role == "user" else None,
            )
            self.admin_users.pack(fill="both", expand=True)
            self.admin_users.load()

        def show_game():
            if self._busy:
                return
            if self.admin_game is None:
                self.admin_game = AdminGameScreen(self.admin, self._start_request, show_home, busy=lambda: self._busy)
            dashboard.pack_forget()
            if self.admin_users is not None:
                self.admin_users.pack_forget()
            if self.admin_api is not None:
                self.admin_api.pack_forget()
            self.admin_game.pack(fill="both", expand=True)
            self.admin_game.select(self.admin_game.TABS[0])

        def show_api():
            if self._busy:
                return
            if self.admin_api is None:
                self.admin_api = AdminApiScreen(self.admin, self._start_request, show_home, busy=lambda: self._busy)
            dashboard.pack_forget()
            for panel in (self.admin_users, self.admin_game):
                if panel is not None:
                    panel.pack_forget()
            self.admin_api.pack(fill="both", expand=True)
            self.admin_api.load()

        Label(dashboard, text="FANTASY XI  ·  ADMIN", text_color="#9BBEB0",
              fg_color="#10221C", font=("Segoe UI", 15, "bold")).place(relx=.5, rely=.10, anchor="center")
        Label(dashboard, text=f"שלום, {self._login_name}", text_color="#F0FAF5",
              fg_color="#10221C", font=("Segoe UI", 34, "bold")).place(relx=.5, rely=.20, anchor="center")
        ctk.CTkFrame(dashboard, fg_color="#48DEAE", height=4, width=56).place(relx=.5, rely=.28, anchor="center")
        for label, icon, x, y, width, command in (
            ("ניהול משתמשים", "♙", .82, .48, .28, show_accounts),
            ("API", "⌘", .50, .48, .28, show_api),
            ("מערכת הלוגים", "▤", .18, .48, .28, None),
            ("ניהול המשחק", "⚽", .70, .78, .36, show_game),
            ("סטטיסטיקות", "▥", .30, .78, .36, None),
        ):
            card = Button(dashboard, text=f"{icon}\n{label}", command=command, fg_color="#172D25",
                          hover_color="#214536", border_width=1, border_color="#426053",
                          corner_radius=14, font=("Segoe UI", 21, "bold"),
                          text_color="#F0FAF5", text_color_disabled="#A6BEB3",
                          state="normal" if command else "disabled")
            card.place(relx=x, rely=y, relwidth=width, relheight=.23, anchor="center")

    def _raise_scout(self):
        if self.scout is not None and self.scout.winfo_manager():
            self.scout.lift()
        if self.scout_button is not None:
            self.scout_button.lift()

    def _toggle_scout(self):
        if self.scout is None:
            self.scout = ScoutPanel(self, self._send_scout, self._open_player_profile)
        if self.scout.winfo_manager():
            self.scout.place_forget()
        else:
            self.scout.place(relx=1, rely=1, x=-16, y=-86, anchor="se", relheight=.73)
            self.scout.lift()
            self.scout_button.lift()

    def _send_scout(self, question, history):
        if not self._logged_in or self._busy:
            return False
        self._start_request("scout_chat", question, history)
        return True

    def _show_squad(self):
        if self._busy or not self._logged_in:
            return
        self.home.grid_remove()
        if self.leagues is not None:
            self.leagues.grid_remove()
        if self.results is not None:
            self.results.grid_remove()
        self._page = "squad"
        if self.squad is None:
            self.squad = SquadScreen(self, self._login_name, self._return_home,
                                     self._load_squad, self._save_squad, self._logout,
                                     self._open_player_profile, self._show_leagues, self._show_results,
                                     self._refresh_market, self._load_team_statistics, self._load_team_statistics_round)
            self.squad.grid(row=0, column=0, columnspan=2, sticky="nsew")
            self._load_squad()
        else:
            self.squad.grid()
            self._refresh_market()
        self._raise_scout()

    def _show_leagues(self):
        if self._busy or not self._logged_in:
            return
        self.home.grid_remove()
        if self.squad is not None:
            self.squad.grid_remove()
        if self.results is not None:
            self.results.grid_remove()
        self._page = "leagues"
        if self.leagues is None:
            self.leagues = LeagueScreen(self, self._login_name, self._return_home, self._show_squad, self._logout, self._start_request, self._show_results)
        self.leagues.grid(row=0, column=0, columnspan=2, sticky="nsew")
        self._raise_scout()
        self.leagues.select(None)

    def _show_results(self):
        if self._busy or not self._logged_in:
            return
        for page in (self.home, self.squad, self.leagues):
            if page is not None:
                page.grid_remove()
        self._page = "results"
        if self.results is None:
            self.results = ResultsScreen(self, self._login_name, self._return_home, self._show_squad,
                                         self._show_leagues, self._logout, self._start_request, self._open_player_profile)
        self.results.grid(row=0, column=0, columnspan=2, sticky="nsew")
        self._raise_scout()
        self.results.open_rounds()

    def _return_home(self):
        if not self._busy and self._logged_in:
            if self.squad is not None:
                self.squad.grid_remove()
            if self.leagues is not None:
                self.leagues.grid_remove()
            if self.results is not None:
                self.results.grid_remove()
            self.home.grid()
            self._page = "home"
            self._refresh_home()

    def _load_squad(self):
        if not self._busy and self._logged_in:
            self._start_request("load_squad")

    def _refresh_market(self, *, points_only=False):
        if self._busy or not self._logged_in or self._market_refresh is not None or self.client is None:
            return
        client, squad, revision = self.client, self.squad, self._market_revision
        token = client._token
        result = Queue()
        self._market_refresh = result

        def fetch():
            try:
                response = client.load_team()
                if response["ok"] and not points_only:
                    response["market_statistics"], response["recommendations"] = client.market_statistics(
                        include_recommendations=True)
            except (OSError, ValueError, KeyError, TypeError):
                response = {"ok": False}
            result.put(response)

        def receive():
            try:
                response = result.get_nowait()
            except Empty:
                self.after(50, receive)
                return
            self._market_refresh = None
            if (response["ok"] and self._logged_in and client._token == token
                    and self.squad is squad and self._market_revision == revision):
                squad.apply_market(response)

        Thread(target=fetch, daemon=True).start()
        self.after(50, receive)

    def _load_team_statistics(self):
        self._start_request("team_statistics")

    def _load_team_statistics_round(self, number):
        self._start_request("team_statistics_round", number)

    def _save_squad(self, player_ids, captain_id):
        if not self._busy and self._logged_in:
            self._start_request("save_squad", player_ids, captain_id)

    def _open_player_profile(self, player, actions=(), return_dialog=None, *, show_calculation=False):
        if self._busy or not self._logged_in:
            return
        self._close_player_profile()
        self._profile_return_dialog = return_dialog
        if return_dialog is not None:
            return_dialog.grab_release()

        def perform(command):
            self._close_player_profile()
            command()

        dialog = PlayerProfileDialog(self, player, self._close_player_profile, self._refresh_player_profile,
                                     [(title, lambda command=command: perform(command)) for title, command in actions],
                                     show_calculation=show_calculation)
        self.player_profile_dialog = dialog
        self._profile_retries = 0
        dialog.update_idletasks()
        x = min(self.winfo_rootx() + max(0, (self.winfo_width() - dialog.winfo_width()) // 2),
                max(0, self.winfo_screenwidth() - dialog.winfo_width() - 20))
        y = min(self.winfo_rooty() + max(0, (self.winfo_height() - dialog.winfo_height()) // 2),
                max(0, self.winfo_screenheight() - dialog.winfo_height() - 90))
        dialog.geometry(f"+{x}+{y}")
        dialog.grab_set()
        dialog.lift()
        self._refresh_player_profile()

    def _close_player_profile(self):
        if self._profile_refresh_timer is not None:
            self.after_cancel(self._profile_refresh_timer)
            self._profile_refresh_timer = None
        self._profile_waiting = False
        dialog = self.player_profile_dialog
        if dialog is not None:
            self.player_profile_dialog = None
            dialog.destroy()
        previous = self._profile_return_dialog
        self._profile_return_dialog = None
        if previous is not None and previous.winfo_exists():
            previous.grab_set()
            previous.lift()

    def _refresh_player_profile(self):
        dialog = self.player_profile_dialog
        if dialog is not None and not self._busy and self._logged_in:
            if self._profile_refresh_timer is not None:
                self.after_cancel(self._profile_refresh_timer)
                self._profile_refresh_timer = None
            dialog.set_loading(True)
            self._start_request("player_profile", dialog.player_id)

    def _retry_player_profile(self, dialog):
        self._profile_refresh_timer = None
        if dialog is self.player_profile_dialog and not self._closing:
            if self._busy:
                self._profile_refresh_timer = self.after(1000, lambda: self._retry_player_profile(dialog))
            else:
                self._refresh_player_profile()

    def _show_login(self):
        if self.admin is not None:
            self.admin.destroy()
            self.admin = None
            self.admin_users = None
            self.admin_game = None
            self.admin_api = None
        for widget in (self.scout, self.scout_button):
            if widget is not None:
                widget.destroy()
        self.scout = self.scout_button = None
        self._close_player_profile()
        self._close_team_name()
        if self.results is not None:
            self.results.destroy()
            self.results = None
        if self.leagues is not None:
            self.leagues.destroy()
            self.leagues = None
        if self.squad is not None:
            self.squad.destroy()
            self.squad = None
        if self.home is not None:
            self.home.destroy()
            self.home = None
        self.minsize(820, 580)
        self.geometry("940x640")
        self.brand.grid()
        self.card.grid()
        self._page = "login"

    def _start_request(self, kind, *args):
        if kind in ("load_squad", "save_squad", "logout"):
            self._market_revision += 1
        self._busy = True
        for widget in (self.mode, self.username, self.password, self.show_password,
                       self.submit_button, self.google_button):
            widget.configure(state="disabled")
        if self._page == "home" and self.home is not None:
            self.home.set_busy(True)
        elif self._page == "squad" and self.squad is not None:
            self.squad.set_busy(True)
        elif self._page == "leagues":
            self.leagues.set_busy(True)
        elif self._page == "results":
            self.results.set_busy(True)
        self.status.configure(text="Contacting server…", text_color=self.MUTED)
        Thread(target=self._request, args=(kind, *args), daemon=True).start()
        self.after(50, self._poll_result)

    def _request(self, kind, *args):
        try:
            if self.client is None:
                self.client = Client()
            if kind == "login":
                ok, error = self.client.login(*args)
                response = {"ok": ok, "error": error, "team_name": self.client.team_name,
                            "username": self.client.username, "role": getattr(self.client, "role", "user")}
            elif kind in ("register", "google_login", "google_create", "google_link"):
                response = getattr(self.client, kind)(*args)
            elif kind == "set_team_name":
                response = self.client.set_team_name(*args)
            elif kind == "round_results":
                response = self.client.round_results(*args)
            elif kind == "real_league_table":
                response = self.client.real_league_table()
            elif kind == "player_profile":
                response = self.client.player_profile(*args)
            elif kind == "scout_chat":
                response = self.client.scout_chat(*args)
            elif kind == "overview":
                response = self.client.home_overview()
            elif kind == "team_statistics":
                response = self.client.team_statistics()
            elif kind == "team_statistics_round":
                response = self.client.team_statistics_round(*args)
            elif kind == "load_squad":
                response = self.client.load_team()
            elif kind == "save_squad":
                response = self.client.save_team(*args)
            elif kind == "admin_team_market":
                response = self.client.admin_team_market(**args[0])
            elif kind == "create_admin":
                response = self.client.create_admin(**args[0])
            elif kind.startswith("admin_"):
                response = self.client.admin_request(kind, **args[0])
            elif kind in ("global_table", "league_table", "list_leagues", "create_league", "join_league",
                          "rename_league", "remove_league_member", "delete_league", "set_league_manager"):
                response = getattr(self.client, kind)(*args)
            else:
                response = self.client.logout()
        except (OSError, ValueError, KeyError, TypeError):
            response = {"ok": False, "error": "Unable to reach the server. Check that it is running and TLS is configured."}
        self._results.put((kind, response))

    def _poll_result(self):
        try:
            kind, response = self._results.get_nowait()
        except Empty:
            self.after(50, self._poll_result)
            return
        self._busy = False
        for widget in (self.mode, self.username, self.password, self.show_password,
                       self.submit_button, self.google_button):
            widget.configure(state="normal")
        if self._page == "home" and self.home is not None:
            self.home.set_busy(False)
        elif self._page == "squad" and self.squad is not None:
            self.squad.set_busy(False)
        elif self._page == "leagues":
            self.leagues.set_busy(False)
        elif self._page == "results":
            self.results.set_busy(False)
        if kind == "google_login":
            self.cancel_google_button.pack_forget()
        if response["ok"] and (kind == "login" or kind in ("google_login", "google_create", "google_link") and "token" in response):
            self._close_google_setup()
            self._logged_in = True
            self._login_name = response["username"]
            self.password.delete(0, "end")
            if not self._closing:
                if response.get("role") == "admin":
                    self._show_admin()
                elif response["team_name"]:
                    self._show_home()
                    self._refresh_home()
                else:
                    self._ask_team_name()
        elif kind.startswith("admin_game_") and self.admin_game is not None:
            self.admin_game.receive(kind, response)
        elif kind.startswith("admin_api_") and self.admin_api is not None:
            self.admin_api.receive(kind, response)
        elif (kind == "create_admin" or kind.startswith("admin_")) and self.admin_users is not None:
            self.admin_users.receive(kind, response)
        elif kind == "set_team_name":
            if response["ok"]:
                self._close_team_name()
                if not self._closing:
                    self._show_home()
                    self._refresh_home()
            elif self.team_name_dialog is not None:
                self.team_name_status.configure(text=response.get("error", "שמירת השם נכשלה"))
        elif kind == "google_login" and response["ok"] and "setup_ticket" in response:
            if not self._closing:
                self._show_google_setup(response["setup_ticket"], response["link_required"])
        elif kind in ("google_create", "google_link") and self.google_setup_dialog is not None:
            self.google_setup_status.configure(text=response.get("error", "Could not set up the account."))
        elif kind == "register" and response["ok"]:
            self.mode.set("Sign in")
            self._change_mode("Sign in")
            self.status.configure(text="Account created. You can sign in now.", text_color=self.ACCENT)
        elif response["ok"] and kind == "logout":
            self._logged_in = False
            if not self._closing:
                self._show_login()
                self.status.configure(text="You have been logged out.", text_color=self.ACCENT)
        elif response["ok"] and kind == "overview":
            self.home._player_names.update({row["player_id"]: row.get("name_he") or row["name"] for row in response.get("catalog_updates", [])})
            self.home.render(response["overview"])
        elif kind == "scout_chat" and self.scout is not None:
            self.scout.receive(response)
        elif response["ok"] and kind == "load_squad":
            self.squad.render_team(response["team"], response)
        elif kind == "team_statistics":
            self.squad.statistics.receive(response)
        elif kind == "team_statistics_round":
            self.squad.statistics.receive_round(response)
        elif response["ok"] and kind == "save_squad":
            self.squad.saved(response["total_millions"], response)
        elif kind == "player_profile":
            dialog = self.player_profile_dialog
            if dialog is not None:
                dialog.receive(response)
                if response.get("ok"):
                    self._profile_waiting = any(game['role'] == 'conflict'
                        for row in response['profile'].get('round_chart', []) for game in row['games'])
                if self._profile_waiting:
                    self._profile_refresh_timer = self.after(60000, lambda: self._retry_player_profile(dialog))
                elif response.get("ok") and response["profile"]["status"] in ("pending", "partial") and self._profile_retries < 3:
                    self._profile_retries += 1
                    self._profile_refresh_timer = self.after(15000, lambda: self._retry_player_profile(dialog))
        elif kind == "round_results":
            self.results.receive(response)
        elif kind == "real_league_table":
            self.results.receive_table(response)
        elif self._page == "results":
            self.results.receive(response)
        elif self._page == "leagues":
            self.leagues.receive(kind, response)
        else:
            self.password.delete(0, "end")
            if self._page == "squad" and self.squad is not None:
                self.squad.show_error(response.get("error") or "Request failed.")
            elif self.team_name_dialog is not None:
                self.team_name_status.configure(text=response.get("error") or "Request failed.")
            elif self.home is not None:
                self.home.show_error(response.get("error") or "Request failed.")
            else:
                self.status.configure(text=response.get("error") or "Request failed.", text_color=self.ERROR)

        if self._closing:
            if self._logged_in and kind != "logout":
                self._logout()
            else:
                self.destroy()

    def _close_window(self):
        self._closing = True
        self._google_cancel.set()
        if not self._busy:
            if self._logged_in:
                self._logout()
            else:
                self.destroy()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fantasy XI desktop client")
    parser.add_argument("--host", default="127.0.0.1", help="Fantasy XI server address")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--cert", type=Path, help="Trusted server certificate (public PEM file)")
    args = parser.parse_args()
    ctk.set_appearance_mode("dark")
    try:
        client = Client(args.host, args.port, trusted_certificate=args.cert)
    except OSError as error:
        parser.exit(1, f"Could not load the trusted server certificate: {error}\n")
    App(client).mainloop()
