"""Floating in-game Scout conversation."""

import re
import tkinter as tk
from pathlib import Path

import customtkinter as ctk
from PIL import Image

from hebrew_ui import Button, Entry, Label, rtl_text

from scout_chat import ACCOUNT_DAILY_LIMIT_MESSAGE, QUICK_QUESTIONS, SHARED_DAILY_LIMIT_MESSAGE, WELCOME


def scout_avatar(size):
    with Image.open(Path(__file__).with_name("assets") / "scout-avatar.png") as image:
        return ctk.CTkImage(image.copy(), size=(size, size))


class ScoutPanel(ctk.CTkFrame):
    def __init__(self, parent, send, open_player):
        super().__init__(parent, width=440, fg_color="#132538", border_color=parent.ACCENT, border_width=2, corner_radius=18)
        self.pack_propagate(False)
        self.send = send
        self.open_player = open_player
        self.history = []
        self.pending = None
        header = ctk.CTkFrame(self, fg_color="#0D1927", corner_radius=12)
        header.pack(fill="x", padx=4, pady=(4, 0))
        Label(header, text="", image=scout_avatar(46)).pack(side="right", padx=(4, 10), pady=6)
        Label(header, text="הסקאוטר", font=("Segoe UI", 23, "bold")).pack(side="right", padx=6, pady=6)
        Button(header, text="×", width=34, command=self.place_forget, fg_color="transparent").pack(side="left", padx=8)
        self.messages = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.messages.pack(fill="both", expand=True, padx=5, pady=4)
        self.messages.bind("<Configure>", self._resize_bubbles, add="+")
        self.bubble(WELCOME, False, scroll=False)
        for label, question in QUICK_QUESTIONS:
            Button(self.messages, text=label, anchor="e", fg_color="#223E55",
                          command=lambda q=question: self.submit(q)).pack(fill="x", padx=8, pady=3)
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(fill="x", padx=12, pady=(2, 10))
        self.entry = Entry(footer, placeholder_text="כתוב הודעה", justify="right", height=36)
        self.entry.pack(side="right", fill="x", expand=True, padx=(6, 0))
        self.entry.bind("<Return>", lambda _: self.submit(self.entry.get()))
        Button(footer, text="שלח", width=58, height=36, fg_color=parent.ACCENT, text_color="#0D1927",
                      command=lambda: self.submit(self.entry.get())).pack(side="left")

    def _bubble_width(self):
        return max(120, self.messages.winfo_width() / self._get_widget_scaling() - 42)

    def _resize_bubbles(self, _event):
        width = self._bubble_width()
        for child in self.messages.winfo_children():
            if isinstance(child, ctk.CTkLabel):
                child.configure(wraplength=width)

    def _linked_answer(self, text, players):
        widget = tk.Text(self.messages, wrap="word", height=1, width=1, borderwidth=0,
                         highlightthickness=0, padx=11, pady=7, background="#203A51",
                         foreground="#F7F2E4", font=("Segoe UI", 12), cursor="arrow")
        widget.tag_configure("paragraph", justify="right")
        widget.insert("1.0", rtl_text(text), "paragraph")
        names = sorted(players, key=lambda player: len(player["name"]), reverse=True)
        patterns = []
        for index, player in enumerate(names):
            name = re.escape(player["name"]).replace(r"\ ", r"\s+")
            name = re.sub("[׳'’]", "['׳’]", name)
            patterns.append(f"(?P<player{index}>{name})")
            tag = f"player{index}"
            widget.tag_configure(tag, foreground="#DFEF45", underline=True)
            widget.tag_bind(tag, "<Button-1>", lambda _event, selected=player: self.open_player(selected))
            widget.tag_bind(tag, "<Enter>", lambda _event: widget.configure(cursor="hand2"))
            widget.tag_bind(tag, "<Leave>", lambda _event: widget.configure(cursor="arrow"))
        pattern = r"(?<!\w)[ובלמהכש]??(?:" + "|".join(patterns) + r")(?!\w)"
        displayed = widget.get("1.0", "end-1c")
        for match in re.finditer(pattern, displayed, re.IGNORECASE):
            start, end = match.span(match.lastgroup)
            start = widget.tk.call("string", "length", displayed[:start])
            end = widget.tk.call("string", "length", displayed[:end])
            widget.tag_add(match.lastgroup, f"1.0+{start}c", f"1.0+{end}c")
        widget.configure(state="disabled")

        def fit(_event):
            lines = widget.count("1.0", "end-1c", "displaylines")
            height = (lines[0] if lines else 0) + 1
            if int(widget.cget("height")) != height:
                widget.configure(height=height)
                widget.yview_moveto(0)

        widget.bind("<Configure>", fit)
        widget.pack(fill="x", padx=8, pady=4)
        return widget

    def bubble(self, text, user, *, scroll=True, players=()):
        if not user:
            text = re.sub(r"(?m)^\s*#{1,6} +", "", text).replace("**", "").replace("__", "")
        if players:
            label = self._linked_answer(text, players)
        else:
            label = Label(self.messages, text=text, wraplength=self._bubble_width(), corner_radius=12, justify="right",
                          padx=11, pady=7, fg_color="#DFEF45" if user else "#203A51",
                          text_color="#101626" if user else "#F7F2E4", font=("Segoe UI", 14))
            label.pack(anchor="e" if user else "w", padx=8, pady=4)
        if scroll:
            self.messages.update_idletasks()
            self.messages._parent_canvas.yview_moveto(1)
        return label

    def submit(self, question):
        question = question.strip()
        if not question or len(question) > 400 or self.pending is not None:
            return
        history = [{"role": entry["role"], "text": entry["text"][:120]} for entry in self.history[-4:]]
        if not self.send(question, history):
            return
        self.pending = question
        self.bubble(question, True)
        self.entry.delete(0, "end")
        self.waiting = self.bubble("הסקאוטר כותב…", False)

    def receive(self, response):
        self.waiting.destroy()
        if response["ok"]:
            answer = response["answer"]
            self.history.extend(({"role": "user", "text": self.pending}, {"role": "assistant", "text": answer}))
            self.history = self.history[-4:]
        else:
            error = response.get("error", "").lower()
            answer = (error if error in (ACCOUNT_DAILY_LIMIT_MESSAGE, SHARED_DAILY_LIMIT_MESSAGE)
                      else "מכסת הצ׳אט או קצב הבקשות הגיעו למגבלה. אפשר לנסות שוב מאוחר יותר."
                      if "quota" in error or "budget" in error or "rate limit" in error
                      else "לא הצלחתי לקבל תשובה כרגע. אפשר לנסות שוב.")
        self.pending = None
        players = response.get("players", []) if response["ok"] else []
        self.bubble(answer, False, players=players)
