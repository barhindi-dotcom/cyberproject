"""Desktop sign-in and registration screen for Fantasy XI."""

from queue import Empty, Queue
from threading import Thread

import customtkinter as ctk

from client import Client
from home_screen import HomeScreen
from squad_screen import SquadScreen
from league_screen import LeagueScreen
from results_screen import ResultsScreen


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
        self.home = None
        self.squad = None
        self.leagues = None
        self.results = None
        self.team_name_dialog = None
        self.verification_dialog = None
        self._page = "login"
        self._busy = False
        self._closing = False
        self._logged_in = False
        self._login_name = ""
        self._results = Queue()
        self.protocol("WM_DELETE_WINDOW", self._close_window)
        self.bind("<Return>", lambda event: self._submit())
        self._build()

    def _build(self):
        self.grid_columnconfigure(0, weight=1, uniform="columns")
        self.grid_columnconfigure(1, weight=1, uniform="columns")
        self.grid_rowconfigure(0, weight=1)

        brand = ctk.CTkFrame(self, fg_color="#1C3048", corner_radius=10)
        self.brand = brand
        brand.grid(row=0, column=0, sticky="nsew", padx=(24, 12), pady=24)
        brand.grid_columnconfigure(0, weight=1)
        brand.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(
            brand, text="FANTASY XI", font=("Segoe UI", 19, "bold"),
            text_color=self.ACCENT, anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=35, pady=(34, 0))
        brand_center = ctk.CTkFrame(brand, fg_color="transparent")
        brand_center.grid(row=1, column=0, sticky="ew", padx=35)
        ctk.CTkLabel(
            brand_center, text="Build your\nstarting XI.", justify="left",
            font=("Segoe UI", 48, "bold"), text_color=self.TEXT, anchor="w",
        ).pack(fill="x")
        ctk.CTkLabel(
            brand_center, text="Pick your squad, earn points and compete with friends.",
            font=("Segoe UI", 16), text_color=self.MUTED, justify="left",
            wraplength=290, anchor="w",
        ).pack(fill="x", pady=(20, 0))
        ctk.CTkLabel(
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

        self.mode = ctk.CTkSegmentedButton(
            self.form, values=["Sign in", "Create account", "Link email"], command=self._change_mode,
            height=40, corner_radius=10, font=("Segoe UI", 13, "bold"),
            fg_color=self.FIELD, selected_color="#40536A",
            selected_hover_color="#4B6079", unselected_color=self.FIELD,
            unselected_hover_color="#31425A", text_color=self.TEXT,
        )
        self.mode.pack(fill="x", pady=(0, 23))
        self.mode.set("Sign in")
        self.heading = ctk.CTkLabel(
            self.form, text="", font=("Segoe UI", 28, "bold"),
            text_color=self.TEXT, anchor="w",
        )
        self.heading.pack(fill="x")
        self.subtitle = ctk.CTkLabel(
            self.form, text="", font=("Segoe UI", 14), text_color=self.MUTED,
            anchor="w", justify="left", wraplength=310,
        )
        self.subtitle.pack(fill="x", pady=(4, 22))

        self.username_caption, self.username = self._entry(self.form, "Username or email", "Enter username or email")
        self.email_group = ctk.CTkFrame(self.form, fg_color="transparent")
        _, self.email = self._entry(self.email_group, "Email address", "Enter email address")
        _, self.password = self._entry(self.form, "Password", "Enter password", show="•")
        self.show_password = ctk.CTkCheckBox(
            self.form, text="Show password", command=self._toggle_password,
            font=("Segoe UI", 12), text_color=self.MUTED, fg_color=self.ACCENT,
            checkmark_color=self.BACKGROUND, hover_color="#C9DA30", checkbox_width=19,
            checkbox_height=19,
        )
        self.show_password.pack(anchor="w", pady=(0, 16))
        self.submit_button = ctk.CTkButton(
            self.form, text="", command=self._submit, height=46, corner_radius=11,
            font=("Segoe UI", 15, "bold"), fg_color=self.ACCENT,
            hover_color="#C9DA30", text_color=self.BACKGROUND,
        )
        self.submit_button.pack(fill="x")

        self.status = ctk.CTkLabel(
            content, text="", font=("Segoe UI", 13), text_color=self.MUTED,
            anchor="w", justify="left", wraplength=310, height=44,
        )
        self.status.pack(fill="x", pady=(12, 0))
        self._change_mode("Sign in")

    def _entry(self, parent, label, placeholder, show=None):
        caption = ctk.CTkLabel(
            parent, text=label, font=("Segoe UI", 13, "bold"),
            text_color=self.TEXT, anchor="w",
        )
        caption.pack(fill="x", pady=(0, 5))
        entry = ctk.CTkEntry(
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
            self.subtitle.configure(text="Choose a username, email and an 8–12 character password with a letter and digit.")
            self.submit_button.configure(text="Create account")
        elif mode == "Link email":
            self.heading.configure(text="Link your email")
            self.subtitle.configure(text="Enter your existing username, password and the email you want to verify.")
            self.submit_button.configure(text="Send verification code")
        else:
            self.heading.configure(text="Welcome back")
            self.subtitle.configure(text="Sign in with your username or verified email.")
            self.submit_button.configure(text="Sign in")
        if mode == "Sign in":
            self.username_caption.configure(text="Username or email")
            self.username.configure(placeholder_text="Enter username or email")
            self.email_group.pack_forget()
        else:
            self.username_caption.configure(text="Username")
            self.username.configure(placeholder_text="Enter username")
            self.email_group.pack(fill="x", after=self.username)
        self.password.delete(0, "end")
        self.status.configure(text="")

    def _toggle_password(self):
        self.password.configure(show="" if self.show_password.get() else "•")

    def _submit(self):
        if self._busy or self._logged_in or self.verification_dialog is not None:
            return
        username = self.username.get().strip()
        password = self.password.get()
        if not username or not password:
            self.status.configure(text="Enter your username and password.", text_color=self.ERROR)
            return
        mode = self.mode.get()
        if mode == "Sign in":
            self._start_request("login", username, password)
        else:
            email = self.email.get().strip()
            if not email:
                self.status.configure(text="Enter your email address.", text_color=self.ERROR)
                return
            kind = "register" if mode == "Create account" else "request_email"
            self._start_request(kind, username, password, email)

    def _show_email_verification(self, sent):
        if self.verification_dialog is not None:
            return
        dialog = ctk.CTkToplevel(self)
        self.verification_dialog = dialog
        dialog.title("Verify your email")
        dialog.geometry("430x310")
        dialog.resizable(False, False)
        dialog.configure(fg_color=self.PANEL)
        dialog.transient(self)
        dialog.grab_set()
        ctk.CTkLabel(dialog, text="Verify your email", font=("Segoe UI", 24, "bold"),
                     text_color=self.ACCENT).pack(pady=(20, 8))
        ctk.CTkLabel(dialog, text="Enter the six-digit code sent to your email. It expires after 10 minutes.",
                     wraplength=345, text_color=self.MUTED).pack()
        self.verification_code = ctk.CTkEntry(dialog, width=200, height=42, justify="center",
                                               placeholder_text="000000", font=("Segoe UI", 21, "bold"))
        self.verification_code.pack(pady=12)
        self.verification_status = ctk.CTkLabel(dialog, text="", wraplength=350, text_color=self.MUTED)
        self.verification_status.pack(pady=(0, 5))
        if sent is False:
            self.verification_status.configure(text="Delivery failed. You can request a new code in one minute.",
                                               text_color=self.ERROR)
        elif sent is None:
            self.verification_status.configure(text="Enter your previous code or request a new one.")
        def verify(_event=None):
            if not self._busy:
                self._start_request("verify_email", self.username.get().strip(), self.password.get(),
                                    self.verification_code.get().strip())
            return "break"
        def resend():
            if not self._busy:
                self._start_request("resend_email", self.username.get().strip(), self.password.get())
        ctk.CTkButton(dialog, text="Verify", command=verify, fg_color=self.ACCENT,
                      text_color=self.BACKGROUND, hover_color="#C9DA30", height=38).pack(pady=4)
        ctk.CTkButton(dialog, text="Send another code", command=resend, fg_color="transparent",
                      text_color=self.MUTED, hover_color=self.FIELD).pack(pady=3)
        def close():
            if not self._busy:
                self._close_email_verification()
                self.mode.set("Sign in")
                self._change_mode("Sign in")
        dialog.protocol("WM_DELETE_WINDOW", close)
        self.verification_code.bind("<Return>", verify)
        self.verification_code.focus_set()

    def _close_email_verification(self):
        if self.verification_dialog is not None:
            self.verification_dialog.destroy()
            self.verification_dialog = None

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
        ctk.CTkLabel(dialog, text="איך נקרא לקבוצה שלך?", font=("Segoe UI", 24, "bold"),
                     text_color=self.ACCENT).pack(pady=(24, 8))
        ctk.CTkLabel(dialog, text="השם יופיע בטבלאות הדירוג (עד 30 תווים)", text_color=self.MUTED).pack()
        entry = ctk.CTkEntry(dialog, width=330, height=42, justify="right",
                             placeholder_text="שם הקבוצה", font=("Segoe UI", 16))
        entry.pack(pady=15)
        self.team_name_status = ctk.CTkLabel(dialog, text="", text_color=self.ERROR)
        self.team_name_status.pack()
        def submit():
            if not self._busy:
                name = entry.get().strip()
                if not 1 <= len(name) <= 30:
                    self.team_name_status.configure(text="יש להזין שם בין 1 ל־30 תווים")
                    return
                self._start_request("set_team_name", name)
        ctk.CTkButton(dialog, text="המשך למשחק", command=submit, fg_color=self.ACCENT,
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
                                     self._load_squad, self._save_squad, self._logout, self._show_leagues, self._show_results)
            self.squad.grid(row=0, column=0, columnspan=2, sticky="nsew")
            self._load_squad()
        else:
            self.squad.grid()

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
                                         self._show_leagues, self._logout, self._start_request)
        self.results.grid(row=0, column=0, columnspan=2, sticky="nsew")
        self.results.refresh()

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

    def _save_squad(self, player_ids, captain_id):
        if not self._busy and self._logged_in:
            self._start_request("save_squad", player_ids, captain_id)

    def _show_login(self):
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
        self._busy = True
        for widget in (self.mode, self.username, self.email, self.password, self.show_password,
                       self.submit_button):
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
                            "username": self.client.username, "verification_required": self.client.verification_required}
            elif kind in ("register", "request_email", "verify_email", "resend_email"):
                response = getattr(self.client, kind)(*args)
            elif kind == "set_team_name":
                response = self.client.set_team_name(*args)
            elif kind == "round_results":
                response = self.client.round_results(*args)
            elif kind == "overview":
                response = self.client.home_overview()
            elif kind == "load_squad":
                response = self.client.load_team()
            elif kind == "save_squad":
                response = self.client.save_team(*args)
            elif kind in ("global_table", "league_table", "list_leagues", "create_league", "join_league"):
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
        for widget in (self.mode, self.username, self.email, self.password, self.show_password,
                       self.submit_button):
            widget.configure(state="normal")
        if self._page == "home" and self.home is not None:
            self.home.set_busy(False)
        elif self._page == "squad" and self.squad is not None:
            self.squad.set_busy(False)
        elif self._page == "leagues":
            self.leagues.set_busy(False)
        elif self._page == "results":
            self.results.set_busy(False)
        if response["ok"] and kind == "login":
            self._logged_in = True
            self._login_name = response["username"]
            self.password.delete(0, "end")
            if not self._closing:
                if response["team_name"]:
                    self._show_home()
                    self._refresh_home()
                else:
                    self._ask_team_name()
        elif kind == "set_team_name":
            if response["ok"]:
                self._close_team_name()
                if not self._closing:
                    self._show_home()
                    self._refresh_home()
            elif self.team_name_dialog is not None:
                self.team_name_status.configure(text=response.get("error", "שמירת השם נכשלה"))
        elif kind == "login" and response.get("verification_required"):
            self._show_email_verification(None)
        elif kind in ("register", "request_email") and response["ok"]:
            self._show_email_verification(response["email_sent"])
        elif kind == "verify_email":
            if response["ok"]:
                self._close_email_verification()
                self.mode.set("Sign in")
                self._change_mode("Sign in")
                self.email.delete(0, "end")
                self.status.configure(text="Email verified. Sign in with your username or email.", text_color=self.ACCENT)
            elif self.verification_dialog is not None:
                self.verification_status.configure(text=response.get("error"), text_color=self.ERROR)
        elif kind == "resend_email" and self.verification_dialog is not None:
            if response["ok"] and response["email_sent"]:
                self.verification_code.delete(0, "end")
                self.verification_status.configure(text="A new code was sent.", text_color=self.ACCENT)
            else:
                self.verification_status.configure(text=response.get("error") or "Email delivery failed. Try again shortly.",
                                                   text_color=self.ERROR)
        elif response["ok"] and kind == "logout":
            self._logged_in = False
            if not self._closing:
                self._show_login()
                self.status.configure(text="You have been logged out.", text_color=self.ACCENT)
        elif response["ok"] and kind == "overview":
            self.home.render(response["overview"])
        elif response["ok"] and kind == "load_squad":
            self.squad.render_team(response["team"])
        elif response["ok"] and kind == "save_squad":
            self.squad.saved(response["total_millions"])
        elif kind == "round_results":
            self.results.receive(response)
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
        if not self._busy:
            if self._logged_in:
                self._logout()
            else:
                self.destroy()


if __name__ == "__main__":
    ctk.set_appearance_mode("dark")
    App().mainloop()
