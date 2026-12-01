"""Windows tray and local status/settings window; BLE stays on its MTA worker."""
import asyncio
import ctypes
import logging
import queue
import threading
import tkinter as tk

import pystray
from PIL import Image, ImageDraw, ImageTk

from . import __version__
from .config import Config
from .desktop_state import DesktopState
from .desktop_view import DashboardView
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
        self.root.vibe_theme = Config.load(state.config_path).desktop_theme
        self.icon_photo = ImageTk.PhotoImage(tray_image(), master=self.root)
        self.root.iconphoto(True, self.icon_photo)
        self.root.title(f"Vibe Bridge {__version__}")
        self.root.withdraw()
        self.root.protocol("WM_DELETE_WINDOW", self.root.withdraw)
        self.message = tk.StringVar(value="关闭窗口后，Bridge 继续在托盘运行。")
        self.view = DashboardView(self)
        self.loaded_settings = False
        item = pystray.MenuItem
        self.icon = pystray.Icon("Vibe Bridge", tray_image(), "Vibe Bridge · 正在启动", pystray.Menu(
            item("状态与设置", lambda *_: self.actions.put("show"), default=True),
            item("表情管理", lambda *_: self.actions.put("show_expressions")),
            item("Wi-Fi 配网", lambda *_: self.actions.put("wifi_setup")),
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

    def wifi_setup(self):
        import socket
        from tkinter import messagebox, ttk

        from .wifi_voice import load_settings
        directory = self.state.config_path.parent / ".state"
        settings = load_settings(directory) or {}
        window = tk.Toplevel(self.root)
        window.title("Vibe · Wi-Fi 配网")
        window.geometry("480x310")
        window.resizable(False, False)
        body = ttk.Frame(window, padding=24)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="手表连接 2.4GHz Wi-Fi，电脑可继续使用网线。",
                  wraplength=425).pack(anchor="w", pady=(0, 12))
        host = settings.get("host", "")
        if not host:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                try:
                    probe.connect(("192.0.2.1", 9))  # Route lookup only; no packet is sent.
                    host = probe.getsockname()[0]
                except OSError:
                    pass
        values = {}
        for label, key, default in (("Wi-Fi 名称", "ssid", ""), ("Wi-Fi 密码", "password", ""),
                                    ("电脑局域网 IPv4", "host", host)):
            row = ttk.Frame(body)
            row.pack(fill="x", pady=6)
            ttk.Label(row, text=label, width=19).pack(side="left")
            variable = tk.StringVar(value=settings.get(key, default))
            values[key] = variable
            ttk.Entry(row, textvariable=variable, show="●" if key == "password" else "").pack(fill="x", expand=True)

        def save():
            value = {key: variable.get() for key, variable in values.items()}
            if not value["ssid"] or not value["host"]:
                messagebox.showerror("Wi-Fi 配网", "请填写 Wi-Fi 名称和电脑 IPv4。", parent=window)
                return
            self.submit("wifi", value)
            window.destroy()

        ttk.Label(body, text="保存后通过已配对蓝牙下发；请先打开手表 Vibe。", wraplength=425).pack(anchor="w", pady=12)
        ttk.Button(body, text="保存并连接", command=save).pack(anchor="e")
        window.lift()

    def save(self):
        try:
            values = {"idle_animations": self.idle.get(), "idle_seconds": int(self.interval.get()),
                      "grok_usage": self.x_usage.get(), "quota_poll_seconds": int(self.poll.get())}
        except (ValueError, tk.TclError):
            self.message.set("间隔请输入整数：动作 8–120 秒，额度 60–3600 秒。")
            return
        self.submit("settings", values)

    def save_expressions(self):
        mask = sum(1 << index for index, variable in enumerate(self.view.expression_vars) if variable.get())
        self.submit("expressions", {"idle_expression_mask": mask})

    def change_theme(self, theme):
        if theme == self.root.vibe_theme or any(action == "theme" for action, _ in self.pending):
            return
        self.submit("theme", {"desktop_theme": theme})

    def rebuild_theme(self, theme):
        """Recreate native controls while retaining all unsaved UI state."""
        view = self.view
        draft = (self.idle.get(), self.x_usage.get(), self.interval.get(), self.poll.get())
        expressions = [variable.get() for variable in view.expression_vars]
        saved_mask = getattr(view, "saved_expression_mask", None)
        page, category, selected = view.page, view.expression_filter.get(), view.selected_expression
        scroll = view.expression_canvas.yview()[0]
        events, previous = view.events, view.previous
        view.sidebar.destroy()
        view.body.destroy()
        self.root.vibe_theme = theme
        self.view = DashboardView(self)
        self.idle.set(draft[0])
        self.x_usage.set(draft[1])
        self.interval.set(draft[2])
        self.poll.set(draft[3])
        if saved_mask is not None:
            self.view.saved_expression_mask = saved_mask
        self.view.loading_expressions = True
        for variable, value in zip(self.view.expression_vars, expressions, strict=True):
            variable.set(value)
        self.view.loading_expressions = False
        self.view.expression_filter.set(category)
        self.view.selected_expression = selected
        self.view.filter_expressions()
        self.view.events, self.view.previous = events, previous
        self.view.show(page)
        self.view.update(self.state.snapshot())
        self.root.update_idletasks()
        self.view.expression_canvas.yview_moveto(scroll)

    def tick(self):
        while not self.actions.empty():
            action = self.actions.get_nowait()
            if action in ("show", "show_expressions"):
                if action == "show_expressions":
                    self.view.show("expressions")
                self.root.deiconify()
                self.root.lift()
            elif action == "quit":
                self.closing = True
                self.state.stop()
                self.message.set("正在停止录音、断开连接并退出…")
            elif action == "wifi_setup":
                self.wifi_setup()
            else:
                self.submit(action)
        for action, future in list(self.pending):
            if future.done():
                self.pending.remove((action, future))
                try:
                    future.result()
                    if action == "theme":
                        self.rebuild_theme(self.state.snapshot()["settings"]["desktop_theme"])
                    self.message.set({"settings": "设置已保存。", "expression": "已发送表情试播请求。",
                                      "wifi": "Wi-Fi 已保存，已连接的手表将自动接收配置。",
                                      "theme": "主题已切换并保存，下次启动沿用。",
                                      "expressions": "待机表情已保存，设备下次轮播使用新选择。",
                                      "refresh": "已请求刷新额度。", "reconnect": "已请求重新连接。"}[action])
                except Exception as exc:
                    self.message.set(str(exc) or "操作未完成")
        data = self.state.snapshot()
        self.view.update(data)
        self.icon.title = f"Vibe Bridge · {self.view.connection.cget('text')} · {self.view.phase.cget('text')}"
        if not self.loaded_settings and "settings" in data:
            settings = data["settings"]
            self.idle.set(settings["idle_animations"])
            self.interval.set(str(settings["idle_seconds"]))
            self.x_usage.set(settings["grok_usage"])
            self.poll.set(str(settings["quota_poll_seconds"]))
            self.view.load_expressions(settings)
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
