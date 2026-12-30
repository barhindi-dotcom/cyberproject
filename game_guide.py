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
            ("איך מחושב הניקוד", self.show_scoring),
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

    def show_intro(self):
        lineup = self.rules["lineup"]
        self.section(
            "איך צוברים נקודות?",
            "ב־Fantasy XI מרכיבים קבוצה משחקני ליגת העל. הניקוד שלכם תלוי במה ששחקני ההרכב עושים "
            "במשחקים האמיתיים. אם אחד מהם מבקיע, למשל, השער מוסיף נקודות לקבוצה שלכם. "
            "ככל שתצברו יותר נקודות לאורך העונה, תוכלו לעלות בדירוג.",
        )
        self.section(
            "שמירת ההרכב הראשון",
            f"פתחו את מסך ההרכב ובחרו {lineup['size']} שחקנים בתקציב התחלתי של "
            f"{lineup['starting_budget_millions']} מיליון. בחרו קפטן ולחצו על ״שמירת הרכב״ לפני שחלון ההעברות נסגר. "
            "אחרי שהמשחקים מתחילים, אפשר לעקוב אחר הניקוד במסך התוצאות.",
        )
        self.section(
            "איך בוחרים שחקן?",
            "לחצו על שחקן כדי לראות כמה דקות הוא שיחק וכמה נקודות צבר בכל מחזור. "
            "בפרופיל שלו תוכלו גם לפתוח את פירוט מדד ההמלצה ולראות ממה מורכב הציון. "
            "אם אתם מתלבטים בין שחקנים או רוצים להבין חוק מסוים, אפשר לשאול את הסקאוטר.",
        )

    def show_lineup(self):
        lineup = self.rules["lineup"]
        positions = lineup["positions"]
        defenders, midfielders, forwards = (positions[key] for key in ("DEF", "MID", "FWD"))
        self.section(
            "בחירת ההרכב",
            f"בכל הרכב יש שוער אחד. לפי המערך שתבחרו, תוכלו לשבץ בין {defenders[0]} ל־{defenders[1]} שחקני הגנה, "
            f"בין {midfielders[0]} ל־{midfielders[1]} קשרים ובין {forwards[0]} ל־{forwards[1]} חלוצים. "
            f"בסך הכול בוחרים {lineup['size']} שחקנים, עם עד {lineup['max_players_per_club']} מאותו מועדון.",
        )
        self.section(
            "בחירת קפטן",
            "בוחרים את הקפטן מבין שחקני ההרכב. הניקוד שלו מוכפל. אם הקפטן צבר 6 נקודות, "
            "לקבוצה ייספרו 12. אם הוא קיבל מינוס נקודה, לקבוצה ייספרו מינוס 2.",
        )
        self.section(
            "מתי אפשר להחליף שחקנים?",
            "ההרכב ננעל 24 שעות לפני המשחק הראשון של המחזור. ההרכב שנשמר עד אז הוא זה שיקבע את הניקוד שלכם "
            "לאותו מחזור. חלון ההעברות נפתח שוב שעתיים אחרי סיום המחזור, ובמסך הבית אפשר לראות כמה זמן נשאר "
            "עד לפתיחה או לסגירה.",
            "כשמוציאים שחקן מההרכב, מחירו העדכני חוזר לקופה. ברכישת שחקן חדש משלמים את המחיר שמופיע באותו רגע בשוק ההעברות.",
        )
        self.section(
            "איך מחיר שחקן משתנה?",
            "אם שחקן צבר יותר מ־7 נקודות במחזור הנוכחי וגם באחד מארבעת המחזורים שקדמו לו, "
            "מחירו עולה ב־0.1 מיליון. אם הוא קיבל מינוס 5 נקודות או פחות במחזור הנוכחי "
            "וגם באחד מארבעת הקודמים, מחירו יורד ב־0.1 מיליון.",
            "אותו כלל חל בכל העמדות, לפי הניקוד לפני כפל הקפטן. אחרי שינוי מחיר, סופרים רק מחזורים חדשים "
            "לצורך השינוי הבא באותו כיוון.",
        )

    def show_scoring(self):
        scores = self.rules["scoring"]
        goal, assist, clean = (scores[key] for key in ("goal", "assist", "clean_sheet"))
        self.section(
            "שערים ובישולים",
            f"שער של שוער שווה {goal['GK']} נקודות, שער של שחקן הגנה שווה {goal['DEF']}, "
            f"ושער של קשר או חלוץ שווה {goal['MID']}. בישול של שוער או שחקן הגנה שווה {assist['GK']} נקודות, "
            f"ובישול של קשר או חלוץ שווה {assist['MID']}. מי שכובש לפחות שלושה שערים באותו משחק מקבל בונוס של 3 נקודות.",
            "סחיטת פנדל מזכה ב־2 נקודות. אם השחקן שסחט את הפנדל גם כבש אותו, הוא מקבל את הנקודות על שתי הפעולות.",
        )
        self.section(
            "דקות משחק וניצחון",
            "משחק של 60 עד 89 דקות מזכה בנקודה אחת. על 90 דקות מקבלים 2 נקודות בסך הכול. "
            "מי ששיחק פחות מ־60 דקות מקבל אפס נקודות על דקות המשחק, ועדיין יכול לצבור נקודות על פעולות כמו שער או בישול. "
            "אם הקבוצה ניצחה והשחקן שיחק לפחות 60 דקות, מתווספת נקודה על הניצחון.",
        )
        self.section(
            "שער נקי, הצלות וספיגות",
            "שער נקי הוא משחק שבו הקבוצה לא ספגה. כדי לקבל עליו נקודות, השחקן צריך לשחק לפחות 60 דקות. "
            f"שוער מקבל {clean['GK']} נקודות, שחקן הגנה מקבל {clean['DEF']} וקשר מקבל {clean['MID']}. "
            "שוער מקבל גם נקודה על כל שלוש הצלות.",
            "לשוער ולשחקני ההגנה, שתי ספיגות מורידות נקודה, שלוש ספיגות מורידות 2 וארבע ספיגות או יותר "
            "מורידות 3. בחישוב הזה סופרים רק שערים שהקבוצה ספגה בזמן שהשחקן היה על המגרש.",
        )
        self.section(
            "כרטיסים ושער עצמי",
            f"כרטיס צהוב מוריד {abs(scores['yellow'])} נקודה, כרטיס אדום מוריד {abs(scores['red'])} נקודות "
            f"ושער עצמי מוריד {abs(scores['own_goal'])} נקודות. במקרה של הרחקה בצהוב שני, "
            "עונש האדום כולל את ההרחקה כולה.",
        )
        self.section(
            "ציון השחקן במשחק",
            "ציון המשחק משפיע על הניקוד רק אם השחקן שיחק לפחות 45 דקות. ציון נמוך מ־6 מוריד 2 נקודות, "
            "וציון מ־6 ועד פחות מ־7 משאיר את הניקוד כפי שהוא. ציון מ־7 ועד פחות מ־8 מוסיף נקודה. "
            "מ־8 ועד פחות מ־9 מקבלים 2 נקודות, ומ־9 ומעלה מקבלים 3.",
        )

    def show_leagues(self):
        self.section(
            "איך מתחרים עם חברים?",
            "כל המשתתפים מדורגים בליגה הכללית. כדי לשחק עם חברים, פתחו את ״הליגות שלי״ וצרו ליגה פרטית "
            f"או הצטרפו לליגה עם קוד הזמנה. אפשר לצרף עד {PRIVATE_LEAGUE_LIMIT} משתתפים, כולל המנהלים.",
            "לחצו על שם הליגה הפרטית כדי לראות מי הוביל בכל מחזור וכמה נקודות צברו כל חברי הליגה יחד.",
        )
        self.section(
            "איפה רואים את הניקוד?",
            "במסך ״תוצאות״ בחרו מחזור כדי לראות את תוצאות המשחקים ואת הנקודות של שחקני ההרכב שלכם. "
            "אם תרצו להבין איך שחקן מסוים קיבל את הניקוד שלו, פתחו את הפרופיל שלו ולחצו על ״ניקוד מחזור״.",
            "לפעמים התוצאה כבר מופיעה אבל נתוני השחקנים עדיין נקלטים או נבדקים. כשהנתונים יאומתו, "
            "הניקוד עשוי להתעדכן.",
        )
