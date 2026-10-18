"""Windows tray and local status/settings window; BLE stays on its MTA worker."""
import asyncio
import ctypes
import logging
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk

import pystray
from PIL import Image, ImageDraw, ImageTk

from . import __version__
from .config import Config
from .desktop_state import EXPRESSIONS, DesktopState
from .runtime import start_health

LOG = logging.getLogger("m5vibe")


def tray_image():
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((1, 1, 63, 63), fill="#05080D")
    draw.arc((5, 5, 59, 59), 90, 270, fill="#74E3F3", width=3)
    draw.arc((10, 10, 54, 54), 90, 270, fill="#FFBB68", width=3)
    draw.arc((5, 5, 59, 59), 270, 450, fill="#B39AFF", width=7)
    for x in (23, 35):
        draw.rounded_rectangle((x, 20, x + 7, 41), radius=4, fill="#83C9F4")
    return image


class Desktop:
    def __init__(self, state):
        self.state = state
        self.actions = queue.Queue()
        self.pending = []
        self.closing = False
        self.root = tk.Tk()
        self.icon_photo = ImageTk.PhotoImage(tray_image(), master=self.root)
        self.root.iconphoto(True, self.icon_photo)
        self.root.title(f"Vibe Bridge {__version__}")
        self.root.geometry("620x560")
        self.root.minsize(540, 500)
        self.root.withdraw()
        self.root.protocol("WM_DELETE_WINDOW", self.root.withdraw)
        self.message = tk.StringVar(value="设置实时生效；关闭窗口后继续在托盘运行。")
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=20, pady=(20, 10))
        status = ttk.Frame(self.notebook, padding=18)
        settings = ttk.Frame(self.notebook, padding=18)
        self.notebook.add(status, text="状态")
        self.notebook.add(settings, text="设置与互动")
        self.labels = {}
        for row, (key, text) in enumerate([
            ("connection", "设备连接"), ("microphone", "虚拟麦克风"), ("phase", "语音状态"),
            ("weekly", "Codex 周剩余"), ("five", "Codex 五小时剩余"),
            ("x", "X 共享周剩余"), ("updated", "额度检查"), ("error", "当前提示"),
        ]):
            ttk.Label(status, text=text).grid(row=row, column=0, sticky="nw", padx=(0, 22), pady=9)
            value = tk.StringVar(value="等待 Bridge")
            self.labels[key] = value
            ttk.Label(status, textvariable=value, wraplength=330).grid(row=row, column=1, sticky="w", pady=9)
        status.columnconfigure(1, weight=1)
        buttons = ttk.Frame(status)
        buttons.grid(row=8, columnspan=2, sticky="w", pady=14)
        ttk.Button(buttons, text="刷新额度", command=lambda: self.submit("refresh")).pack(side="left", padx=(0, 12))
        ttk.Button(buttons, text="重新连接", command=lambda: self.submit("reconnect")).pack(side="left")
        self.idle = tk.BooleanVar(value=True)
        self.x_usage = tk.BooleanVar(value=True)
        self.interval = tk.StringVar(value="18")
        self.poll = tk.StringVar(value="300")
        ttk.Checkbutton(settings, text="空闲时播放小动作", variable=self.idle).pack(anchor="w", pady=7)
        fields = ttk.Frame(settings)
        fields.pack(fill="x", pady=10)
        for row, (text, variable, lo, hi) in enumerate([
            ("空闲动作间隔（秒）", self.interval, 8, 120),
            ("额度轮询间隔（秒）", self.poll, 60, 3600),
        ]):
            ttk.Label(fields, text=text).grid(row=row, column=0, sticky="w", pady=8, padx=(0, 14))
            ttk.Spinbox(fields, textvariable=variable, from_=lo, to=hi, width=10).grid(row=row, column=1)
        ttk.Checkbutton(settings, text="读取 X 共享周额度", variable=self.x_usage).pack(anchor="w", pady=7)
        ttk.Button(settings, text="保存设置", command=self.save).pack(anchor="w", pady=12)
        ttk.Separator(settings).pack(fill="x", pady=12)
        ttk.Label(settings, text="设备表情试播（需连接新版固件，录音时暂停）").pack(anchor="w", pady=6)
        self.expression = tk.StringVar(value=next(iter(EXPRESSIONS.values())))
        ttk.Combobox(settings, textvariable=self.expression, values=list(EXPRESSIONS.values()),
                     state="readonly", width=22).pack(anchor="w", pady=6)
        ttk.Button(settings, text="在设备上试播", command=self.preview).pack(anchor="w", pady=8)
        ttk.Label(self.root, textvariable=self.message, wraplength=570).pack(anchor="w", padx=24, pady=(0, 16))
        self.loaded_settings = False
        item = pystray.MenuItem
        self.icon = pystray.Icon("Vibe Bridge", tray_image(), "Vibe Bridge · 正在启动", pystray.Menu(
            item("状态与设置", lambda *_: self.actions.put("show"), default=True),
            item("刷新额度", lambda *_: self.actions.put("refresh")),
            item("重新连接", lambda *_: self.actions.put("reconnect")),
            pystray.Menu.SEPARATOR,
            item("退出 Bridge", lambda *_: self.actions.put("quit")),
        ))

    def submit(self, action, value=None):
        try:
            self.pending.append((action, self.state.submit(action, value)))
            self.message.set("正在处理…")
        except RuntimeError as exc:
            self.message.set(str(exc))

    def save(self):
        try:
            values = {"idle_animations": self.idle.get(), "idle_seconds": int(self.interval.get()),
                      "grok_usage": self.x_usage.get(), "quota_poll_seconds": int(self.poll.get())}
        except (ValueError, tk.TclError):
            self.message.set("间隔请输入整数：动作 8–120 秒，额度 60–3600 秒。")
            return
        self.submit("settings", values)

    def preview(self):
        name = next(key for key, label in EXPRESSIONS.items() if label == self.expression.get())
        self.submit("expression", name)

    def tick(self):
        while not self.actions.empty():
            action = self.actions.get_nowait()
            if action == "show":
                self.root.deiconify()
                self.root.lift()
            elif action == "quit":
                self.closing = True
                self.state.stop()
                self.message.set("正在停止录音、断开连接并退出…")
            else:
                self.submit(action)
        for action, future in list(self.pending):
            if future.done():
                self.pending.remove((action, future))
                try:
                    future.result()
                    self.message.set({"settings": "设置已保存。", "expression": "已发送表情试播请求。",
                                      "refresh": "已请求刷新额度。", "reconnect": "已请求重新连接。"}[action])
                except Exception as exc:
                    self.message.set(str(exc) or "操作未完成")
        data = self.state.snapshot()
        connection = {"starting": "正在启动", "searching": "寻找设备，请打开 Vibe", "connecting": "正在连接",
                      "connected": "已连接", "disconnected": "已断开，自动重连中", "stopped": "已停止"}
        self.labels["connection"].set(connection.get(data.get("connection"), "未知"))
        self.labels["microphone"].set("已就绪 · VB-CABLE" if data.get("microphone") else "未就绪")
        self.labels["phase"].set({"idle": "空闲", "recording": "正在录音", "processing": "正在处理",
                                  "error": "录音中断"}.get(data.get("phase"), "未知"))
        panel = data.get("quota", {})
        codex = panel.get("codex", {})
        aged = bool(checked_at := data.get("quota_checked")) and time.time() - checked_at > 600
        for key, reading, stale in [
            ("weekly", codex.get("weekly", {}), codex.get("stale") or not codex.get("valid")),
            ("five", codex.get("five_hour", {}), codex.get("five_hour", {}).get("stale")),
            ("x", panel.get("grokbot", {}).get("weekly", {}), panel.get("grokbot", {}).get("stale")),
        ]:
            value = reading.get("left_pct")
            self.labels[key].set("暂无数据" if value is None else f"{value}%" +
                                 (" · 已过期 / 缓存" if stale or aged else ""))
        if data.get("settings", {}).get("grok_usage") is False:
            self.labels["x"].set("已关闭")
        checked = data.get("quota_checked")
        self.labels["updated"].set(time.strftime("%H:%M:%S", time.localtime(checked)) if checked else "尚未完成")
        self.labels["error"].set(data.get("error") or data.get("codex_error") or data.get("x_error") or "正常")
        self.icon.title = f"Vibe Bridge · {self.labels['connection'].get()} · {self.labels['phase'].get()}"
        if not self.loaded_settings and "settings" in data:
            settings = data["settings"]
            self.idle.set(settings["idle_animations"])
            self.interval.set(str(settings["idle_seconds"]))
            self.x_usage.set(settings["grok_usage"])
            self.poll.set(str(settings["quota_poll_seconds"]))
            self.loaded_settings = True
        if self.closing and self.state.finished.is_set():
            self.icon.stop()
            self.root.destroy()
            return
        self.root.after(300, self.tick)


def run_desktop(args, execute):
    Config.load(args.config)  # Reject invalid configuration before acquiring the instance lock.
    server = start_health()
    if server is None:
        print("Vibe Bridge is already running")
        return 0
    state = DesktopState(args.config, server)
    try:
        desktop = Desktop(state)
        desktop.icon.run_detached()
    except BaseException:
        server.shutdown()
        server.server_close()
        raise

    def worker():
        result = ctypes.windll.ole32.CoInitializeEx(None, 0)
        try:
            if result not in (0, 1):
                raise RuntimeError("Windows COM MTA initialization failed")
            asyncio.run(execute(args, dashboard=state))
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            LOG.exception("Bridge stopped")
            state.publish(error=str(exc) or type(exc).__name__)
            desktop.actions.put("show")
        finally:
            server.shutdown()
            server.server_close()
            if result in (0, 1):
                ctypes.windll.ole32.CoUninitialize()
            state.publish(connection="stopped", microphone=False)
            state.finished.set()

    threading.Thread(target=worker, name="Vibe BLE", daemon=True).start()
    if args.show:
        desktop.actions.put("show")
    desktop.root.after(100, desktop.tick)
    try:
        desktop.root.mainloop()
    finally:
        state.stop()
        state.finished.wait(8)
        desktop.icon.stop()
    return 0
