"""Thread boundary between the tray UI and the BLE event loop. No credentials cross it."""
import asyncio
import threading
from copy import deepcopy

EXPRESSIONS = {
    "wink": "俏皮眨眼", "curious": "好奇歪头", "happy": "开心弯眼",
    "glance": "左顾右盼", "double_blink": "双眨", "nod": "轻轻点头",
}
SETTING_KEYS = {"idle_animations", "idle_seconds", "grok_usage", "quota_poll_seconds"}


class DesktopState:
    def __init__(self, config_path, server=None):
        self.config_path = config_path
        self.server = server
        self.lock = threading.Lock()
        self.data = {"connection": "starting", "microphone": False, "phase": "idle"}
        self.loop = self.task = self.bridge = None
        self.finished = threading.Event()

    def publish(self, **values):
        with self.lock:
            self.data.update(values)

    def snapshot(self):
        with self.lock:
            return deepcopy(self.data)

    def bind(self, bridge):
        self.loop = asyncio.get_running_loop()
        self.task = asyncio.current_task()
        self.bridge = bridge

    def submit(self, action, value=None):
        if self.loop is None or self.finished.is_set():
            raise RuntimeError("Bridge 尚未就绪或已停止")
        command = self.bridge.desktop_action(action, value)
        try:
            return asyncio.run_coroutine_threadsafe(command, self.loop)
        except RuntimeError:
            command.close()
            raise RuntimeError("Bridge 已停止") from None

    def stop(self):
        if self.loop and not self.finished.is_set():
            try:
                self.loop.call_soon_threadsafe(self.task.cancel)
            except RuntimeError:
                pass  # The worker may have closed its loop before publishing finished.
