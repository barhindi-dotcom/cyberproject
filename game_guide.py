"""In-app Fantasy XI rules and getting-started guide."""

import customtkinter as ctk

from ai_context import game_rules
from database import PRIVATE_LEAGUE_LIMIT
from hebrew_ui import Button, Label


class GameGuide(ctk.CTkToplevel):
    INK = "#101626"
    PANEL = "#182435"
    LINE = "#344359"
    ACCENT = "#DFEF45"
    TEXT = "#F7F2E4"
    MUTED = "#ADB9C9"

    def __init__(self, parent):
        super().__init__(parent)
        self.title("חוקי המשחק | Fantasy XI")
        self.transient(parent)
        scale = self._get_window_scaling()
        screen_width, screen_height = self.winfo_screenwidth(), self.winfo_screenheight()
        width = min(790, int((screen_width - 32) / scale))
        height = min(650, int((screen_height - 100) / scale))
        self.minsize(min(560, width), min(420, height))
        x = max(0, int((screen_width - width * scale) / 2))
        y = max(0, int((screen_height - height * scale - 48) / 2))
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.configure(fg_color=self.INK)
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Escape>", lambda _event: self.destroy())
        self.rules = game_rules()

        header = ctk.CTkFrame(self, fg_color=self.PANEL, corner_radius=0)
        header.pack(fill="x")
        self.label(header, "חוקי המשחק", 27, bold=True).pack(side="right", padx=18, pady=12)
        self.button(header, "סגור", self.destroy).pack(side="left", padx=14)
        navigation = ctk.CTkFrame(self, fg_color="transparent")
        navigation.pack(fill="x", padx=14, pady=8)
        self.tabs = []
        navigation.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="guide_tabs")
        for index, (title, render) in enumerate((
            ("איך משחקים", self.show_intro),
            ("הרכב והעברות", self.show_lineup),
            ("טבלת ניקוד", self.show_scoring),
            ("ליגות ותוצאות", self.show_leagues),
        )):
            button = self.button(navigation, title, lambda page=render: self.select(page))
            button.grid(row=0, column=3 - index, sticky="ew", padx=3)
            self.tabs.append((button, render))
        self.body = ctk.CTkScrollableFrame(self, fg_color=self.INK, scrollbar_button_color=self.LINE)
        self.body.pack(fill="both", expand=True, padx=14, pady=(0, 12))
        self.select(self.show_intro)
        self.wait_visibility()
        self.grab_set()

    def button(self, parent, title, command):
        return Button(parent, text=title, command=command, width=80, height=34,
                      fg_color=self.PANEL, hover_color=self.LINE, text_color=self.TEXT)

    def label(self, parent, text, size=15, *, bold=False, color=None, **kwargs):
        return Label(parent, text=text, font=("Segoe UI", size, "bold" if bold else "normal"),
                     text_color=color or self.TEXT, **kwargs)

    def select(self, page):
        for child in self.body.winfo_children():
            child.destroy()
        for button, render in self.tabs:
            active = render == page
            button.configure(fg_color=self.ACCENT if active else self.PANEL,
                             hover_color="#C9DA30" if active else self.LINE,
                             text_color=self.INK if active else self.TEXT)
        page()
        self.body._parent_canvas.yview_moveto(0)

    def section(self, title, *paragraphs):
        card = ctk.CTkFrame(self.body, fg_color=self.PANEL, corner_radius=6)
        card.pack(fill="x", pady=5)
        self.label(card, title, 21, bold=True, color=self.ACCENT).pack(anchor="e", padx=16, pady=(12, 6))
        labels = []
        for paragraph in paragraphs:
            label = self.label(card, paragraph, anchor="e", justify="right", wraplength=460)
            label.pack(fill="x", padx=16, pady=(0, 10))
            labels.append(label)
        if labels:
            def reflow(event):
                width = max(120, event.width / card._get_widget_scaling() - 36)
                for label in labels:
                    label.configure(wraplength=width)

            card.bind("<Configure>", reflow)
        return card

    def table(self, card, headers, rows):
        grid = ctk.CTkFrame(card, fg_color="transparent")
        grid.pack(fill="x", padx=12, pady=(0, 12))
        for row_number, values in enumerate((headers, *rows)):
            for column, value in enumerate(reversed(values)):
                grid.grid_columnconfigure(column, weight=1)
                label = self.label(grid, str(value), 13, bold=row_number == 0,
                                   color=self.ACCENT if row_number == 0 else self.TEXT,
                                   wraplength=210 if column == len(values) - 1 else 145)
                label.configure(fg_color=self.LINE if row_number == 0 else self.PANEL)
                label.grid(row=row_number, column=column, sticky="nsew", padx=1, pady=2, ipadx=3, ipady=3)

    def show_intro(self):
        lineup = self.rules["lineup"]
        self.section("ברוכים הבאים ל־Fantasy XI", self.rules["game"],
                     "המטרה היא לצבור כמה שיותר נקודות לאורך העונה ולהתקדם בדירוג הליגה הכללית והליגות הפרטיות.")
        self.section("מתחילים לשחק",
                     f"במסך ההרכב בוחרים {lineup['size']} שחקנים בתקציב התחלתי של "
                     f"{lineup['starting_budget_millions']} מיליון ובוחרים קפטן.",
                     "לוחצים על ״שמירת הרכב״ לפני סגירת החלון. אחרי שהמשחקים מסתיימים אפשר לעקוב "
                     "אחר התוצאות, הניקוד והדירוג במסכים המתאימים.")
        self.section("עזרה בבחירת שחקנים",
                     "בפרופיל שחקן אפשר לבדוק סטטיסטיקות, ניקוד לפי מחזור ואת מדד ההמלצה והפירוט שלו. "
                     "אפשר גם לשאול את הסקאוטר על חוקי המשחק או לבקש עזרה בבניית ההרכב.")

    def show_lineup(self):
        lineup = self.rules["lineup"]
        card = self.section("בחירת ההרכב",
                            f"בוחרים {lineup['size']} שחקנים, עד {lineup['max_players_per_club']} מאותו מועדון. "
                            "כל השחקנים שבוחרים הם חלק מההרכב.")
        names = {"GK": "שוער", "DEF": "הגנה", "MID": "קישור", "FWD": "התקפה"}
        self.table(card, ("עמדה", "מספר שחקנים"),
                   [(names[position], low if low == high else f"{low}–{high}")
                    for position, (low, high) in lineup["positions"].items()])
        self.section("קפטן", lineup["captain"])
        self.section("חלון העברות", self.rules["transfers"],
                     "הטיימר במסך הבית מציג מתי החלון ייסגר או ייפתח. "
                     "הניקוד מחושב לפי ההרכב שננעל באותו מחזור.")
        self.section("שינויי מחיר", self.rules["pricing"])

    def show_scoring(self):
        scores = self.rules["scoring"]
        positions = ("GK", "DEF", "MID", "FWD")
        card = self.section("שערים, בישולים ושער נקי", scores["clean_sheet"]["condition"])
        self.table(card, ("אירוע", "שוער", "הגנה", "קישור", "התקפה"),
                   [(label, *(scores[key][position] for position in positions))
                    for key, label in (("goal", "שער"), ("assist", "בישול"), ("clean_sheet", "שער נקי"))])
        card = self.section("דקות, בונוסים והפחתות", scores["second_yellow"],
                            "שחקן שסחט פנדל וגם כבש אותו מקבל גם ניקוד על השער וגם על הסחיטה.")
        self.table(card, ("אירוע", "נקודות"), (
            ("פחות מ־60 דקות", "0"), ("60–89 דקות", "+1"), ("90 דקות", "+2"),
            ("שלושער או יותר באותו משחק", "+3"), ("כל 3 הצלות לשוער", "+1"),
            ("סחיטת פנדל", "+2"), ("ניצחון עם לפחות 60 דקות", "+1"),
            ("שער עצמי", f"{scores['own_goal']:+d}"), ("כרטיס צהוב", f"{scores['yellow']:+d}"),
            ("כרטיס אדום", f"{scores['red']:+d}"),
        ))
        self.section("ציון משחק וספיגות", scores["rating"], scores["conceded"])

    def show_leagues(self):
        self.section("הליגה הכללית והליגות הפרטיות",
                     "כל המשתתפים מופיעים בליגה הכללית. כדי להתחרות עם חברים אפשר ליצור ליגה פרטית "
                     "או להצטרף בעזרת קוד הזמנה.",
                     f"בליגה פרטית יכולים להשתתף עד {PRIVATE_LEAGUE_LIMIT} משתמשים, כולל המנהלים. "
                     "לחיצה על שם הליגה פותחת את הסטטיסטיקות שלה.")
        self.section("איפה רואים את הניקוד?",
                     "במסך התוצאות בוחרים מחזור ורואים את תוצאות המשחקים ואת ניקוד שחקני ההרכב. "
                     "בפרופיל השחקן לוחצים על ״ניקוד מחזור״ כדי לראות כמה נקודות קיבל ועל מה.",
                     "אם נתון עדיין חסר או ממתין לאימות, ייתכן שהניקוד יתעדכן לאחר קליטת הנתונים.")
