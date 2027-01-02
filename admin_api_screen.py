"""Provider health and quota settings for system administrators."""

from datetime import datetime, timezone
import re

import customtkinter as ctk

from admin_theme import ADMIN_BACKGROUND, ADMIN_PANEL, ADMIN_SURFACE, draw_admin_background
from hebrew_ui import Button, Entry, Label


class AdminApiScreen(ctk.CTkFrame):
    PROVIDERS = {"goal": "GOAL API", "sports": "SportsAPIPro", "gemini": "Gemini"}
    STATES = {"connected": "מחובר", "failed": "הבקשה האחרונה נכשלה", "limited": "הספק הגביל בקשות"}
    SETTINGS = {
        "gemini_daily": "הודעות Gemini ביום לכל שחקן",
        "gemini_interval": "זמן המתנה בין הודעות לשחקן (שניות)",
        "sports_match_reserve": "רזרבת SportsAPIPro ביום משחק",
        "sports_no_match_reserve": "רזרבת SportsAPIPro ביום בלי משחק",
    }

    def __init__(self, parent, request, back, *, busy):
        super().__init__(parent, fg_color=ADMIN_BACKGROUND)
        self.request = request
        self.busy = busy
        draw_admin_background(self)
        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.pack(fill="x", padx=16, pady=10)
        Button(toolbar, text="חזרה", width=80, command=back).pack(side="left")
        Button(toolbar, text="רענון תצוגה", width=108, command=self.load).pack(side="left", padx=8)
        Label(toolbar, text="ספקי API", font=("Segoe UI", 21, "bold")).pack(side="right")
        self.status = Label(self, text="", text_color="#F0FAF5", wraplength=660)
        self.status.pack(side="bottom", pady=6)

        pane = ctk.CTkScrollableFrame(self, fg_color=ADMIN_BACKGROUND)
        pane.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        self.provider_labels = {}
        for key, name in self.PROVIDERS.items():
            row = ctk.CTkFrame(pane, fg_color=ADMIN_PANEL)
            row.pack(fill="x", pady=4)
            Button(row, text="בדוק חיבור", width=110, command=lambda provider=key: self.check(provider)).pack(
                side="left", padx=12, pady=9)
            label = Label(row, text="", justify="right", anchor="e", wraplength=580)
            label.pack(side="right", fill="x", expand=True, padx=14, pady=6)
            self.provider_labels[key] = label
            label.configure(text=f"{name} · טרם נבדק")

        settings = ctk.CTkFrame(pane, fg_color=ADMIN_PANEL)
        settings.pack(fill="x", pady=6)
        Label(settings, text="הגדרות מכסה", font=("Segoe UI", 16, "bold")).pack(anchor="e", padx=14, pady=8)
        self.entries = {}
        for key, title in self.SETTINGS.items():
            row = ctk.CTkFrame(settings, fg_color="transparent")
            row.pack(fill="x", padx=14, pady=3)
            Label(row, text=title).pack(side="right")
            entry = Entry(row, width=88)
            entry.pack(side="left")
            self.entries[key] = entry
        self.reserve = Label(settings, text="", wraplength=585, justify="right")
        self.reserve.pack(anchor="e", padx=14, pady=4)
        self.save_button = Button(settings, text="שמירת הגדרות", command=self.save, state="disabled")
        self.save_button.pack(anchor="w", padx=14, pady=(3, 10))
        Label(pane, text="שגיאות ספקים אחרונות", font=("Segoe UI", 16, "bold")).pack(anchor="e", padx=14, pady=(10, 5))
        self.errors = ctk.CTkFrame(pane, fg_color=ADMIN_PANEL)
        self.errors.pack(fill="x")

    def load(self):
        if not self.busy():
            self.request("admin_api_overview", {})

    def check(self, provider):
        if not self.busy():
            self.status.configure(text=f"בודק חיבור ל־{self.PROVIDERS[provider]}…")
            self.request("admin_api_check", {"provider": provider})

    def save(self):
        if self.busy():
            return
        values = {key: entry.get().strip() for key, entry in self.entries.items()}
        if any(not re.fullmatch(r"[0-9]{1,5}", value) for value in values.values()):
            self.status.configure(text="יש להזין מספר שלם בכל שדה.")
            return
        self.request("admin_api_settings", {key: int(value) for key, value in values.items()})

    @staticmethod
    def timestamp(value, *, utc=False):
        if value is None:
            return "טרם נבדק"
        tz = timezone.utc if utc else None
        return datetime.fromtimestamp(value, tz).strftime("%d/%m %H:%M") + (" UTC" if utc else "")

    def receive(self, action, data):
        if not data["ok"]:
            self.status.configure(text=data.get("error") or "הפעולה נכשלה.")
            return
        now = datetime.now().timestamp()
        for key, label in self.provider_labels.items():
            provider = data["providers"].get(key, {})
            state = self.STATES.get(provider.get("state"), "טרם התקבלה תשובה")
            lines = [f"{self.PROVIDERS[key]} · {state}",
                     f"בדיקת חיבור אחרונה {self.timestamp(provider.get('checked_at'))}"]
            if provider.get("observed_at") is not None:
                lines.append(f"פעילות אחרונה {self.timestamp(provider['observed_at'])}")
            reset = provider.get("reset_at")
            if key == "sports" and provider.get("remaining") is not None and (reset is None or reset > now):
                lines.append(f"יתרת ספק {provider['remaining']} מתוך {provider['daily_limit']} לפי דיווח אחרון "
                             f"ב־{self.timestamp(provider['quota_at'])} · איפוס {self.timestamp(reset, utc=True)}")
            else:
                lines.append("יתרת ספק אינה זמינה")
            if key == "gemini":
                lines.append(f"הודעות צ׳אט שנותרו במכסה המשותפת של המשחק {data['gemini_local_remaining']}")
            label.configure(text="\n".join(lines))
        if action != "admin_api_check":
            for key, entry in self.entries.items():
                entry.delete(0, "end")
                entry.insert(0, str(data["settings"][key]))
        self.save_button.configure(state="normal")
        self.reserve.configure(text=f"הרזרבה הפעילה ל־SportsAPIPro היא {data['sports_active_reserve']} בקשות. "
                                    "ימי המכסה של הספק נקבעים לפי UTC.")
        for child in self.errors.winfo_children():
            child.destroy()
        for error in data["errors"]:
            operation = {"check": "בדיקת חיבור", "quota": "בדיקת מכסה"}.get(error["operation"], "בקשת נתונים")
            code = f"HTTP {error['status_code']}" if error["status_code"] else "כשל חיבור או תשובה לא תקינה"
            text = f"{self.timestamp(error['occurred_at'])} · {self.PROVIDERS[error['provider']]} · {operation} · {code}"
            Label(self.errors, text=text, anchor="e", justify="right", fg_color=ADMIN_SURFACE).pack(fill="x", padx=6, pady=2)
        if not data["errors"]:
            Label(self.errors, text="אין שגיאות ספקים שמורות.").pack(pady=8)
        self.status.configure(text={"admin_api_settings": "הגדרות המכסה נשמרו.",
                                    "admin_api_check": "תוצאת בדיקת החיבור מופיעה ליד הספק."}.get(action, ""))
