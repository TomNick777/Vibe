"""Lightweight native dashboard widgets. All values come from DesktopState snapshots."""
import time
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

from . import __version__
from .desktop_theme import ShadowButton, apply_theme, brutalist, configure_ttk, stepper
from .expressions import DEFAULT_IDLE_MASK, EXPRESSION_CATALOG, IDLE_EXPRESSIONS, PREVIEW_ONLY, STATE_EXPRESSIONS

BG = "#F5F6FA"
SIDE = "#EBEDF3"
INK = "#252A36"
MUTED = "#858C9B"
BLUE = "#5379D8"
COLORS = ("#55B9C9", "#E6AC64", "#9C87DC")
CONNECTIONS = {
    "starting": "正在启动", "searching": "寻找设备", "connecting": "正在连接",
    "connected": "已连接", "disconnected": "自动重连中", "stopped": "已停止",
}
PHASES = {"idle": "等待语音输入", "recording": "正在录音", "processing": "正在处理", "error": "录音中断"}


def label(parent, text="", size=10, color=INK, bold=False, **kwargs):
    return tk.Label(parent, text=text, bg=parent.cget("bg"), fg=color,
                    font=("Microsoft YaHei UI", size, "bold" if bold else "normal"), **kwargs)


def button(parent, text, command, primary=False):
    bg, fg = (BLUE, "white") if primary else ("#F0F3FA", "#596785")
    widget = ShadowButton if brutalist(parent) else tk.Button
    return widget(parent, text=text, command=command, bg=bg, fg=fg, activebackground="#E1E7F5",
                     activeforeground=INK, relief="flat", bd=0, padx=15, pady=8, cursor="hand2",
                     font=("Microsoft YaHei UI", 9), takefocus=True)


def toggle(parent, text, variable):
    images = []
    for enabled in (False, True):
        image = Image.new("RGB", (120, 66), "white")
        draw = ImageDraw.Draw(image)
        neo = brutalist(parent)
        draw.rounded_rectangle((0, 3, 117, 63), radius=5 if neo else 30,
                               fill=("#31E6ED" if enabled else "#E1DFD5") if neo else
                               BLUE if enabled else "#CDD3DF", outline="#151515" if neo else None,
                               width=5 if neo else 1)
        x = 60 if enabled else 6
        if neo:
            draw.rectangle((x + 4, 13, x + 44, 53), fill="#151515")
        else:
            draw.ellipse((x, 9, x + 48, 57), fill="white")
        images.append(ImageTk.PhotoImage(image.resize((40, 22), Image.Resampling.LANCZOS), master=parent))
    widget = tk.Checkbutton(parent, text=f"  {text}", variable=variable, image=images[0], selectimage=images[1],
                            indicatoron=False, compound="left", bg="white", selectcolor="white", fg=INK,
                            activebackground="white", relief="flat", offrelief="flat", bd=0, cursor="hand2",
                            font=("Microsoft YaHei UI", 10), highlightthickness=0, padx=0, pady=4)
    widget.toggle_images = images  # Keep Tk image resources alive for the widget lifetime.
    return widget


def card(parent):
    frame = tk.Frame(parent, bg="white", padx=20, pady=16)
    frame.vibe_card = True
    if brutalist(parent):
        frame.configure(highlightthickness=2, highlightbackground="#151515")
        return frame
    for anchor, x, y, oval in [
        ("nw", 0, 0, (0, 0, 24, 24)), ("ne", 1, 0, (-12, 0, 12, 24)),
        ("sw", 0, 1, (0, -12, 24, 12)), ("se", 1, 1, (-12, -12, 12, 12)),
    ]:
        corner = tk.Canvas(frame, width=12, height=12, bg=parent.cget("bg"), highlightthickness=0)
        corner.create_oval(*oval, fill="white", outline="white")
        corner.place(relx=x, rely=y, anchor=anchor, bordermode="outside")
    return frame


def sidebar_icon(parent, kind):
    """A shared 24px slot keeps navigation text independent of glyph metrics."""
    image = Image.new("RGBA", (48, 48))
    draw = ImageDraw.Draw(image)
    color = "#647084"
    if kind == "home":
        draw.rounded_rectangle((10, 5, 38, 43), radius=7, outline=color, width=3)
        draw.line((19, 35, 29, 35), fill=color, width=3)
    elif kind == "expressions":
        for x in (13, 27):
            draw.rounded_rectangle((x, 13, x + 8, 35), radius=4, fill=color)
    elif kind == "settings":
        for y, x in ((13, 18), (25, 31), (37, 22)):
            draw.line((8, y, 40, y), fill=color, width=3)
            draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill=color)
    else:
        draw.ellipse((19, 19, 29, 29), fill=color)
    return ImageTk.PhotoImage(image.resize((24, 24), Image.Resampling.LANCZOS), master=parent)


def quota_readings(data):
    """Retain each source's own freshness; no stale reading looks live."""
    panel = data.get("quota", {})
    codex, x = panel.get("codex", {}), panel.get("grokbot", {})
    checked = data.get("quota_checked")
    aged = bool(checked) and time.time() - checked > 600
    return [
        (codex.get("weekly", {}), bool(aged or codex.get("stale") or not codex.get("valid"))),
        (codex.get("five_hour", {}), bool(aged or codex.get("five_hour", {}).get("stale"))),
        (x.get("weekly", {}), bool(aged or x.get("stale"))),
    ]


class DashboardView:
    def __init__(self, desktop):
        self.desktop = desktop
        root = desktop.root
        root.vibe_theme = getattr(root, "vibe_theme", "classic")
        root.configure(bg=BG)
        if not getattr(desktop, "view", None):
            root.geometry("1120x780")
        root.minsize(1040, 780)
        configure_ttk(root)
        self.last_face = None
        self.previous = {}
        self.events = []
        self.sidebar = tk.Frame(root, bg=SIDE, width=180)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        label(self.sidebar, "vibe", 25, bold=True).pack(anchor="w", padx=24, pady=(29, 0))
        label(self.sidebar, "桌面连接中心", 9, MUTED).pack(anchor="w", padx=24, pady=(1, 30))
        self.nav = {}
        self.sidebar_icons = {key: sidebar_icon(root, key) for key in ("home", "expressions", "settings", "device")}
        for key, title in [("home", "  设备概览"), ("expressions", "  表情管理"), ("settings", "  偏好设置")]:
            btn = button(self.sidebar, title, lambda page=key: self.show(page))
            btn.configure(image=self.sidebar_icons[key], compound="left", anchor="w",
                          padx=11, pady=8, highlightthickness=1)
            btn.pack(fill="x", padx=12, pady=4)
            self.nav[key] = btn
        label(self.sidebar, "我的设备", 9, MUTED).pack(anchor="w", padx=24, pady=(28, 8))
        self.device_nav = label(self.sidebar, "  Vibe StopWatch", 9, BLUE,
                                image=self.sidebar_icons["device"], compound="left", anchor="w", padx=11)
        self.device_nav.pack(fill="x", padx=13, pady=7)
        label(self.sidebar, f"Vibe Bridge  /  {__version__}", 9, MUTED).pack(
            side="bottom", anchor="w", padx=24, pady=24)
        label(self.sidebar, "关闭窗口后，仍在托盘运行", 8, MUTED).pack(side="bottom", anchor="w", padx=24)
        self.body = tk.Frame(root, bg=BG)
        self.body.pack(side="left", fill="both", expand=True, padx=24, pady=(24, 12))
        header = tk.Frame(self.body, bg=BG)
        header.pack(fill="x", pady=(0, 20))
        self.heading = label(header, "设备概览", 20, bold=True)
        self.heading.pack(side="left")
        self.badge = label(header, "●  正在启动", 9, MUTED)
        self.badge.pack(side="right", pady=7)
        theme_controls = tk.Frame(header, bg=BG)
        theme_controls.pack(side="right", padx=14)
        for name, title in (("classic", "经典"), ("brutalist", "新野兽派")):
            choice = button(theme_controls, title, lambda value=name: desktop.change_theme(value))
            choice.pack(side="left", padx=3)
            if root.vibe_theme == name:
                choice.configure(bg="#DCE4F5", state="disabled")
        footer = tk.Frame(self.body, bg=BG)
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        label(footer, textvariable=desktop.message, size=9, color=MUTED,
              wraplength=790, justify="left").pack(anchor="w")
        self.home = tk.Frame(self.body, bg=BG)
        self.settings = tk.Frame(self.body, bg=BG)
        self.expressions = tk.Frame(self.body, bg=BG)
        self.build_home()
        self.build_settings()
        self.build_expressions()
        self.show("home")

    def show(self, page):
        self.page = page
        pages = {"home": (self.home, "设备概览"), "settings": (self.settings, "偏好设置"),
                 "expressions": (self.expressions, "表情管理")}
        for frame, _ in pages.values():
            frame.pack_forget()
        frame, title = pages[page]
        frame.pack(fill="both", expand=True)
        self.heading.configure(text=title)
        for key, btn in self.nav.items():
            btn.configure(bg="#DCE4F5" if key == page else SIDE, fg=BLUE if key == page else "#647084")
        apply_theme(self.desktop.root)

    def build_home(self):
        self.home.columnconfigure(0, weight=4, uniform="main")
        self.home.columnconfigure(1, weight=5, uniform="main")
        self.home.rowconfigure(0, weight=1)
        left = tk.Frame(self.home, bg=BG)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        right = tk.Frame(self.home, bg=BG)
        right.grid(row=0, column=1, sticky="nsew")
        device = card(left)
        device.pack(fill="both", expand=True)
        label(device, "Vibe StopWatch", 14, bold=True).pack(anchor="w")
        label(device, "蓝牙连接 · 语音与 AI 额度", 9, MUTED).pack(anchor="w", pady=(4, 0))
        self.face = tk.Label(device, bg="white")
        self.face.pack(expand=True, pady=8)
        self.connection = label(device, "寻找设备", 11, bold=True)
        self.connection.pack()
        self.device_hint = label(device, "打开手表上的 Vibe，等待自动连接", 9, MUTED)
        self.device_hint.pack(pady=(5, 10))
        controls = tk.Frame(device, bg="white")
        controls.pack(fill="x")
        self.reconnect = button(controls, "重新连接", lambda: self.desktop.submit("reconnect"))
        self.reconnect.pack(side="left")
        button(controls, "偏好设置  →", lambda: self.show("settings")).pack(side="right")
        voice = card(left)
        voice.pack(fill="x", pady=(14, 0))
        row = tk.Frame(voice, bg="white")
        row.pack(fill="x")
        label(row, "语音输入", 11, bold=True).pack(side="left")
        self.mic = label(row, "未就绪", 9, MUTED)
        self.mic.pack(side="right")
        self.phase = label(voice, "等待语音输入", 16, bold=True)
        self.phase.pack(anchor="w", pady=(12, 6))
        label(voice, "按住设备 A 键说话，松开后输入文字", 9, MUTED).pack(anchor="w")
        label(voice, "输入法麦克风：CABLE Output", 9, MUTED).pack(anchor="w", pady=(5, 0))
        quota = card(right)
        quota.pack(fill="x")
        row = tk.Frame(quota, bg="white")
        row.pack(fill="x", pady=(0, 6))
        label(row, "AI 额度", 12, bold=True).pack(side="left")
        button(row, "刷新额度", lambda: self.desktop.submit("refresh")).pack(side="right")
        self.quota_widgets = []
        for title, color in zip(["Codex · 每周", "Codex · 五小时", "X · 共享周额度"], COLORS, strict=True):
            line = tk.Frame(quota, bg="white")
            line.pack(fill="x", pady=(9, 0))
            label(line, title, 10).pack(side="left")
            value = label(line, "--", 17, color, True)
            value.pack(side="right")
            bar = tk.Canvas(quota, bg="white", height=7, highlightthickness=0)
            bar.pack(fill="x", pady=(7, 5))
            hint = label(quota, "等待额度数据", 8, MUTED)
            hint.pack(anchor="w")
            self.quota_widgets.append((value, bar, hint))
        self.checked = label(quota, "尚未同步 · 显示剩余额度", 8, MUTED)
        self.checked.pack(anchor="w", pady=(15, 0))
        activity = card(right)
        activity.pack(fill="both", expand=True, pady=(14, 0))
        label(activity, "最近活动", 11, bold=True).pack(anchor="w")
        self.activity = label(activity, "等待 Bridge 状态更新", 9, MUTED, justify="left", anchor="nw")
        self.activity.pack(fill="both", expand=True, pady=(13, 6))
        self.error = label(activity, "", 9, "#B56C45", wraplength=365, justify="left")
        self.error.pack(anchor="w")
        self.draw_face({}, quota_readings({}))

    def build_settings(self):
        general = card(self.settings)
        general.pack(fill="x")
        label(general, "日常偏好", 13, bold=True).pack(anchor="w")
        label(general, "保存后即时生效，下次启动沿用。", 9, MUTED).pack(anchor="w", pady=(4, 18))
        self.desktop.idle = tk.BooleanVar(value=True)
        self.desktop.x_usage = tk.BooleanVar(value=True)
        self.desktop.interval = tk.StringVar(value="18")
        self.desktop.poll = tk.StringVar(value="300")
        for title, hint, variable in [
            ("空闲小动作", "设备空闲时轮换眨眼、侧看等表情", self.desktop.idle),
            ("X 共享周额度", "通过本机官方 Grok 登录读取额度", self.desktop.x_usage),
        ]:
            row = tk.Frame(general, bg="white")
            row.pack(fill="x", pady=8)
            toggle(row, title, variable).pack(side="left")
            label(row, hint, 9, MUTED).pack(side="right")
        fields = tk.Frame(general, bg="white")
        fields.pack(fill="x", pady=12)
        for title, var, lo, hi in [
            ("动作间隔", self.desktop.interval, 8, 120),
            ("额度刷新间隔", self.desktop.poll, 60, 3600),
        ]:
            row = tk.Frame(fields, bg="white")
            row.pack(fill="x", pady=7)
            label(row, title, 10, width=17, anchor="w").pack(side="left")
            stepper(row, var, lo, hi).pack(side="left")
            label(row, f"秒   /   {lo}–{hi}", 9, MUTED).pack(side="left", padx=14)
        button(general, "保存设置", self.desktop.save, True).pack(anchor="w", pady=(6, 0))
        interaction = card(self.settings)
        interaction.pack(fill="x", pady=14)
        label(interaction, "长眼睛表情", 13, bold=True).pack(anchor="w")
        label(interaction, "统一管理待机轮播、试播动作和状态表情。", 9, MUTED).pack(anchor="w", pady=(5, 14))
        controls = tk.Frame(interaction, bg="white")
        controls.pack(fill="x")
        button(controls, "打开表情管理  →", lambda: self.show("expressions")).pack(side="left")
        button(controls, "Grok Wi-Fi 配网  →", self.desktop.wifi_setup).pack(side="right")

    def build_expressions(self):
        controls = card(self.expressions)
        controls.pack(fill="x", pady=(0, 12))
        top = tk.Frame(controls, bg="white")
        top.pack(fill="x")
        self.expression_summary = label(top, "", 11, bold=True)
        self.expression_summary.pack(side="left")
        self.expression_save = button(top, "保存轮播选择", self.desktop.save_expressions, True)
        self.expression_save.pack(side="right")
        self.expression_reset = button(top, "撤销修改", self.reset_expressions)
        self.expression_reset.pack(side="right", padx=(0, 8))
        self.expression_hint = label(controls, "", 9, MUTED)
        self.expression_hint.pack(anchor="w", pady=(7, 0))
        row = tk.Frame(controls, bg="white")
        row.pack(fill="x", pady=(14, 0))
        self.expression_filter = tk.StringVar(value="全部")
        self.expression_tabs = {}
        for name in ("全部", "已应用", "未应用", "仅试播", "自动状态"):
            tab = button(row, name, lambda category=name: self.set_expression_filter(category))
            tab.configure(padx=12, pady=7)
            tab.pack(side="left", padx=(0, 6))
            self.expression_tabs[name] = tab

        self.expression_workspace = tk.Frame(self.expressions, bg=BG)
        self.expression_workspace.pack(fill="both", expand=True)
        self.expression_detail = card(self.expression_workspace)
        self.expression_detail.configure(width=258, padx=18, pady=16)
        self.expression_detail.pack(side="right", fill="y", padx=(14, 0))
        self.expression_detail.pack_propagate(False)
        label(self.expression_detail, "当前表情 · 静态预览", 8, MUTED).pack(anchor="w")
        self.expression_name = label(self.expression_detail, "", 15, bold=True)
        self.expression_name.pack(anchor="w", pady=(6, 10))
        self.expression_large = tk.Label(self.expression_detail, bg="#090E16")
        self.expression_large.pack()
        self.expression_kind = label(self.expression_detail, "", 9, BLUE)
        self.expression_kind.pack(anchor="w", pady=(10, 6))
        self.expression_description = label(self.expression_detail, "", 9, wraplength=212,
                                            justify="left", anchor="nw")
        self.expression_description.pack(fill="x")
        ttk.Separator(self.expression_detail).pack(fill="x", pady=12)
        selection = tk.Frame(self.expression_detail, bg="white")
        selection.pack(fill="x")
        self.expression_toggle = toggle(selection, "加入待机轮播", tk.BooleanVar())
        self.expression_preview_note = label(selection, "仅试播，不参与随机待机。", 9, MUTED,
                                             wraplength=212, justify="left")
        self.expression_preview = button(self.expression_detail, "在设备上试播", self.preview_selected, True)
        self.expression_preview.pack(fill="x", pady=(14, 0))
        self.expression_detail_hint = label(self.expression_detail, "", 9, MUTED,
                                            wraplength=212, justify="left", anchor="nw")
        self.expression_detail_hint.pack(fill="x", pady=(10, 0))

        browser = tk.Frame(self.expression_workspace, bg=BG)
        browser.pack(side="left", fill="both", expand=True)
        canvas = self.expression_canvas = tk.Canvas(browser, bg=BG, highlightthickness=0, yscrollincrement=24)
        scrollbar = ttk.Scrollbar(browser, orient="vertical", command=canvas.yview,
                                  style="Vibe.Vertical.TScrollbar")
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        canvas.configure(yscrollcommand=scrollbar.set)
        content = tk.Frame(canvas, bg=BG)
        window = canvas.create_window(0, 0, window=content, anchor="nw")
        content.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
        self.expression_columns = 3

        def resize(event):
            canvas.itemconfigure(window, width=event.width)
            columns = 3 if event.width >= 580 else 2
            if columns != self.expression_columns:
                self.expression_columns = columns
                self.filter_expressions()

        canvas.bind("<Configure>", resize)
        self.expression_grid = tk.Frame(content, bg=BG)
        self.expression_grid.pack(fill="x")
        self.expression_empty = label(self.expression_grid, "当前分类没有动作。", 10, MUTED)
        for column in range(3):
            self.expression_grid.columnconfigure(column, weight=1, uniform="expressions")
        self.expression_vars, self.expression_cards, self.expression_buttons = [], [], []
        self.expression_statuses, self.expression_images = [], []
        self.selected_expression = 0
        for index, (key, title, _hint) in enumerate(EXPRESSION_CATALOG):
            tile = card(self.expression_grid)
            tile.configure(padx=10, pady=12, highlightthickness=1, highlightbackground="white")
            variable = tk.BooleanVar(value=bool(DEFAULT_IDLE_MASK & (1 << index)))
            self.expression_vars.append(variable)
            self.expression_cards.append(tile)
            image = self.expression_thumbnail(key, (140, 62))
            self.expression_images.append(image)
            choose = tk.Button(tile, image=image, text=title, compound="top",
                               command=lambda i=index: self.select_expression(i),
                               bg="white", activebackground="white", fg=INK, relief="flat", bd=0,
                               font=("Microsoft YaHei UI", 10), padx=0, pady=5, cursor="hand2", takefocus=True)
            choose.pack(fill="x")
            status = label(tile, "", 8, BLUE)
            status.pack(pady=(5, 0))
            self.expression_statuses.append(status)
            variable.trace_add("write", lambda *_: self.filter_expressions())
        self.expression_buttons.append(self.expression_preview)
        states = self.expression_states = card(content)
        label(states, "自动状态与触发条件", 12, bold=True).pack(anchor="w")
        label(states, "由设备或电脑的真实状态触发，不参与随机轮播。", 9, MUTED).pack(anchor="w", pady=(5, 16))
        for title, trigger, hint in STATE_EXPRESSIONS:
            row = tk.Frame(states, bg="white")
            row.pack(fill="x", pady=(0, 16))
            line = tk.Frame(row, bg="white")
            line.pack(fill="x")
            label(line, title, 10, bold=True).pack(side="left")
            label(line, trigger, 9, BLUE).pack(side="right")
            label(row, hint, 9, MUTED, wraplength=650, justify="left").pack(anchor="w", pady=(4, 0))

        def bind_scroll(widget):
            widget.bind("<MouseWheel>", lambda event: canvas.yview_scroll(-int(event.delta / 120), "units"))
            for child in widget.winfo_children():
                bind_scroll(child)

        bind_scroll(content)
        self.filter_expressions()

    def set_expression_filter(self, category):
        self.expression_filter.set(category)
        self.filter_expressions()
        self.expression_canvas.yview_moveto(0)

    def reset_expressions(self):
        self.load_expressions({"idle_expression_mask": getattr(self, "saved_expression_mask", DEFAULT_IDLE_MASK)})

    def preview_selected(self):
        self.desktop.submit("expression", EXPRESSION_CATALOG[self.selected_expression][0])

    def select_expression(self, index):
        self.selected_expression = index
        key, title, hint = EXPRESSION_CATALOG[index]
        self.expression_name.configure(text=title)
        self.expression_large_image = self.expression_thumbnail(key)
        self.expression_large.configure(image=self.expression_large_image)
        description = hint.removeprefix("功能候选，仅试播；").replace("；默认未加入轮播。", "。")
        self.expression_description.configure(text=description)
        preview_only = key in PREVIEW_ONLY
        self.expression_toggle.pack_forget()
        self.expression_preview_note.pack_forget()
        if preview_only:
            self.expression_preview_note.pack(anchor="w")
        else:
            self.expression_toggle.configure(variable=self.expression_vars[index])
            self.expression_toggle.pack(anchor="w")
        applied = bool(getattr(self, "saved_expression_mask", DEFAULT_IDLE_MASK) & (1 << index))
        self.expression_kind.configure(text="功能候选 · 仅试播" if preview_only else
                                       "已应用于待机轮播" if applied else "生活表情 · 未加入轮播")
        for i, tile in enumerate(self.expression_cards):
            tile.configure(highlightbackground=BLUE if i == index else "white")
        apply_theme(self.desktop.root)

    def expression_thumbnail(self, key, size=(180, 80)):
        image = Image.new("RGB", (360, 160), "#090E16")
        draw = ImageDraw.Draw(image)
        for side, cx in enumerate((138, 222)):
            height, cy = 126, 80
            if key in ("wink", "combo") and side == 0 or key in ("double_blink", "sleep", "neutral"):
                height = 10
            if key in ("drowsy", "waiting"):
                height = 40 if key == "drowsy" else 85
            if key == "puzzled" and side == 0:
                height = 35
            if key == "thinking":
                height = 65 if side else 110
            if key in ("surprise", "listen", "wake", "connected"):
                height = 140 if key in ("surprise", "listen") else 105
            if key == "shy":
                height, cy = 85, 90
                cx -= 10
            if key == "shake":
                cx += 14
            if key == "fault":
                height = 85 if side else 60
                cy += -8 if side else 8
            if key == "curious":
                cx += 9
                cy += 6 if side else -9
            if key == "glance":
                cx -= 18
            if key == "nod":
                cy += 12
            if key in ("happy", "laugh"):
                draw.arc((cx - 24, 60, cx + 24, 103), 190, 350, fill="#83C9F4",
                         width=22 if key == "laugh" else 9)
            else:
                draw.rounded_rectangle((cx - 22, cy - height / 2, cx + 22, cy + height / 2),
                                       radius=min(22, height / 2), fill="#83C9F4")
                if key == "sad":
                    top = cy - height / 2
                    edge = cx + (22 if not side else -22)
                    draw.polygon(((cx - 24, top - 2), (cx + 24, top - 2), (edge, top + 22)), fill="#090E16")
        return ImageTk.PhotoImage(image.resize(size, Image.Resampling.LANCZOS), master=self.desktop.root)

    def load_expressions(self, settings):
        self.saved_expression_mask = settings.get("idle_expression_mask", DEFAULT_IDLE_MASK)
        self.loading_expressions = True
        for index, variable in enumerate(self.expression_vars):
            variable.set(bool(self.saved_expression_mask & (1 << index)))
        self.loading_expressions = False
        self.filter_expressions()

    def filter_expressions(self):
        if getattr(self, "loading_expressions", False):
            return
        saved = getattr(self, "saved_expression_mask", DEFAULT_IDLE_MASK)
        mask = sum(1 << i for i, var in enumerate(self.expression_vars) if var.get())
        self.expression_dirty = mask != saved
        summary = f"{len(EXPRESSION_CATALOG)} 个表情  ·  {saved.bit_count()} 个已加入轮播"
        self.expression_summary.configure(text=summary +
                                          (f"  ·  {mask.bit_count()} 个待保存" if self.expression_dirty else ""))
        self.expression_save.configure(text="保存轮播选择" + (" *" if self.expression_dirty else ""))
        self.expression_reset.configure(state="normal" if self.expression_dirty else "disabled")
        self.expression_empty.grid_forget()
        category = self.expression_filter.get()
        counts = {"全部": len(EXPRESSION_CATALOG), "已应用": saved.bit_count(),
                  "未应用": len(IDLE_EXPRESSIONS) - saved.bit_count(), "仅试播": len(PREVIEW_ONLY),
                  "自动状态": len(STATE_EXPRESSIONS)}
        for name, tab in self.expression_tabs.items():
            tab.configure(text=f"{name}  {counts[name]}", bg=BLUE if name == category else "white",
                          fg="white" if name == category else MUTED)
        states = category == "自动状态"
        if states:
            self.expression_grid.pack_forget()
            self.expression_states.pack(fill="x")
            self.expression_detail.pack_forget()
        else:
            self.expression_states.pack_forget()
            self.expression_grid.pack(fill="x")
            self.expression_detail.pack(side="right", fill="y", padx=(14, 0), before=self.expression_canvas.master)
        columns = self.expression_columns
        for column in range(3):
            self.expression_grid.columnconfigure(column, weight=1 if column < columns else 0,
                                                 uniform="expressions" if column < columns else "")
        visible = []
        for index, tile in enumerate(self.expression_cards):
            preview_only = EXPRESSION_CATALOG[index][0] in PREVIEW_ONLY
            applied = bool(saved & (1 << index))
            self.expression_statuses[index].configure(
                text=("仅试播" if preview_only else "已加入轮播" if applied else "未加入轮播") +
                (" · 有修改" if self.expression_vars[index].get() != applied else ""),
                fg=BLUE if applied else MUTED)
            tile.grid_forget()
            if (category == "全部" or category == "仅试播" and preview_only
                    or not preview_only and (category == "已应用" and applied or category == "未应用" and not applied)):
                order = len(visible)
                tile.grid(row=order // columns, column=order % columns, sticky="nsew", padx=(0, 10), pady=(0, 12))
                visible.append(index)
        if not visible and not states:
            self.expression_empty.grid(row=0, column=0, columnspan=columns, pady=30)
            self.expression_detail.pack_forget()
        if visible:
            self.select_expression(self.selected_expression if self.selected_expression in visible else visible[0])

    def draw_face(self, data, readings):
        signature = (data.get("connection"), data.get("phase"),
                     tuple((r.get("left_pct"), stale) for r, stale in readings),
                     data.get("settings", {}).get("grok_usage"))
        if signature == self.last_face:
            return
        self.last_face = signature
        scale, size = 3, 240
        image = Image.new("RGB", (270 * scale, 270 * scale), "white")
        draw = ImageDraw.Draw(image)

        def box(values):
            return tuple(int(v * scale) for v in values)

        draw.ellipse(box((7, 9, 263, 265)), fill="#E8EBF1")
        draw.ellipse(box((7, 5, 263, 261)), fill="#272C35")
        draw.ellipse(box((15, 13, 255, 253)), fill="#090E16")
        draw.ellipse(box((23, 21, 247, 245)), outline="#26303D", width=9 * scale)
        for index, (radius, width, start, direction) in enumerate([
            (112, 4, 90, 1), (107, 4, 90, 1), (112, 9, 90, -1),
        ]):
            reading, stale = readings[index]
            value = reading.get("left_pct")
            if index == 2 and data.get("settings", {}).get("grok_usage") is False:
                value = None
            if value is None or value <= 0:
                continue
            extent = 180 * min(100, max(0, value)) / 100
            begin, end = (start, start + extent) if direction == 1 else (start - extent, start)
            draw.arc(box((135 - radius, 133 - radius, 135 + radius, 133 + radius)),
                     begin, end, fill="#4C5362" if stale else COLORS[index], width=width * scale)
        connected = data.get("connection") == "connected" or data.get("wifi_connection") == "connected"
        phase = data.get("phase", "idle")
        color = {"recording": "#7DE4B4", "processing": "#D6B1FF", "error": "#F29788"}.get(phase, "#83C9F4")
        height = 76 if connected else 10
        for x in (102, 143):
            draw.rounded_rectangle(box((x, 132 - height / 2, x + 27, 132 + height / 2)),
                                   radius=13 * scale, fill=color if connected else "#667084")
        self.face_image = ImageTk.PhotoImage(
            image.resize((size, size), Image.Resampling.LANCZOS), master=self.desktop.root)
        self.face.configure(image=self.face_image)

    def update(self, data):
        data = dict(data)
        wifi = data.get("wifi_connection") == "connected"
        if wifi and data.get("wifi_phase") in ("recording", "processing", "error"):
            data["phase"] = data["wifi_phase"]
        ble = data.get("connection") == "connected"
        connected = ble or wifi
        connection = CONNECTIONS.get(data.get("connection"), "状态未知")
        if wifi:
            connection = "蓝牙 / Wi-Fi 已连接" if ble else "Wi-Fi 已连接"
        phase = PHASES.get(data.get("phase"), "状态未知")
        self.badge.configure(text=f"●  {connection}", fg="#529A78" if connected else MUTED)
        self.device_nav.configure(fg=BLUE if connected else MUTED)
        self.connection.configure(text=connection)
        hint = "普通输入走蓝牙 · Grok 对话走 Wi-Fi" if ble and wifi else (
            "Grok Wi-Fi 就绪 · 普通输入等待蓝牙" if wifi else
            "蓝牙就绪 · Grok 等待 Wi-Fi" if ble else "打开手表上的 Vibe，等待自动连接")
        self.device_hint.configure(text=hint)
        self.phase.configure(text=phase, fg="#459F80" if data.get("phase") == "recording" else INK)
        self.mic.configure(text="● 麦克风就绪" if data.get("microphone") else "○ 麦克风未就绪",
                           fg="#529A78" if data.get("microphone") else MUTED)
        busy = data.get("phase") in ("recording", "processing")
        self.reconnect.configure(state="disabled" if busy else "normal")
        for preview in self.expression_buttons:
            preview.configure(state="disabled" if busy or not connected else "normal")
        self.expression_save.configure(state="normal" if "settings" in data else "disabled")
        settings = data.get("settings", {})
        if settings and settings.get("idle_expression_mask", DEFAULT_IDLE_MASK) != getattr(
                self, "saved_expression_mask", None):
            self.load_expressions(settings)
        hint = ("待机轮播已暂停，可在偏好设置中开启。" if settings.get("idle_animations") is False else
                f"轮播间隔 {settings.get('idle_seconds', 18)} 秒；全部取消则停止小动作。")
        self.expression_hint.configure(text=hint)
        self.expression_detail_hint.configure(text="录音期间暂停试播，请结束录音后再操作。" if busy else
                                              "设备未连接，连接后可试播。" if not connected else
                                              "设备已连接，可试播。轮播修改需保存。")
        readings = quota_readings(data)
        widgets = zip(readings, self.quota_widgets, strict=True)
        for index, ((reading, stale), (value_label, bar, hint)) in enumerate(widgets):
            value = reading.get("left_pct")
            disabled = index == 2 and data.get("settings", {}).get("grok_usage") is False
            value_label.configure(text="已关闭" if disabled else "--" if value is None else f"{value}%",
                                  fg=MUTED if disabled or stale or value is None else COLORS[index])
            bar.delete("all")
            width = max(1, bar.winfo_width())
            bar.create_rectangle(0, 0, width, 7, fill="#F0F2F7", outline="")
            if value is not None and not disabled:
                bar.create_rectangle(0, 0, width * min(100, max(0, value)) / 100, 7,
                                     fill="#C4C9D4" if stale else COLORS[index], outline="")
            reset = reading.get("reset_in", "--")
            hint.configure(text="可在偏好设置中开启" if disabled else "等待额度数据" if value is None else
                           f"{'缓存 · 已过期' if stale else '剩余额度'}   /   {reset} 后重置")
        checked = data.get("quota_checked")
        self.checked.configure(text=f"最近检查 {time.strftime('%H:%M:%S', time.localtime(checked))} · 显示剩余额度"
                               if checked else "尚未同步 · 显示剩余额度")
        error = data.get("error") or data.get("codex_error") or data.get("x_error") or ""
        self.error.configure(text=error)
        for key, text in [("connection", connection), ("phase", phase), ("quota_checked", "已检查 AI 额度"),
                          ("microphone", "虚拟麦克风已就绪" if data.get("microphone") else "虚拟麦克风未就绪")]:
            if key in data and data[key] != self.previous.get(key):
                self.events.insert(0, f"{time.strftime('%H:%M:%S')}    {text}")
        self.events = self.events[:4]
        self.activity.configure(text="\n\n".join(self.events))
        self.previous = data
        self.draw_face(data, readings)
        apply_theme(self.desktop.root)
