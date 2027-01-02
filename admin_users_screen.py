"""Account search and player-team administration for system administrators."""

from tkinter import messagebox

import customtkinter as ctk

from client import player_name, read_players
from admin_theme import ADMIN_BACKGROUND, ADMIN_PANEL, ADMIN_SURFACE, draw_admin_background
from hebrew_ui import Button, Entry, Label, OptionMenu, rtl_text
from squad_screen import FORMATIONS, SquadDraft, search_text


class AdminUsersScreen(ctk.CTkFrame):
    def __init__(self, parent, request, back, *, busy, role="user", open_managers=None):
        super().__init__(parent, fg_color=ADMIN_BACKGROUND)
        draw_admin_background(self)
        self.request = request
        self.busy = busy
        self.role = role
        self.offset = 0
        self.search = ""
        self.dialog = None
        self.editor_account = None
        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.pack(fill="x", padx=16, pady=10)
        Button(toolbar, text="חזרה", width=80, command=back).pack(side="left")
        Button(toolbar, text="הוספת מנהל" if role == "admin" else "הוספת משתמש", command=self.create_user).pack(side="right")
        if open_managers is not None:
            Button(toolbar, text="ניהול מנהלים", command=open_managers).pack(side="left", padx=8)
        self.query = Entry(toolbar, placeholder_text="חיפוש לפי שם משתמש", width=210)
        self.query.pack(side="right", padx=8)
        self.query.bind("<Return>", lambda _event: self.load(0, self.query.get()))
        Button(toolbar, text="חיפוש", width=70, command=lambda: self.load(0, self.query.get())).pack(side="right")
        self.rows = ctk.CTkScrollableFrame(self, fg_color=ADMIN_PANEL)
        self.rows.pack(fill="both", expand=True, padx=16)
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(fill="x", padx=16, pady=8)
        self.previous = Button(footer, text="הקודם", width=80, command=lambda: self.load(self.offset - 20), state="disabled")
        self.previous.pack(side="right", padx=4)
        self.next = Button(footer, text="הבא", width=80, state="disabled")
        self.next.pack(side="right")
        self.status = Label(footer, text="", wraplength=440, text_color="#DFEF45")
        self.status.pack(side="left")

    def load(self, offset=0, search=None):
        if not self.busy():
            self.offset = offset
            if search is not None:
                self.search = search
            self.request("admin_accounts", {"offset": offset, "search": self.search, "role": self.role})

    def modal(self, title, geometry):
        self.dialog = ctk.CTkToplevel(self, fg_color=ADMIN_BACKGROUND)
        draw_admin_background(self.dialog)
        self.dialog.title(title)
        self.dialog.geometry(geometry)
        self.dialog.transient(self.winfo_toplevel())
        self.dialog.protocol("WM_DELETE_WINDOW", self.close_dialog)
        self.dialog.grab_set()
        return self.dialog

    def close_dialog(self):
        if self.dialog is not None:
            self.dialog.destroy()
            self.dialog = None

    def create_user(self):
        if self.busy() or self.dialog is not None:
            return
        dialog = self.modal("הוספת מנהל" if self.role == "admin" else "הוספת משתמש", "400x250")
        username = Entry(dialog, placeholder_text="שם משתמש", width=295)
        password = Entry(dialog, placeholder_text="סיסמה", width=295, show="•")
        username.pack(pady=(22, 8))
        password.pack(pady=8)
        self.form_status = Label(dialog, text="", wraplength=350, text_color="#FFB0A8")
        self.form_status.pack(pady=6)

        def submit():
            if not self.busy():
                action = "create_admin" if self.role == "admin" else "admin_create_user"
                self.request(action, {"username": username.get().strip(), "password": password.get()})
                password.delete(0, "end")

        Button(dialog, text="יצירת מנהל" if self.role == "admin" else "יצירת משתמש", command=submit).pack(pady=8)

    def prepare_delete(self, account, target):
        if self.busy():
            return
        username = account["username"]
        detail = ("מחיקת החשבון תסגור את הגישה למשחק ותסיר אותו מהליגות."
                  if target == "user" else "ההרכב הפעיל יוסר. ההרכבים שננעלו וניקוד העבר יישמרו.")
        if messagebox.askyesno("אישור ראשון", rtl_text(f"למחוק עבור {username}?\n{detail}"), parent=self):
            self.request("admin_prepare_delete", {"username": username, "target": target})

    def open_editor(self, account):
        if not self.busy():
            self.editor_account = account
            self.request("admin_team_market", {"username": account["username"]})

    def receive(self, action, response):
        if not response["ok"]:
            error = response.get("error") or "הפעולה נכשלה."
            if self.dialog is not None:
                self.form_status.configure(text=error)
            else:
                self.status.configure(text=error)
            return
        if action == "admin_accounts":
            self.render(response)
        elif action == "admin_prepare_delete":
            entity = "החשבון" if response["target"] == "user" else "הקבוצה"
            if messagebox.askyesno("אישור סופי", rtl_text(f"למחוק סופית את {entity} של {response['username']}?"),
                                   icon="warning", default="no", parent=self):
                self.request("admin_confirm_delete", {"confirmation": response["confirmation"]})
        elif action == "admin_team_market":
            self.edit_team(response)
        else:
            self.close_dialog()
            self.status.configure(text="המחיקה בוצעה." if action == "admin_confirm_delete" else "השינויים נשמרו.")
            self.load(self.offset)

    def render(self, response):
        for widget in self.rows.winfo_children():
            widget.destroy()
        if not response["accounts"]:
            Label(self.rows, text="לא נמצאו משתמשים").pack(pady=20)
        for account in response["accounts"]:
            row = ctk.CTkFrame(self.rows, fg_color=ADMIN_SURFACE)
            row.pack(fill="x", pady=4, padx=4)
            role = "מנהל מערכת" if account["role"] == "admin" else account["team_name"] or "ללא קבוצה"
            Label(row, text=f"{account['username']} · {role}").pack(side="right", padx=10, pady=8)
            if account["role"] == "user":
                Button(row, text="מחיקת משתמש", width=100,
                       command=lambda item=account: self.prepare_delete(item, "user")).pack(side="left", padx=4)
                if account["has_team"] or account["team_name"]:
                    Button(row, text="מחיקת קבוצה", width=100,
                           command=lambda item=account: self.prepare_delete(item, "team")).pack(side="left", padx=4)
                if not account["has_team"]:
                    Button(row, text="הוספת קבוצה", width=100,
                           command=lambda item=account: self.open_editor(item)).pack(side="left", padx=4)
        self.previous.configure(state="normal" if self.offset else "disabled")
        next_offset = response["next_offset"]
        self.next.configure(state="normal" if next_offset is not None else "disabled",
                            command=lambda: self.load(next_offset))

    def edit_team(self, market):
        account = self.editor_account
        draft = SquadDraft(read_players())
        draft.apply_market(market)
        dialog = self.modal(f"קבוצת פנטזי · {account['username']}", "735x575")
        name = Entry(dialog, placeholder_text="שם הקבוצה", width=240)
        name.insert(0, account["team_name"] or "")
        name.pack(pady=6)
        controls = ctk.CTkFrame(dialog, fg_color="transparent")
        controls.pack(fill="x", padx=12)
        formation = OptionMenu(controls, values=list(FORMATIONS), width=90)
        formation.set(draft.formation)
        formation.pack(side="right", padx=4)
        query = Entry(controls, placeholder_text="סינון לפי שחקן או קבוצה")
        query.pack(side="right", fill="x", expand=True, padx=4)
        summary = Label(dialog, text="")
        summary.pack()
        editor = ctk.CTkFrame(dialog, fg_color="transparent")
        editor.pack(expand=True, fill="both", padx=12)
        editor.grid_columnconfigure((0, 1), weight=1, uniform="editor")
        editor.grid_rowconfigure(0, weight=1)
        selected = ctk.CTkScrollableFrame(editor, label_text="הרכב וקפטן", fg_color=ADMIN_PANEL)
        selected.grid(row=0, column=0, sticky="nsew", padx=3)
        available = ctk.CTkScrollableFrame(editor, label_text="שחקנים פנויים", fg_color=ADMIN_PANEL)
        available.grid(row=0, column=1, sticky="nsew", padx=3)
        self.form_status = Label(dialog, text="", text_color="#FFB0A8", wraplength=660)
        self.form_status.pack(pady=4)

        def change(operation, argument):
            try:
                operation(argument)
            except ValueError as error:
                self.form_status.configure(text=str(error))
                formation.set(draft.formation)
            else:
                self.form_status.configure(text="")
                render()

        def render():
            for frame in (selected, available):
                for row in frame.winfo_children():
                    row.destroy()
            summary.configure(text=f"{len(draft.player_ids)}/11 · יתרה משוערת {draft.remaining:.1f}M · לחיצה על שם בהרכב בוחרת קפטן")
            for key in draft.player_ids:
                row = ctk.CTkFrame(selected, fg_color="transparent")
                row.pack(fill="x")
                title = player_name(draft.players[key]) + (" (C)" if key == draft.captain_id else "")
                Button(row, text=title, command=lambda k=key: change(draft.set_captain, k)).pack(side="right", fill="x", expand=True)
                Button(row, text="הסר", width=40, command=lambda k=key: change(draft.remove, k)).pack(side="left", padx=3)
            keyword = search_text(query.get())
            count = 0
            for key, player in draft.players.items():
                if keyword not in search_text(f"{player_name(player)} {player.get('club_he') or player.get('club', '')}"):
                    continue
                try:
                    draft.validate_selection(key)
                except ValueError:
                    continue
                Button(available, text=f"{player_name(player)} · {player['position']} · {player['price_millions']}M",
                       command=lambda k=key: change(draft.add, k)).pack(fill="x", pady=2)
                count += 1
                if count == 30:
                    break

        def save():
            if self.busy():
                return
            if len(draft.player_ids) != 11 or draft.captain_id is None:
                self.form_status.configure(text="יש לבחור 11 שחקנים וקפטן.")
                return
            self.request("admin_create_team", {"username": account["username"], "name": name.get().strip(),
                                                "player_ids": draft.player_ids[:], "captain_id": draft.captain_id})

        formation.configure(command=lambda value: change(draft.change_formation, value))
        query.bind("<KeyRelease>", lambda _event: render())
        Button(dialog, text="שמירת קבוצה", command=save).pack(pady=8)
        render()
