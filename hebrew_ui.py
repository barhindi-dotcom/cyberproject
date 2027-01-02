"""Set Hebrew paragraph direction at the Tk display boundary."""

import re

import customtkinter as ctk


def logical_text(value):
    if isinstance(value, str):
        return value.replace("\u202b", "").replace("\u202c", "").replace("\u200f", "")
    return value


def rtl_text(value):
    if not isinstance(value, str):
        return value
    return "\n".join("\u202b\u200f" + line + "\u200f\u202c" if re.search("[א-ת]", line) else line
                     for line in logical_text(value).split("\n"))


class _TextDirection:
    def __init__(self, *args, **kwargs):
        if any(re.search("[א-ת]", kwargs.get(key) or "") for key in ("text", "placeholder_text")):
            kwargs.setdefault("font", ("Segoe UI", 13))
        super().__init__(*args, **self._display_kwargs(kwargs))

    @staticmethod
    def _display_kwargs(kwargs):
        for key in ("text", "placeholder_text"):
            if key in kwargs:
                kwargs[key] = rtl_text(kwargs[key])
        return kwargs

    def configure(self, *args, **kwargs):
        return super().configure(*args, **self._display_kwargs(kwargs))

    def cget(self, name):
        value = super().cget(name)
        return logical_text(value) if name in ("text", "placeholder_text") else value


class Label(_TextDirection, ctk.CTkLabel):
    pass


class Button(_TextDirection, ctk.CTkButton):
    pass


class CheckBox(_TextDirection, ctk.CTkCheckBox):
    pass


class Entry(_TextDirection, ctk.CTkEntry):
    pass


class _ValueDirection:
    def __init__(self, *args, **kwargs):
        if any(re.search("[א-ת]", value) for value in kwargs.get("values") or ()):
            kwargs.setdefault("font", ("Segoe UI", 13))
        super().__init__(*args, **self._display_kwargs(kwargs))

    @staticmethod
    def _display_kwargs(kwargs):
        if kwargs.get("values") is not None:
            kwargs["values"] = [rtl_text(value) for value in kwargs["values"]]
        command = kwargs.get("command")
        if command is not None:
            kwargs["command"] = lambda value: command(logical_text(value))
        return kwargs

    def configure(self, *args, **kwargs):
        return super().configure(*args, **self._display_kwargs(kwargs))

    def cget(self, name):
        value = super().cget(name)
        return [logical_text(item) for item in value] if name == "values" else value

    def set(self, value, *args, **kwargs):
        return super().set(rtl_text(value), *args, **kwargs)

    def get(self):
        return logical_text(super().get())


class OptionMenu(_ValueDirection, ctk.CTkOptionMenu):
    def _dropdown_callback(self, value):
        return super()._dropdown_callback(rtl_text(value))


class SegmentedButton(_ValueDirection, ctk.CTkSegmentedButton):
    pass
