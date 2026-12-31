"""Two deliberate clicks, one optional public link. No reminder state or telemetry."""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import tkinter as tk
import webbrowser

from aurora_support_profiles import profiles


def read_profiles(path):
    if os.environ.get("AURORA_SUPPORT_DISABLED") == "1":
        return None
    try:
        file = Path(path)
        info = file.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & 0x400
            or info.st_size > 1024
        ):
            return None
        details = profiles(json.loads(file.read_text(encoding="utf-8-sig")))
        return details if details["url"] else None
    except (OSError, ValueError, TypeError, RecursionError):
        return None


class Support:
    """Local button in the guide and the tuning window. Never shown on the overlay."""

    def __init__(self, host, container, *, font=("Segoe UI", -12), changed=None, path=None):
        self.path = path or Path(__file__).with_name("aurora_support.json")
        self.details = read_profiles(self.path)
        self.button = None
        self.links = []
        self.changed = changed
        if not self.details:
            return
        self.button = tk.Button(
            host,
            text="Support",
            command=self.toggle,
            relief="flat",
            bd=0,
            bg="#172e47",
            fg="#ffdb91",
            font=font,
            padx=7,
            pady=3,
            highlightthickness=1,
            highlightbackground="#485368",
            activebackground="#614522",
            activeforeground="#fff0d2",
        )
        self.button.pack(side="left", padx=4)
        self.box = tk.Frame(container, bg="#10253b", padx=8, pady=6)
        body = "Optional support"
        if self.details["credit"]:
            body += " for " + self.details["credit"]
        self.note = tk.Label(
            self.box,
            text=body + "   ·   All features are free to use.",
            fg="#ffdb91",
            anchor="w",
            bg="#10253b",
            font=font,
        )
        self.note.pack(fill="x")
        for url in [self.details["url"], *self.details["alternatives"]]:
            item = tk.Button(
                self.box,
                text="Open profile  ↗   " + url,
                bg="#10253b",
                fg="#a7e4ff",
                anchor="w",
                activebackground="#234361",
                activeforeground="white",
                font=font,
                relief="flat",
                bd=0,
                command=lambda value=url: self.open_link(value),
            )
            item.pack(fill="x", pady=1)
            self.links.append(item)

    def toggle(self):
        if self.box.winfo_manager():
            self.box.pack_forget()
            self.button.configure(text="Support")
        else:
            self.box.pack(fill="x", pady=(5, 1))
            self.button.configure(text="Close")
        if self.changed:
            self.changed()

    def open_link(self, value):
        if not self.box.winfo_viewable() or value not in [self.details["url"], *self.details["alternatives"]]:
            return
        if read_profiles(self.path) != self.details:
            self.note.configure(text="The profile changed. Reopen the app to review it.")
            return
        try:
            if webbrowser.open(value, new=2):
                return
        except (OSError, ValueError, webbrowser.Error):
            pass
        self.note.configure(text="The browser could not open the selected public profile.")
