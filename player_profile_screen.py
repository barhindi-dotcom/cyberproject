"""Hebrew player-profile dialog in the Fantasy XI desktop interface."""

from datetime import datetime
from math import sqrt
import tkinter as tk

import customtkinter as ctk

from hebrew_ui import Button, Label, SegmentedButton, rtl_text

from client import player_club, player_name, read_players
from recommendation_display import recommendation_text
from recommendation_rating import SCALE_END, SCALE_START, convert_rating, opponent_ease_at_rank
from player_profile import STAT_GROUPS


class PlayerProfileDialog(ctk.CTkToplevel):
    INK = "#101626"
    PANEL = "#182435"
    LINE = "#344359"
    ACID = "#DFEF45"
    WHITE = "#F7F2E4"
    MUTED = "#ADB9C9"
    HEADER = "#101F2F"
    METER_COLORS = ((232, 51, 38), (255, 111, 24), (238, 185, 14), (172, 196, 16), (12, 93, 67))
    POSITIONS = {"GK": "שוער", "DEF": "מגן", "MID": "קשר", "FWD": "חלוץ"}

    def __init__(self, parent, player, close, refresh, actions=(), *, show_calculation=False):
        super().__init__(parent)
        self.player_id = player["player_id"]
        self.player = player
        self.title(player_name(player) + " | Fantasy XI")
        self.geometry("850x670")
        self.minsize(650, 520)
        self.configure(fg_color=self.INK)
        self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", close)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        header = ctk.CTkFrame(self, fg_color=self.HEADER, corner_radius=14, border_width=1, border_color=self.LINE)
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 10))
        header.grid_columnconfigure(1, weight=1)
        price = ctk.CTkFrame(header, fg_color="#0B1420", corner_radius=12, border_width=1, border_color=self.LINE)
        price.grid(row=0, column=0, rowspan=2, padx=16, pady=14, sticky="ns")
        self.label(price, "מחיר פנטזי", 12, self.MUTED).pack(padx=18, pady=(9, 0))
        self.price_label = self.label(price, f"{player['price_millions']:g}M", 30, self.ACID, True)
        self.price_label.pack(padx=18, pady=(0, 10))
        self.label(header, player_name(player), 31, bold=True, anchor="e").grid(row=0, column=1, sticky="ew", padx=18, pady=(15, 0))
        detail = f"{player_club(player)}  ·  {self.POSITIONS.get(player['position'], player['position'])}"
        self.player_detail = self.label(header, detail, 15, self.MUTED, anchor="e")
        self.player_detail.grid(row=1, column=1, sticky="ew", padx=18, pady=(0, 15))
        self.label(header, "מדד המלצה", 17, bold=True, anchor="e").grid(
            row=2, column=0, columnspan=2, sticky="ew", padx=18)
        self.recommendation_meter = tk.Canvas(header, height=92, bg=self.HEADER, highlightthickness=0)
        self.recommendation_score = None
        self.recommendation_calculation = None
        self._show_calculation_on_load = show_calculation
        self.recommendation_meter.grid(row=3, column=0, columnspan=2, sticky="ew", padx=18)
        self.recommendation_meter.bind("<Configure>", self.draw_recommendation_meter)
        self.recommendation_meter.bind("<Button-1>", self.show_recommendation_calculation)
        self.calculation_button = self.button(header, "איך חושב הציון?", self.show_recommendation_calculation)
        self.calculation_button.grid(row=2, column=0, sticky="w", padx=18)
        self.calculation_button.configure(state="disabled")
        self.recommendation = self.label(header, recommendation_text(None), 15, self.ACID, anchor="e",
                                         wraplength=560, justify="right")
        self.recommendation.grid(row=4, column=0, columnspan=2, sticky="ew", padx=18, pady=(4, 13))
        header.bind("<Configure>", lambda event: self.recommendation.configure(
            wraplength=max(120, event.width / header._get_widget_scaling() - 42)), add="+")
        self.status = self.label(self, "טוען נתוני שחקן…", 14, self.MUTED, anchor="e", wraplength=780, justify="right")
        self.status.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 5))
        self.body = ctk.CTkScrollableFrame(self, fg_color=self.INK, corner_radius=0, scrollbar_button_color=self.LINE)
        self.body.grid(row=2, column=0, sticky="nsew", padx=16, pady=(0, 8))
        self.body.grid_columnconfigure((0, 1), weight=1, uniform="sections")

        footer = ctk.CTkFrame(self, fg_color=self.PANEL, corner_radius=0)
        footer.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 16))
        self.button(footer, "סגור", close).pack(side="left", padx=(9, 4), pady=10)
        self.refresh_button = self.button(footer, "רענון נתונים", refresh)
        self.refresh_button.pack(side="left", padx=4, pady=10)
        self.round_points = None
        self.points_button = self.button(footer, "ניקוד במחזור", self.show_round_points)
        self.points_button.configure(state="disabled")
        self.action_buttons = []
        for index, (title, command) in enumerate(actions):
            button = self.button(footer, title, command, accent=index == 0)
            button.pack(side="right", padx=4, pady=10)
            self.action_buttons.append(button)
        self.points_button.pack(side="left", expand=True, padx=4, pady=10)
        self.set_loading(True)
        self.render_statistics({}, [])

    def label(self, parent, text, size=15, color=None, bold=False, **kwargs):
        return Label(parent, text=text, text_color=color or self.WHITE,
                            font=("Segoe UI", size, "bold" if bold else "normal"), **kwargs)

    def draw_recommendation_meter(self, _event=None):
        canvas = self.recommendation_meter
        canvas.delete("all")
        left, right = 6, canvas.winfo_width() - 6
        width = right - left
        if width < 24:
            return
        score = self.recommendation_score
        radius, center = 9, 61
        colors = self.METER_COLORS if score is not None else ((52, 67, 89),) * 5
        for offset in range(width):
            distance = max(0, radius - offset, offset - (width - 1 - radius))
            half_height = sqrt(radius ** 2 - distance ** 2)
            blend = offset / width * (len(colors) - 1)
            index = int(blend)
            fraction = blend - index
            rgb = tuple(round(a + (b - a) * fraction) for a, b in zip(colors[index], colors[index + 1]))
            color = "#{:02x}{:02x}{:02x}".format(*rgb)
            canvas.create_line(left + offset, center - half_height, left + offset, center + half_height, fill=color)
        for value in range(1, 11):
            x = left + width * (value - .5) / 10
            if value < 10:
                tick = left + width * value / 10
                canvas.create_line(tick, 55, tick, 67, fill=self.HEADER)
            canvas.create_text(x, 82, text=str(value), fill=self.WHITE if value == score else self.MUTED,
                               font=("Segoe UI", 10, "bold"))
        if score is not None:
            x = left + width * (score - .5) / 10
            canvas.create_line(x, 39, x, 72, fill=self.WHITE, width=2)
            canvas.create_polygon(x - 7, 37, x + 7, 37, x, 47, fill=self.WHITE)
            canvas.create_oval(x - 16, 1, x + 16, 33, fill=self.WHITE, outline=self.ACID, width=2)
            canvas.create_text(x, 17, text=str(score), fill=self.INK, font=("Segoe UI", 14, "bold"))

    def button(self, parent, text, command, accent=False):
        return Button(parent, text=text, command=command, width=95, height=36, corner_radius=3,
                             fg_color=self.ACID if accent else self.LINE, hover_color="#BCCB38" if accent else "#495A70",
                             text_color=self.INK if accent else self.WHITE, font=("Segoe UI", 13, "bold"))

    def show_round_points(self):
        data = self.round_points
        if not data:
            return
        dialog = ctk.CTkToplevel(self)
        dialog.title(f"ניקוד מחזור {data['round']}")
        dialog.geometry("550x600")
        dialog.transient(self)
        dialog.configure(fg_color=self.INK)
        total = data["total"]
        heading = f"{total:+d} נקודות" if total else ("0 נקודות" if total == 0 else "—")
        self.label(dialog, heading, 34, self.ACID, True).pack(pady=(16, 2))
        subtitle = f"מחזור {data['round']} · לפני כפל קפטן"
        if data["pending_verification"]:
            subtitle += " · חלק מהנתונים ממתינים לאימות" if total is not None else " · ממתין לאימות"
        elif total is None:
            subtitle += " · עדיין אין ניקוד זמין"
        self.label(dialog, subtitle, 14, self.MUTED).pack(pady=(0, 12))
        if data["rows"]:
            table = ctk.CTkScrollableFrame(dialog, fg_color=self.PANEL)
            table.pack(fill="both", expand=True, padx=16)
            table.grid_columnconfigure(2, weight=1)
            for column, title in enumerate(("נקודות", "כמות", "סיבה")):
                self.label(table, title, 15, self.WHITE, True).grid(
                    row=0, column=column, padx=12, pady=8, sticky="e" if column == 2 else "")
            for index, item in enumerate(data["rows"], 1):
                value = item["points"]
                quantity = item["quantity"]
                color = self.ACID if value > 0 else ("#FF928A" if value < 0 else self.MUTED)
                for column, text in enumerate((f"{value:+d}" if value else "0",
                                               str(quantity) if quantity is not None else "—", item["reason"])):
                    self.label(table, text, 14, color, bool(value)).grid(
                        row=index, column=column, padx=12, pady=4, sticky="e" if column == 2 else "")

        def close():
            dialog.destroy()
            if self.winfo_exists():
                self.grab_set()

        self.button(dialog, "סגור", close).pack(pady=10)
        dialog.protocol("WM_DELETE_WINDOW", close)
        dialog.bind("<Escape>", lambda _: close())
        dialog.wait_visibility()
        dialog.grab_set()

    def show_recommendation_calculation(self, _event=None):
        calculation = self.recommendation_calculation
        if calculation is None:
            return
        dialog = ctk.CTkToplevel(self, fg_color=self.INK)
        dialog.title("חישוב ציון ההמלצה")
        dialog.transient(self)
        dialog.geometry("590x475")
        dialog.minsize(540, 360)
        content = ctk.CTkScrollableFrame(dialog, fg_color=self.INK)
        content.pack(fill="both", expand=True, padx=8)
        self.label(content, f"{calculation['full_score']:.1f}/10", 32, self.ACID, True).pack(pady=(12, 0))
        self.label(content, f"ציון משוקלל לפני המרה: {calculation['weighted']:.2f} מתוך 100",
                   14, self.MUTED).pack(pady=(0, 12))
        table = ctk.CTkFrame(content, fg_color=self.PANEL)
        table.pack(fill="x", padx=4)
        labels = {"points": "נקודות ב־3 משחקים", "minutes": "דקות מתוך 270", "value": "תמורה למחיר",
                  "opponents": "נוחות היריבות", "trend": "מגמת ניקוד"}
        for column, title in enumerate(("תרומה לציון", "מדד מתוך 100", "נתון", "משקל", "מדד")):
            self.label(table, title, 13, self.MUTED, True).grid(row=0, column=column, padx=10, pady=8)
        for row, component in enumerate(calculation["components"], 1):
            value = component["value"]
            cells = (f"{component['contribution']:.2f}", f"{component['normalized']:.1f}",
                     "חסר" if value is None else f"{value:.2f}".rstrip("0").rstrip("."),
                     f"{component['weight']}%", labels[component["key"]])
            for column, cell in enumerate(cells):
                if component["key"] == "opponents" and column == 4 and calculation.get("opponent_fixtures"):
                    widget = self.button(table, cell, lambda: self.show_opponent_calculation(dialog, calculation))
                    widget.configure(width=110, height=27, text_color=self.ACID)
                else:
                    widget = self.label(table, cell, 13, anchor="e")
                widget.grid(row=row, column=column, sticky="ew", padx=10, pady=5)
        if calculation["cap"] < 10:
            reason = ("מחוץ לסגל בחמשת המשחקים האחרונים" if calculation["cap"] == 3
                      else "בספסל ללא דקות בחמשת המשחקים האחרונים")
            self.label(content, f"תקרת ציון {calculation['cap']} · {reason}", 14, self.ACID).pack(pady=(8, 0))
        if calculation["low_confidence"]:
            self.label(content, "ציון זמני · חסרים חלק מהנתונים", 14, self.MUTED).pack(pady=(8, 0))
        self.label(content, "גרף המרת הציון", 19, bold=True).pack(anchor="e", padx=8, pady=(16, 4))
        weighted = calculation["weighted"]
        converted = convert_rating(weighted)
        self.label(content, f"{weighted:.2f}/100  →  {converted:.1f}/10", 21, self.ACID, True).pack(pady=(0, 4))
        if calculation["full_score"] < converted:
            self.label(content, f"אחרי החלת התקרה: {calculation['full_score']:.1f}/10",
                       14, self.MUTED).pack(pady=(0, 4))
        graph = tk.Canvas(content, background="#0C1927", height=280, highlightthickness=0)
        graph.pack(fill="x", padx=4, pady=(0, 10))
        graph.bind("<Configure>", lambda _event: self.draw_conversion_graph(graph, weighted))

        def close():
            dialog.destroy()
            self.grab_set()

        dialog.protocol("WM_DELETE_WINDOW", close)
        dialog.bind("<Escape>", lambda _event: close())
        self.button(dialog, "סגור", close).pack(pady=12)
        dialog.wait_visibility()
        dialog.grab_set()
        dialog.focus_set()

    def show_opponent_calculation(self, parent, calculation):
        dialog = ctk.CTkToplevel(parent, fg_color=self.INK)
        dialog.title("חישוב נוחות היריבות")
        dialog.transient(parent)
        dialog.geometry("610x570")
        dialog.minsize(550, 400)
        body = ctk.CTkScrollableFrame(dialog, fg_color=self.INK)
        body.pack(fill="both", expand=True, padx=10, pady=(8, 0))
        clubs = {player["club"]: player_club(player) for player in read_players()}
        clubs.update({"H. Beer Sheva": "הפועל באר שבע", "Netanya": "מכבי נתניה",
                      "Sakhnin": "בני סכנין", "Kiryat Shmona": "עירוני קריית שמונה",
                      "Hap. Ramat Gan": "הפועל רמת גן"})

        def add_table(headers, entries, wide_column=None):
            table = ctk.CTkFrame(body, fg_color=self.PANEL, corner_radius=6)
            table.pack(fill="x", padx=4, pady=(0, 8))
            for index, cells in enumerate([headers, *entries]):
                for offset, value in enumerate(cells):
                    column = len(cells) - 1 - offset
                    table.grid_columnconfigure(column, weight=2 if offset == wide_column else 1, uniform="opponents")
                    self.label(table, str(value), 13, self.ACID if index == 0 else self.WHITE,
                               bold=index == 0).grid(row=index, column=column, padx=5, pady=4)

        self.label(body, "שלושת המשחקים הקרובים", 19, bold=True).pack(anchor="e", pady=8)
        games = []
        for game in calculation["opponent_fixtures"]:
            name = game.get("rival_name")
            rival = clubs.get(name, name) if name else "משחק טרם נקבע"
            if name:
                rival = f"{rival}\n{'בית' if game['home'] else 'חוץ'} · מחזור {game['round']}"
            date = datetime.fromtimestamp(game["kickoff"]).strftime("%d/%m %H:%M") if name else "—"
            rank = game["rank"] if game["rank"] is not None else "—"
            ease = f"{game['ease']:.1f}" + ("*" if game["estimated"] else "")
            games.append((rival, date, rank, ease, game["weight"]))
        add_table(("יריבה", "מועד", "מקום", "נוחות", "משקל"), games, wide_column=0)
        opponents = next(component for component in calculation["components"] if component["key"] == "opponents")
        self.label(body, f"מדד נוחות היריבות · {opponents['normalized']:.1f} מתוך 100",
                   16, self.ACID, True).pack(anchor="e", padx=6, pady=4)
        explanation = (
            "המקום הראשון בטבלה מקבל 0 נקודות נוחות והמקום האחרון מקבל 100. "
            "הערכים עולים במרווחים שווים. מכפילים את נוחות היריבה הקרובה ב־3, "
            "את הבאה ב־2 ואת השלישית ב־1, מחברים ומחלקים ב־6. "
            f"המדד תורם {opponents['weight']}% לציון ההמלצה המשוקלל."
        )
        if any(game["estimated"] for game in calculation["opponent_fixtures"]):
            explanation += " כוכבית מציינת נתון חסר שחושב כ־50, הערך הניטרלי."
        self.label(body, explanation, 14, self.MUTED, anchor="e", justify="right", wraplength=485).pack(
            fill="x", padx=6, pady=(0, 8))
        self.label(body, "סולם נוחות לפי מיקום בליגה", 18, bold=True).pack(anchor="e", pady=8)
        add_table(("מקום בטבלה", "נקודות נוחות מתוך 100"), [
            (rank, f"{opponent_ease_at_rank(rank, 14):.1f}") for rank in range(1, 15)
        ])

        def close():
            dialog.destroy()
            parent.grab_set()

        dialog.protocol("WM_DELETE_WINDOW", close)
        dialog.bind("<Escape>", lambda _event: close())
        self.button(dialog, "סגור", close).pack(pady=10)
        dialog.wait_visibility()
        dialog.grab_set()

    def draw_conversion_graph(self, canvas, weighted):
        canvas.delete("all")
        left, right = 49, canvas.winfo_width() - 24
        top, bottom = 20, canvas.winfo_height() - 48
        if right <= left or bottom <= top:
            return

        def x(value):
            return left + value / 100 * (right - left)

        def y(score):
            return bottom - (score - 1) / 9 * (bottom - top)

        bands = ("#2A1B29", "#31252B", "#343031", "#343833", "#303C3D",
                 "#293B39", "#223833", "#173532", "#102F30")
        for score, color in enumerate(bands, 1):
            canvas.create_rectangle(left, y(score + 1), right, y(score), fill=color, outline="")
        for score in range(1, 11):
            canvas.create_line(left, y(score), right, y(score), fill=self.LINE)
            canvas.create_text(left - 9, y(score), text=str(score), fill=self.MUTED, anchor="e")
        for value in range(0, 101, 10):
            canvas.create_line(x(value), top, x(value), bottom, fill=self.LINE)
            canvas.create_text(x(value), bottom + 13, text=str(value), fill=self.MUTED)
        canvas.create_text(left, 9, text=rtl_text("ציון מתוך 10"), fill=self.MUTED, anchor="w")
        canvas.create_text((left + right) / 2, bottom + 33,
                           text=rtl_text("ציון משוקלל מתוך 100"), fill=self.MUTED)
        canvas.create_line(left, bottom, x(SCALE_START), bottom, x(SCALE_END), top, right, top,
                           fill="#FFD440", width=3)
        point_x, point_y = x(weighted), y(convert_rating(weighted))
        canvas.create_line(left, point_y, point_x, point_y, point_x, bottom, fill=self.MUTED, dash=(4, 4))
        canvas.create_oval(point_x - 6, point_y - 6, point_x + 6, point_y + 6,
                           fill="#35CF85", outline=self.WHITE, width=2)

    @staticmethod
    def display_value(key, value):
        if value is None:
            return "—"
        if key == "rating":
            return f"{value:.2f}"
        if key.endswith("Percentage"):
            return f"{value:.1f}%"
        return f"{value:g}"

    def set_loading(self, loading):
        self.refresh_button.configure(state="disabled" if loading else "normal")
        for button in self.action_buttons:
            button.configure(state="disabled" if loading else "normal")

    def receive(self, response):
        self.set_loading(False)
        if not response.get("ok"):
            self.status.configure(text="לא ניתן לטעון את נתוני השחקן. אפשר לנסות שוב.", text_color="#FFB0A8")
            return
        profile = response["profile"]
        if profile["player_id"] != self.player_id:
            return
        if position := profile.get("position"):
            self.player = {**self.player, "position": position}
            self.player_detail.configure(text=f"{player_club(self.player)}  ·  {self.POSITIONS.get(position, position)}")
        self.round_points = profile.get("round_points")
        if self.round_points:
            self.points_button.configure(text=f"ניקוד מחזור {self.round_points['round']}", state="normal")
        record = profile.get("recommendation")
        self.recommendation_score = record["score"] if record else None
        self.recommendation_calculation = record.get("calculation") if record else None
        self.calculation_button.configure(state="normal" if self.recommendation_calculation else "disabled")
        self.recommendation_meter.configure(cursor="hand2" if self.recommendation_calculation else "")
        if self._show_calculation_on_load and self.recommendation_calculation:
            self._show_calculation_on_load = False
            self.after_idle(self.show_recommendation_calculation)
        self.recommendation.configure(text=recommendation_text(record, include_score=False))
        self.draw_recommendation_meter()
        if "price_millions" in profile:
            self.price_label.configure(text=f"{profile['price_millions']:g}M")
        status = profile["status"]
        year = profile["season"]
        messages = {
            "season": f"סטטיסטיקות עונת {year}",
            "history": f"עונת {year} · נתונים מחושבים מכל המשחקים שנקלטו בליגה",
            "partial": f"עונת {year} · נתונים חלקיים מתוך {profile['synced_matches']} משחקים שנקלטו",
            "pending": "נתוני העונה בתור לסנכרון. הם יופיעו בהדרגה עם קבלת הנתונים.",
            "unmapped": "ההתאמה למאגר הסטטיסטיקות טרם אומתה עבור שחקן זה.",
            "bench_only": "השחקן נכלל בסגל העונה וטרם שותף במשחק.",
        }
        note = messages.get(status, "נתונים טרם זמינים")
        if profile["updated_at"] is not None:
            note += "  ·  עדכון: " + datetime.fromtimestamp(profile["updated_at"]).strftime("%d/%m/%Y %H:%M")
        coverage = profile.get("coverage", {})
        if coverage.get("finished_matches"):
            note += f"  ·  היסטוריית הליגה: {coverage['received_matches']}/{coverage['finished_matches']} משחקים"
            if coverage.get("advanced_matches", coverage['received_matches']) < coverage['received_matches']:
                note += f" ({coverage['advanced_matches']} עם נתונים מתקדמים)"
        if profile.get("field_coverage"):
            note += " · נתונים חלקיים מסומנים במספר המשחקים שנמדדו"
        self.status.configure(text=note, text_color=self.MUTED)
        if status == "bench_only":
            for child in self.body.winfo_children():
                child.destroy()
            panel = ctk.CTkFrame(self.body, fg_color=self.PANEL, corner_radius=0, border_width=1, border_color=self.LINE)
            panel.grid(row=0, column=0, columnspan=2, sticky="ew", padx=3, pady=12)
            self.label(panel, "עדיין אין לשחקן משחק פעיל העונה", 23, self.ACID, True).pack(pady=(36, 10))
            self.label(panel, "הנתונים יוצגו לאחר שישותף במשחק הראשון שלו.", 15, self.MUTED).pack(pady=(0, 36))
            return
        self.render_statistics(profile["statistics"], profile["matches"], profile.get("field_coverage", {}), profile.get("round_chart", []))

    def render_statistics(self, stats, matches, field_coverage=None, rounds=()):
        field_coverage = field_coverage or {}
        def value_text(key):
            value = self.display_value(key, stats.get(key))
            if key in field_coverage:
                value += f" ({field_coverage[key]}/{stats.get('appearances', '?')} משחקים)"
            return value
        for child in self.body.winfo_children():
            child.destroy()
        goalkeeper = self.player["position"] == "GK"
        highlights = (("appearances", "הופעות"), ("rating", "ציון ממוצע"),
                      ("saves", "הצלות"), ("cleanSheet", "שערים נקיים")) if goalkeeper else (
                      ("appearances", "הופעות"), ("rating", "ציון ממוצע"), ("goals", "שערים"), ("assists", "בישולים"))
        highlights = tuple((key, title) for key, title in highlights if key in stats)
        if not stats and not matches and not rounds:
            return
        cards = ctk.CTkFrame(self.body, fg_color="transparent")
        cards.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        for index, (key, title) in enumerate(highlights):
            column = len(highlights) - 1 - index
            cards.grid_columnconfigure(column, weight=1, uniform="highlights")
            card = ctk.CTkFrame(cards, fg_color=self.PANEL, corner_radius=0, border_width=1, border_color=self.LINE)
            card.grid(row=0, column=column, sticky="nsew", padx=3)
            self.label(card, title, 13, self.MUTED).pack(pady=(12, 0))
            self.label(card, value_text(key), 22 if key in field_coverage else 32, self.ACID, True).pack(pady=(4, 12))
        if rounds:
            self.render_round_chart(rounds)
        groups = STAT_GROUPS if goalkeeper else STAT_GROUPS[:-1]
        groups = [(title, [(key, label) for key, label in fields if key in stats and key not in dict(highlights)]) for title, fields in groups]
        groups = [(title, fields) for title, fields in groups if fields]
        for index, (title, fields) in enumerate(groups):
            panel = ctk.CTkFrame(self.body, fg_color=self.PANEL, corner_radius=0, border_width=1, border_color=self.LINE)
            panel.grid(row=2+index//2, column=1-index%2, sticky="nsew", padx=3, pady=4)
            self.label(panel, title, 18, self.ACID, True).pack(anchor="e", padx=13, pady=(11, 6))
            for key, label in fields:
                line = ctk.CTkFrame(panel, fg_color="transparent")
                line.pack(fill="x", padx=13, pady=2)
                self.label(line, label, 13, self.MUTED).pack(side="right")
                self.label(line, value_text(key), 16, self.WHITE, True).pack(side="left")
            ctk.CTkFrame(panel, fg_color="transparent", height=8).pack()
        if matches:
            history = ctk.CTkFrame(self.body, fg_color=self.PANEL, corner_radius=0, border_width=1, border_color=self.LINE)
            history.grid(row=2+(len(groups)+1)//2, column=0, columnspan=2, sticky="ew", padx=3, pady=(10, 2))
            self.label(history, "משחקים אחרונים שנקלטו", 18, self.ACID, True).pack(anchor="e", padx=13, pady=10)
            for match in matches:
                line = ctk.CTkFrame(history, fg_color=self.INK, corner_radius=3)
                line.pack(fill="x", padx=12, pady=3)
                date = datetime.fromtimestamp(match["kickoff"]).strftime("%d/%m") if match["kickoff"] is not None else "—"
                label = f"מחזור {match['round']}" if match["round"] is not None else "משחק"
                self.label(line, f"{label}  ·  {date}", 14, bold=True).pack(side="right", padx=10, pady=8)
                for key, text in (("rating", "ציון"), ("minutesPlayed", "דקות"), ("goals", "שערים"), ("goalAssist", "בישולים")):
                    self.label(line, f"{text}  {self.display_value(key, match.get(key))}", 13, self.MUTED).pack(side="left", padx=9)
            ctk.CTkFrame(history, fg_color="transparent", height=6).pack()

    def render_round_chart(self, rounds):
        panel = ctk.CTkFrame(self.body, fg_color=self.PANEL, corner_radius=0)
        panel.grid(row=1, column=0, columnspan=2, sticky="ew", padx=3, pady=(0, 10))
        self.label(panel, "ביצועים לפי מחזור", 19, self.ACID, True).pack(anchor="e", padx=12, pady=8)
        titles = {"נקודות פנטזי": "points", "דקות משחק": "minutes"}
        if self.player['position'] in ('DEF', 'GK'):
            titles['ספיגות לפי מחזור'] = 'goals_conceded_on_pitch'
        if self.player['position'] == 'GK':
            titles['הצלות לפי מחזור'] = 'saves'
        canvas = tk.Canvas(panel, height=172, background=self.PANEL, highlightthickness=0)
        scrollbar = ctk.CTkScrollbar(panel, orientation="horizontal", command=canvas.xview)
        canvas.configure(xscrollcommand=scrollbar.set)
        detail = self.label(panel, "בחר מחזור להצגת פירוט המשחק", 13, self.MUTED, wraplength=570, justify="right")
        roles = {"starter": "פתח בהרכב", "substitute": "נכנס כמחליף", "bench": "נשאר בספסל", "played": "שיחק",
                 "absent": "לא היה בסגל", "missing": "נתונים חסרים", "conflict": "ממתין לאימות"}
        events = {"goals": "שערים", "assists": "בישולים", "yellow_cards": "צהובים", "red_cards": "אדומים", "own_goals": "שערים עצמיים"}

        def select(row):
            lines = [f"מחזור {row['round']}"]
            for game in row['games']:
                items = [game['opponent'], roles.get(game['role'], "השתתפות לא ידועה")]
                if game['role'] not in ('absent', 'bench', 'conflict'):
                    for key, word in (("minutes", "דקות"), ("points", "נקודות")):
                        value = game[key]
                        items.append(f"{value} {word}" if value is not None else f"{word} – אין נתונים")
                    if game.get('goals_conceded_on_pitch') is not None:
                        items.append(f"ספיגות בזמן משחק: {game['goals_conceded_on_pitch']}")
                    if game.get('saves') is not None:
                        items.append(f"{game['saves']} הצלות")
                items.extend(f"{game[key]} {label}" for key, label in events.items() if key in game)
                lines.append(" · ".join(items))
            detail.configure(text="\n".join(lines))

        def draw(*_):
            metric = titles[toggle.get()]
            values = [row[metric] for row in rounds if row[metric] is not None]
            low, high = min([0, *values]), max([1, *values])
            width = max(canvas.winfo_width(), 26 + len(rounds) * 48)
            slot = (width - 26) / len(rounds)
            canvas.delete("all")
            canvas.configure(scrollregion=(0, 0, width, 172))

            def y(value):
                return 143 - (value - low) * 120 / (high - low)

            zero = y(0)
            canvas.create_line(8, zero, width - 8, zero, fill=self.MUTED)
            previous = None
            for index, row in enumerate(rounds):
                value = row[metric]
                if value is None:
                    previous = None
                    continue
                point = (13 + (index + .5) * slot, y(value))
                if previous is not None:
                    canvas.create_line(*previous, *point, fill=self.ACID, width=2)
                previous = point
            for index, row in enumerate(rounds):
                value = row[metric]
                x = 13 + (index + .5) * slot
                tag = f"round{index}"
                if value is None:
                    roles_in_round = {game['role'] for game in row['games']}
                    symbol = ('×' if roles_in_round == {'absent'} else '!' if 'conflict' in roles_in_round
                              else '○' if roles_in_round <= {'bench', 'absent'} and 'bench' in roles_in_round else '–')
                    canvas.create_text(x, zero-10, text=symbol, fill=self.MUTED, tags=tag)
                else:
                    height = y(value)
                    canvas.create_oval(x-4, height-4, x+4, height+4,
                                       fill='#FF978A' if value < 0 else self.ACID, outline=self.PANEL, tags=tag)
                    canvas.create_text(x, y(value) + (9 if value < 0 else -9), text=str(value), fill=self.WHITE, tags=tag)
                canvas.create_text(x, 160, text=str(row['round']), fill=self.MUTED, tags=tag)
                canvas.tag_bind(tag, '<Button-1>', lambda _, selected=row: select(selected))

        toggle = SegmentedButton(panel, values=list(titles), command=draw)
        toggle.set("נקודות פנטזי")
        toggle.pack(anchor="e", padx=12)
        canvas.pack(fill="x", padx=10, pady=(5, 0))
        scrollbar.pack(fill="x", padx=10)
        self.label(panel, "× מחוץ לסגל · ○ ספסל · — חסר · ! ממתין לאימות · ניקוד לפני כפל קפטן", 12, self.MUTED).pack(anchor="e", padx=12)
        if self.player['position'] in ('DEF', 'GK'):
            self.label(panel, "בגרף הספיגות מופיעים רק שערים שהקבוצה ספגה בזמן שהשחקן היה על המגרש.", 12, self.MUTED).pack(anchor="e", padx=12)
        detail.pack(fill="x", padx=12, pady=(4, 10))
        canvas.bind("<Configure>", draw)
        canvas.after_idle(lambda: (draw(), canvas.xview_moveto(1)))
