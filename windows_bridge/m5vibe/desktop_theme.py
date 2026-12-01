"""Desktop-only appearance. No theme values enter the device protocol."""
import tkinter as tk
from tkinter import ttk

INK = "#151515"
CYAN = "#31E6ED"
YELLOW = "#FFE452"
PAPER = "#FAF8F0"


class ShadowButton(tk.Button):
    """A normal focusable Tk button with a separate, flat offset shadow."""

    def __init__(self, parent, **kwargs):
        self.shell = tk.Frame(parent, bg=parent.cget("bg"))
        shadow = tk.Frame(self.shell, bg=INK)
        shadow.place(x=4, y=4, relwidth=1, relheight=1, width=-4, height=-4)
        super().__init__(self.shell, **kwargs)
        super().pack(fill="both", expand=True, padx=(0, 4), pady=(0, 4))

    def pack(self, **kwargs):
        self.shell.pack(**kwargs)


def brutalist(widget):
    return getattr(widget.winfo_toplevel(), "vibe_theme", "classic") == "brutalist"


def apply_theme(root):
    """Translate shared classic colors, including widgets updated by live snapshots."""
    if not brutalist(root):
        return
    colors = {"#F5F6FA": PAPER, "#EBEDF3": PAPER, "#252A36": INK,
              "#858C9B": "#626262", "#5379D8": CYAN, "#647084": INK,
              "#596785": INK, "#F0F3FA": "#FFFDF6", "#DCE4F5": YELLOW,
              "#E1E7F5": YELLOW}

    def visit(widget):
        options = widget.keys()
        changes = {}
        for option in ("bg", "fg", "activebackground", "activeforeground", "highlightbackground"):
            if option in options:
                value = widget.cget(option)
                if value in colors:
                    changes[option] = colors[value]
                if option == "fg" and value in ("#5379D8", CYAN):
                    changes[option] = "#076D73"
        if isinstance(widget, tk.Button):
            changes.update(highlightthickness=2, highlightbackground=INK, highlightcolor=INK,
                           relief="solid", bd=1, activebackground=YELLOW, activeforeground=INK,
                           fg=INK, disabledforeground="#777777")
            if not getattr(widget, "vibe_font_styled", False):
                changes["font"] = ("Microsoft YaHei UI", 12 if getattr(widget, "vibe_stepper", False) else 9, "bold")
                widget.vibe_font_styled = True
        if getattr(widget, "vibe_card", False):
            changes.update(highlightthickness=2,
                           highlightbackground=CYAN if widget.cget("highlightbackground") in (CYAN, "#5379D8") else INK)
        if changes:
            # Avoid requesting a redraw when the same snapshot is polled again.
            changes = {key: value for key, value in changes.items() if str(widget.cget(key)) != str(value)}
            if changes:
                widget.configure(**changes)
        for child in widget.winfo_children():
            visit(child)

    visit(root)


def configure_ttk(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("TCombobox", padding=7, fieldbackground="white")
    style.configure("TSpinbox", padding=7, fieldbackground="white")
    neo = brutalist(root)
    style.configure("Vibe.Vertical.TScrollbar", background=YELLOW if neo else "#CDD3DF",
                    troughcolor=PAPER if neo else "#EBEDF3", bordercolor=INK if neo else "#EBEDF3",
                    lightcolor=INK if neo else "#CDD3DF", darkcolor=INK if neo else "#CDD3DF",
                    arrowcolor=INK if neo else "#647084", arrowsize=18 if neo else 14,
                    gripcount=3, borderwidth=2 if neo else 0)
    style.map("Vibe.Vertical.TScrollbar", background=[("pressed", CYAN if neo else "#AAB7D0"),
                                                     ("active", CYAN if neo else "#B9C4D8")])


def stepper(parent, variable, low, high):
    if not brutalist(parent):
        return ttk.Spinbox(parent, textvariable=variable, from_=low, to=high, width=9)
    outer = tk.Frame(parent, bg=INK, padx=2, pady=2)

    def adjust(delta):
        try:
            value = int(variable.get())
        except ValueError:
            value = low
        variable.set(str(max(low, min(high, value + delta))))
        return "break"

    for column, (text, delta, color) in enumerate((("−", -1, YELLOW), ("+", 1, CYAN))):
        control = tk.Button(outer, text=text, command=lambda d=delta: adjust(d),
                            bg=color, fg=INK, activebackground=PAPER, relief="flat", bd=0,
                            font=("Microsoft YaHei UI", 12, "bold"), width=3, pady=4, cursor="hand2")
        control.vibe_stepper = True
        control.grid(row=0, column=column * 2, sticky="nsew")
    entry = tk.Entry(outer, textvariable=variable, width=7, justify="center", relief="flat", bd=0,
                     bg="white", fg=INK, font=("Microsoft YaHei UI", 11, "bold"),
                     highlightthickness=0, insertbackground=INK)
    entry.grid(row=0, column=1, padx=2, sticky="ns")
    entry.bind("<Up>", lambda _: adjust(1))
    entry.bind("<Down>", lambda _: adjust(-1))
    return outer
