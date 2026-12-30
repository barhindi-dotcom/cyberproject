"""General and private league standings for the desktop client."""

import tkinter as tk

import customtkinter as ctk

from hebrew_ui import Button, Entry, Label

from protocol import LEAGUE_PAGE_SIZE


class LeagueScreen(ctk.CTkFrame):
    INK = "#101626"
    PANEL = "#182435"
    LINE = "#344359"
    ACID = "#DFEF45"
    WHITE = "#F7F2E4"
    MUTED = "#ADB9C9"
    MANAGER_GREEN = "#75E0A0"

    def __init__(self, parent, username, home, squad, logout, request, open_results=None):
        super().__init__(parent, fg_color=self.INK, corner_radius=0)
        self.request = request
        self.code = None
        self.offset = 0
        self.busy = False
        self.menu = None
        self.dialog = None
        self.can_manage = False
        self.removable_members = []
        self.management_members = []
        self.statistics = None
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)
        header = ctk.CTkFrame(self, fg_color="#0B111E", corner_radius=0)
        header.grid(row=0, column=0, sticky="ew")
        self.label(header, "FANTASY XI", 28, self.ACID, True).pack(side="right", padx=20, pady=12)
        for title, command in (("בית", home), ("הרכב", squad)):
            self.button(header, title, command).pack(side="right", padx=5)
        self.label(header, "ליגות", 17, self.INK, True, fg_color=self.ACID).pack(side="right", ipadx=20, ipady=7)
        if open_results is not None:
            self.button(header, "תוצאות", open_results).pack(side="right", padx=5)
        else:
            self.label(header, "תוצאות", 16, self.MUTED).pack(side="right", padx=15)
        self.button(header, "התנתקות", logout).pack(side="left", padx=12)
        self.label(header, username, 14).pack(side="left", padx=8)
        self.button(header, "רענון", self.refresh).pack(side="left", padx=5)

        title = ctk.CTkFrame(self, fg_color=self.PANEL, corner_radius=0, border_width=1, border_color=self.LINE)
        title.grid(row=1, column=0, sticky="ew", padx=16, pady=(14, 8))
        self.heading = self.label(title, "הליגה הכללית", 29, self.WHITE, True, wraplength=340)
        title.grid_columnconfigure((0, 2), weight=1, uniform="league_title")
        self.heading.grid(row=0, column=1, padx=12, pady=12)
        self.heading.bind("<Button-1>", lambda _event: self.open_statistics())
        links = ctk.CTkFrame(title, fg_color="transparent")
        links.grid(row=0, column=0, sticky="w")
        self.button(links, "הליגות שלי  ▾", self.open_menu, accent=True).pack(side="left", padx=14)
        self.invite = self.label(links, "", 13, self.MUTED)
        self.invite.pack(side="left", padx=8)
        self.invite.bind("<Button-1>", self.copy_code)
        self.league_total = self.label(title, "", 19, self.ACID, True)
        self.league_total.grid(row=0, column=2, sticky="e", padx=18)
        self.settings_button = self.button(self, "הגדרות הליגה", self.open_settings)
        self.settings_button.grid(row=2, column=0, sticky="w", padx=22, pady=4)
        self.settings_button.grid_remove()
        self.summary = self.label(self, "", 15, self.ACID, True)
        self.summary.grid(row=2, column=0, sticky="e", padx=22, pady=4)
        self.body = ctk.CTkScrollableFrame(self, fg_color=self.INK, corner_radius=0, scrollbar_button_color=self.LINE)
        self.body.grid(row=3, column=0, sticky="nsew", padx=12)
        footer = ctk.CTkFrame(self, fg_color=self.INK)
        footer.grid(row=4, column=0, sticky="ew", padx=16, pady=8)
        self.previous = self.button(footer, "הקודם", lambda: self.page(max(0, self.offset - LEAGUE_PAGE_SIZE)))
        self.previous.pack(side="right", padx=4)
        self.next = self.button(footer, "הבא", lambda: self.page(self.offset + LEAGUE_PAGE_SIZE))
        self.next.pack(side="right", padx=4)
        self.status = self.label(footer, "", 14, self.MUTED)
        self.status.pack(side="left", padx=8)
        self.has_next = False
        self.expanded = None

    def label(self, parent, text, size=15, color=None, bold=False, **kwargs):
        return Label(parent, text=text, text_color=color or self.WHITE,
                            font=("Segoe UI", size, "bold" if bold else "normal"), **kwargs)

    def button(self, parent, text, command, accent=False):
        return Button(parent, text=text, command=command, width=86, height=34,
                             corner_radius=2, font=("Segoe UI", 14, "bold"),
                             fg_color=self.ACID if accent else self.PANEL,
                             text_color=self.INK if accent else self.WHITE,
                             hover_color="#BFCF36" if accent else self.LINE)

    def copy_code(self, _event):
        if self.code:
            self.clipboard_clear()
            self.clipboard_append(self.code)
            self.status.configure(text="קוד ההזמנה הועתק")

    def select(self, code):
        if self.busy:
            return
        self.close_menu()
        self.load_table(code, 0)

    def page(self, offset):
        if self.busy:
            return
        self.load_table(self.code, offset)

    def load_table(self, code, offset):
        self.pending_code = code
        self.pending_offset = offset
        if code is None:
            self.request("global_table", offset)
        else:
            self.request("league_table", code, offset)

    def refresh(self):
        self.page(self.offset)

    def set_busy(self, busy):
        self.busy = busy
        self.previous.configure(state="disabled" if busy or not self.offset else "normal")
        self.next.configure(state="disabled" if busy or not self.has_next else "normal")
        self.settings_button.configure(state="disabled" if busy or not self.can_manage else "normal")
        if busy:
            self.status.configure(text="טוען נתונים…", text_color=self.MUTED)

    def open_menu(self):
        if self.busy:
            return
        if self.menu is not None:
            self.close_menu()
            return
        self.menu = ctk.CTkToplevel(self)
        self.menu.title("הליגות שלי")
        self.menu.geometry(f"340x440+{self.winfo_rootx() + 16}+{self.winfo_rooty() + 100}")
        self.menu.transient(self.winfo_toplevel())
        self.menu.grab_set()
        self.menu.protocol("WM_DELETE_WINDOW", self.close_menu)
        self.button(self.menu, "+ יצירת ליגה", lambda: self.form("create_league"), True).pack(fill="x", padx=12, pady=(12, 5))
        self.button(self.menu, "הצטרפות באמצעות קוד", lambda: self.form("join_league")).pack(fill="x", padx=12, pady=5)
        self.button(self.menu, "הליגה הכללית", lambda: self.select(None)).pack(fill="x", padx=12, pady=5)
        self.menu_rows = ctk.CTkScrollableFrame(self.menu, fg_color=self.INK)
        self.menu_rows.pack(fill="both", expand=True, padx=12, pady=8)
        self.request("list_leagues", 0)

    def close_menu(self):
        if self.menu is not None:
            self.menu.destroy()
            self.menu = None

    def close_dialog(self):
        if self.dialog is not None:
            self.dialog.destroy()
            self.dialog = None

    def open_settings(self):
        if self.busy or not self.can_manage or self.dialog is not None:
            return
        self.dialog = ctk.CTkToplevel(self)
        self.dialog.title("הגדרות הליגה")
        self.dialog.geometry("420x410")
        self.dialog.transient(self.winfo_toplevel())
        self.dialog.protocol("WM_DELETE_WINDOW", self.close_dialog)
        self.dialog.bind("<Escape>", lambda _event: self.close_dialog())
        self.settings_menu()
        self.dialog.grab_set()

    def settings_panel(self, title):
        for widget in self.dialog.winfo_children():
            widget.destroy()
        self.label(self.dialog, title, 21, bold=True).pack(padx=14, pady=(16, 10))
        self.form_status = self.label(self.dialog, "", 13, "#FFB0A8", wraplength=370)
        self.form_status.pack(side="bottom", padx=12, pady=8)

    def settings_menu(self):
        self.settings_panel("הגדרות הליגה")
        for title, command in (
            ("שינוי שם הליגה", self.rename_form),
            ("הסרת שחקנים", self.removal_list),
            ("ניהול מנהלים", self.manager_list),
            ("מחיקת הליגה", self.delete_confirmation),
            ("סגירה", self.close_dialog),
        ):
            self.button(self.dialog, title, command).pack(fill="x", padx=22, pady=5)

    def submit_setting(self, kind, *args):
        if self.can_manage and self.code and not self.busy:
            self.request(kind, self.code, *args)

    def rename_form(self):
        self.settings_panel("שינוי שם הליגה")
        self.label(self.dialog, "אפשר לשנות את שם הליגה פעם ב־24 שעות.", 13, self.MUTED).pack(pady=5)
        entry = Entry(self.dialog, width=340, justify="right")
        entry.insert(0, self.heading.cget("text"))
        entry.pack(pady=8)
        entry.focus_set()
        self.button(self.dialog, "שמירת השם", lambda: self.submit_setting("rename_league", entry.get()), True).pack(pady=4)
        self.button(self.dialog, "חזרה", self.settings_menu).pack(pady=4)

    def removal_list(self):
        self.settings_panel("בחירת שחקן להסרה")
        self.button(self.dialog, "חזרה", self.settings_menu).pack(side="bottom", pady=4)
        members = ctk.CTkScrollableFrame(self.dialog, fg_color=self.INK)
        members.pack(fill="both", expand=True, padx=14, pady=4)
        if not self.removable_members:
            self.label(members, "אין משתתפים שאפשר להסיר", 14, self.MUTED).pack(pady=12)
        for member in self.removable_members:
            self.button(members, f"{member['team_name']} ({member['username']})",
                        lambda selected=member: self.removal_confirmation(selected)).pack(fill="x", pady=3)

    def manager_list(self):
        self.settings_panel("ניהול מנהלים")
        self.button(self.dialog, "חזרה", self.settings_menu).pack(side="bottom", pady=4)
        members = ctk.CTkScrollableFrame(self.dialog, fg_color=self.INK)
        members.pack(fill="both", expand=True, padx=14, pady=4)
        for member in self.management_members:
            row = ctk.CTkFrame(members, fg_color=self.PANEL)
            row.pack(fill="x", pady=3)
            self.label(row, f"{member['team_name']} ({member['username']})", 13, wraplength=205).pack(side="right", padx=7)
            title = "הסר ניהול" if member["is_manager"] else "הוסף מנהל"
            self.button(row, title, lambda selected=member: self.manager_confirmation(selected)).pack(side="left", padx=4)

    def manager_confirmation(self, member):
        grant = not member["is_manager"]
        self.settings_panel("הוספת מנהל" if grant else "הסרת הרשאת מנהל")
        self.label(self.dialog, member["team_name"], 16, bold=True).pack(pady=5)
        description = ("למנהל החדש תהיה גישה לכל פעולות הניהול, כולל שינוי הרשאות והסרת משתתפים."
                       if grant else "המשתתף יישאר בליגה.")
        self.label(self.dialog, description, 14, self.MUTED, wraplength=355, justify="right").pack(pady=10)
        self.button(self.dialog, "אישור",
                    lambda: self.submit_setting("set_league_manager", member["username"], grant), True).pack(pady=4)
        self.button(self.dialog, "ביטול", self.manager_list).pack(pady=4)

    def removal_confirmation(self, member):
        self.settings_panel("הסרת משתתף מהליגה")
        self.label(self.dialog, member["team_name"], 16, bold=True, wraplength=360).pack(pady=5)
        self.label(self.dialog, "רשום סיבת הוצאה (אפשר להשאיר ריק)", 14, self.MUTED).pack(pady=5)
        reason = Entry(self.dialog, width=340, justify="right")
        reason.pack(pady=6)
        reason.focus_set()
        self.label(self.dialog, "המשתתף יוכל לחזור לאחר 24 שעות.", 13, self.MUTED).pack(pady=5)
        self.button(self.dialog, "אישור הוצאה",
                    lambda: self.submit_setting("remove_league_member", member["username"], reason.get()), True).pack(pady=4)
        self.button(self.dialog, "ביטול", self.removal_list).pack(pady=4)

    def delete_confirmation(self):
        self.settings_panel("למחוק את הליגה?")
        self.label(self.dialog, "המחיקה תוציא את כל המשתתפים מהליגה ותפנה את שמה. לא ניתן לבטל את המחיקה.",
                   15, "#FFB0A8", wraplength=355, justify="right").pack(padx=14, pady=10)
        self.button(self.dialog, "כן, למחוק את הליגה", lambda: self.submit_setting("delete_league"), True).pack(pady=5)
        self.button(self.dialog, "ביטול", self.settings_menu).pack(pady=5)

    def form(self, kind):
        if self.busy:
            return
        self.close_menu()
        self.dialog = ctk.CTkToplevel(self)
        self.dialog.protocol("WM_DELETE_WINDOW", self.close_dialog)
        create = kind == "create_league"
        self.dialog.title("יצירת ליגה" if create else "הצטרפות לליגה")
        self.dialog.geometry("380x210" if create else "380x250")
        self.dialog.transient(self.winfo_toplevel())
        self.dialog.grab_set()
        self.label(self.dialog, "שם הליגה" if create else "קוד הזמנה", 20, bold=True).pack(pady=(20, 8))
        entry = Entry(self.dialog, width=300, height=38, justify="right" if create else "left")
        entry.pack(pady=5)
        self.form_status = self.label(self.dialog, "", 13, "#FFB0A8")
        self.form_status.pack()

        if not create:
            def paste_code(_event=None):
                try:
                    code = self.dialog.clipboard_get().strip()
                except tk.TclError:
                    code = ""
                if code:
                    entry.delete(0, "end")
                    entry.insert(0, code)
                    self.form_status.configure(text="")
                    entry.focus_set()
                else:
                    self.form_status.configure(text="אין קוד הזמנה להדבקה")
                return "break"

            windows = entry.tk.call("tk", "windowingsystem") == "win32"

            def paste_shortcut(event):
                if event.keysym.lower() == "v" or (windows and event.keycode == 86):
                    return paste_code()

            entry.bind("<Control-KeyPress>", paste_shortcut)
            self.button(self.dialog, "הדבק קוד", paste_code).pack(pady=2)

        def submit():
            if not self.busy:
                self.request(kind, entry.get().strip())
        self.button(self.dialog, "יצירה" if create else "הצטרפות", submit, True).pack(pady=8)
        entry.focus_set()

    def receive(self, kind, response):
        if kind == "league_table" and response.get("league_unavailable") and self.code == self.pending_code:
            self.select(None)
            return
        if not response["ok"]:
            self.status.configure(text=response.get("error", "הבקשה נכשלה"), text_color="#FFB0A8")
            if self.dialog is not None and self.dialog.winfo_exists():
                self.form_status.configure(text=response.get("error", "הבקשה נכשלה"))
            return
        self.status.configure(text="")
        if kind in ("rename_league", "remove_league_member", "delete_league", "set_league_manager"):
            self.close_dialog()
            self.select(None if kind == "delete_league" else self.code)
            return
        if kind in ("create_league", "join_league"):
            self.close_dialog()
            self.select(response["league"]["invite_code"])
        elif kind == "list_leagues":
            if self.menu is None:
                return
            for league in response["leagues"]:
                self.button(self.menu_rows, league["name"], lambda code=league["invite_code"]: self.select(code)).pack(fill="x", pady=4)
            if response["next_offset"] is not None:
                def more():
                    if not self.busy:
                        button.destroy()
                        self.request("list_leagues", response["next_offset"])
                button = self.button(self.menu_rows, "ליגות נוספות", more)
                button.pack(fill="x", pady=4)
        elif kind in ("league_table", "global_table"):
            self.render(response)

    def render(self, data):
        self.code = self.pending_code
        self.offset = self.pending_offset
        self.has_next = data["next_offset"] is not None
        self.can_manage = bool(self.code and data.get("can_manage"))
        self.removable_members = data.get("removable_members", [])
        self.management_members = data.get("management_members", [])
        self.statistics = data.get("statistics")
        self.set_busy(False)
        self.heading.configure(text=data["name"])
        self.heading.configure(cursor="hand2" if self.statistics else "")
        self.league_total.configure(text=f"{data['total_points']} נקודות לליגה" if self.code and "total_points" in data else "")
        if self.can_manage:
            self.settings_button.grid()
        else:
            self.settings_button.grid_remove()
        self.invite.configure(text=f"קוד הזמנה: {self.code}  |  העתקה" if self.code else "")
        viewer = data["viewer"]
        self.summary.configure(text=f"הדירוג שלי  #{viewer['rank']}    |    {viewer['points']} נקודות" if viewer else "")
        for widget in self.body.winfo_children():
            widget.destroy()
        self.expanded = None
        self.latest_round = data["latest_round"]
        rows = data["standings"]
        podium_cards = {}
        if self.offset == 0:
            podium = ctk.CTkFrame(self.body, fg_color="transparent")
            podium.pack(fill="x", pady=(6, 10))
            for index in (1, 0, 2):
                podium.grid_columnconfigure({1: 2, 0: 1, 2: 0}[index], weight=1, uniform="podium")
                if index >= len(rows):
                    continue
                row = rows[index]
                color = (self.ACID, "#CBD5DE", "#F6A34A")[index]
                card = ctk.CTkFrame(podium, fg_color=self.PANEL, corner_radius=0, border_width=1, border_color=color if index == 0 else self.LINE)
                card.grid(row=0, column={1: 2, 0: 1, 2: 0}[index], sticky="nsew", padx=5)
                podium_cards[row["username"]] = card
                self.label(card, f"#{row['rank']}   {row['team_name']}", 17, color, True).pack(anchor="e", padx=12, pady=(8, 0))
                self.label(card, row["username"], 13, self.MUTED).pack(anchor="e", padx=12)
                if row.get("is_manager"):
                    self.label(card, "מנהל הליגה", 13, self.MANAGER_GREEN, True).pack(anchor="e", padx=12)
                self.label(card, str(row["points"]), 28, color, True).pack(anchor="w", padx=14)
                self.label(card, "נקודות מצטברות", 12, self.MUTED).pack(anchor="w", padx=14, pady=(0, 6))
        self.table_row(("פער מהמוביל", "סה״כ נקודות", "קבוצה ומאמן", "דירוג"), heading=True)
        for row in rows:
            gap = data["leader_points"] - row["points"]
            line = self.table_row(("מוביל" if gap == 0 else f"-{gap}", str(row["points"]), row["team_name"], f"#{row['rank']}"),
                           row=row, own=viewer is not None and row["username"] == viewer["username"])
            if row["username"] in podium_cards:
                self.bind_row(podium_cards[row["username"]], lambda event, line=line, row=row: self.toggle_details(line, row))
        if not rows:
            self.label(self.body, "אין משתתפים להצגה", 16, self.MUTED).pack(pady=30)

    def open_statistics(self):
        if self.busy or not self.statistics or self.dialog is not None:
            return
        self.dialog = ctk.CTkToplevel(self)
        self.dialog.title("סטטיסטיקות הליגה")
        self.dialog.geometry("790x660")
        self.dialog.transient(self.winfo_toplevel())
        self.dialog.protocol("WM_DELETE_WINDOW", self.close_dialog)
        self.dialog.bind("<Escape>", lambda _event: self.close_dialog())
        self.label(self.dialog, self.heading.cget("text"), 24, bold=True).pack(pady=(12, 5))
        self.button(self.dialog, "סגור", self.close_dialog).pack(side="bottom", pady=8)
        body = ctk.CTkScrollableFrame(self.dialog, fg_color=self.INK)
        body.pack(fill="both", expand=True, padx=12, pady=6)
        rounds = self.statistics["rounds"]

        def extreme(select):
            if not rounds:
                return "—"
            points = select(row["total"] for row in rounds)
            numbers = ", ".join(str(row["round"]) for row in rounds if row["total"] == points)
            return f"{numbers} ({points} נק׳)"

        summary = ctk.CTkFrame(body, fg_color=self.PANEL)
        summary.pack(fill="x", pady=(0, 8))
        for column, (label, value) in enumerate((
            ("המחזור החלש ביותר", extreme(min)), ("המחזור הטוב ביותר", extreme(max)),
            ("מייסד הליגה", self.statistics["founder"]),
        )):
            summary.grid_columnconfigure(column, weight=1, uniform="league_stats")
            self.label(summary, label, 13, self.MUTED).grid(row=0, column=column, pady=(8, 0), padx=6)
            self.label(summary, value, 16, self.ACID, True, wraplength=210).grid(row=1, column=column, pady=(0, 8), padx=6)
        self.label(body, "הנתונים לפי ההרכבים שננעלו למשתתפים הנוכחיים ולפי התוצאות שנקלטו.", 13, self.MUTED).pack(pady=4)
        if rounds:
            self.statistics_chart(body, rounds, "מקום ראשון בכל מחזור", "leader_points")
            self.statistics_chart(body, rounds, "סך נקודות הליגה בכל מחזור", "total")
        else:
            self.label(body, "עדיין אין מחזורים עם ניקוד לליגה", 15, self.MUTED).pack(pady=26)
        self.dialog.grab_set()

    def statistics_chart(self, parent, rounds, title, metric):
        card = ctk.CTkFrame(parent, fg_color=self.PANEL)
        card.pack(fill="x", pady=5)
        self.label(card, title, 17, self.WHITE, True).pack(anchor="e", padx=14, pady=5)
        graph = tk.Canvas(card, bg=self.PANEL, height=150, highlightthickness=0)
        graph.pack(fill="x", padx=10)
        detail = self.label(card, "", 13, self.MUTED, wraplength=680)
        detail.pack(pady=(2, 6))

        def select(row):
            leaders = " · ".join(f"{item['team_name']} ({item['username']})" for item in row["leaders"])
            text = f"מחזור {row['round']} · {row[metric]} נקודות"
            if metric == "leader_points":
                text += f" · {leaders}"
            detail.configure(text=text)

        def draw(event):
            graph.delete("all")
            width, height = event.width, event.height
            values = [row[metric] for row in rounds]
            low, high = min(0, *values), max(0, *values)
            chart_height = height - 45
            first, last = rounds[0]["round"], rounds[-1]["round"]
            coords = [
                (width / 2 if first == last else 28 + (width - 56) * (row["round"] - first) / (last - first),
                 15 + chart_height * (high - row[metric]) / max(1, high - low))
                for row in rounds
            ]
            zero = 15 + chart_height * high / max(1, high - low)
            graph.create_line(24, zero, width - 24, zero, fill=self.LINE)
            color = "#73C6FF" if metric == "leader_points" else self.ACID
            for (x1, y1), (x2, y2), previous, following in zip(coords, coords[1:], rounds, rounds[1:]):
                if following["round"] == previous["round"] + 1:
                    graph.create_line(x1, y1, x2, y2, fill=color, width=2)
            stride = max(1, (len(rounds) + 15) // 16)
            for index, ((x, y), row) in enumerate(zip(coords, rounds)):
                tag = f"round-{index}"
                graph.create_oval(x - 5, y - 5, x + 5, y + 5, fill=color, outline=self.INK, tags=tag)
                if index % stride == 0:
                    graph.create_text(x, height - 13, text=str(row["round"]), fill=self.MUTED, tags=tag)
                    graph.create_text(x, y - 11, text=str(row[metric]), fill=color, tags=tag)
                graph.tag_bind(tag, "<Button-1>", lambda _event, selected=row: select(selected))
                graph.tag_bind(tag, "<Enter>", lambda _event, selected=row: select(selected))

        graph.bind("<Configure>", draw)
        select(rounds[-1])

    def table_row(self, values, heading=False, own=False, row=None):
        line = ctk.CTkFrame(self.body, fg_color=self.INK if heading else self.PANEL,
                            corner_radius=0, border_width=0 if heading else 1,
                            border_color=self.ACID if own else self.LINE)
        line.pack(fill="x", pady=4, padx=4)
        for index, value in enumerate(values):
            line.grid_columnconfigure(index, weight=3 if index == 2 else 1, uniform="table")
            if index == 2 and row is not None:
                identity = ctk.CTkFrame(line, fg_color="transparent")
                identity.grid(row=0, column=index, sticky="ew", padx=12, pady=10)
                self.label(identity, value, 19, bold=True, anchor="e", wraplength=330).pack(fill="x")
                self.label(identity, f"מאמן: {row['username']}   ▾", 13, self.MUTED, anchor="e").pack(fill="x")
                if row.get("is_manager"):
                    self.label(identity, "מנהל הליגה", 13, self.MANAGER_GREEN, True, anchor="e").pack(fill="x")
            else:
                self.label(line, value, 13 if heading else 19,
                           self.MUTED if heading else self.ACID if index in (1, 3) else self.WHITE,
                           not heading, anchor="e" if heading and index == 2 else "center").grid(row=0, column=index, sticky="ew", padx=8, pady=6 if heading else 12)
        if row is not None:
            self.bind_row(line, lambda event: self.toggle_details(line, row))
        return line

    def bind_row(self, widget, callback):
        widget.bind("<Button-1>", callback, add="+")
        widget.configure(cursor="hand2")
        for child in widget.winfo_children():
            if isinstance(child, (ctk.CTkFrame, ctk.CTkLabel)):
                self.bind_row(child, callback)

    def toggle_details(self, line, row):
        if self.expanded is not None:
            previous, details = self.expanded
            details.destroy()
            self.expanded = None
            if previous is line:
                return
        details = ctk.CTkFrame(self.body, fg_color="#121D2D", border_width=1,
                               border_color=self.LINE, corner_radius=0)
        details.pack(fill="x", padx=4, pady=(0, 8), after=line)
        round_title = f"נקודות במחזור {self.latest_round}" if self.latest_round is not None else "נקודות במחזור"
        for index, (title, value) in enumerate((
            ("מחזורים עם ניקוד", row["rounds_counted"]),
            ("ממוצע נקודות למחזור", row["average_points"]),
            (round_title, row["round_points"]),
        )):
            details.grid_columnconfigure(index, weight=1, uniform="details")
            self.label(details, title, 13, self.MUTED).grid(row=0, column=index, pady=(10, 0))
            display = "—" if value is None else f"{value:g}"
            self.label(details, display, 24, self.ACID, True).grid(row=1, column=index, pady=(0, 10))
        self.expanded = (line, details)
