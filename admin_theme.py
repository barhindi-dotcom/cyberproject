"""Shared visual styling for system administration."""

import tkinter as tk

ADMIN_BACKGROUND = "#10221C"
ADMIN_PANEL = "#172D25"
ADMIN_SURFACE = "#1D382F"


def draw_admin_background(parent):
    pitch = tk.Canvas(parent, bg=ADMIN_BACKGROUND, highlightthickness=0)
    pitch.place(relwidth=1, relheight=1)

    def draw_pitch(event):
        w, h = event.width, event.height
        pitch.delete("all")
        color = "#2D453C"
        pitch.create_rectangle(w*.035, h*.05, w*.965, h*.95, outline=color)
        pitch.create_line(w/2, h*.05, w/2, h*.95, fill=color)
        pitch.create_oval(w/2-h*.16, h*.34, w/2+h*.16, h*.66, outline=color)
        for x1, x2 in ((w*.035, w*.17), (w*.83, w*.965)):
            pitch.create_rectangle(x1, h*.27, x2, h*.73, outline=color)

    pitch.bind("<Configure>", draw_pitch)

