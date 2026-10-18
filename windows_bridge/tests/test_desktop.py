import asyncio
import json
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from m5vibe.bridge import Bridge
from m5vibe.config import Config
from m5vibe.desktop_state import DesktopState


def test_settings_validate_before_persist_and_preserve_other_configuration(tmp_path):
    async def scenario():
        path = tmp_path / "config.json"
        bridge = Bridge(Config(primary_modifier=9), tmp_path / "panel.json", DesktopState(path))
        patch = {"idle_animations": False, "idle_seconds": 40, "grok_usage": False, "quota_poll_seconds": 600}
        await bridge.desktop_action("settings", patch)
        assert Config.load(path).idle_seconds == 40
        assert json.loads(path.read_text())["primary_modifier"] == 9
        original = path.read_bytes()
        with pytest.raises(ValueError):
            await bridge.desktop_action("settings", {**patch, "idle_seconds": 0})
        with pytest.raises(ValueError):
            await bridge.desktop_action("settings", {**patch, "grok_auth_file": "other"})
        assert path.read_bytes() == original
        assert not bridge.config.idle_animations and not bridge.pet_panel()["idle_enabled"]
        assert bridge.refresh_requested.is_set()
    asyncio.run(scenario())


def test_preview_is_expiring_and_does_not_interrupt_recording(tmp_path, monkeypatch):
    async def scenario():
        bridge = Bridge(Config(), tmp_path / "panel.json")
        with pytest.raises(ValueError, match="连接"):
            await bridge.desktop_action("expression", "wink")
        bridge.client = SimpleNamespace(is_connected=True)
        bridge.write = AsyncMock()
        bridge.recording = True
        for action in ("expression", "reconnect"):
            with pytest.raises(ValueError, match="录音"):
                await bridge.desktop_action(action, "wink")
        bridge.recording = False
        await bridge.desktop_action("expression", "wink")
        panel = bridge.pet_panel()
        assert panel["expression"] == "wink" and 0 < panel["remaining_ms"] <= 5000
        event = panel["event_id"]
        monkeypatch.setattr(time, "monotonic", lambda: bridge.expression_until + 1)
        expired = bridge.pet_panel()
        assert expired["expression"] == "" and expired["remaining_ms"] == 0 and expired["event_id"] == event
        bridge.write.assert_not_called()
    asyncio.run(scenario())


def test_status_is_a_detached_snapshot(tmp_path):
    state = DesktopState(tmp_path / "config.json")
    state.publish(quota={"codex": {"valid": True}})
    data = state.snapshot()
    data["quota"]["codex"]["valid"] = False
    assert state.snapshot()["quota"]["codex"]["valid"]
    with pytest.raises(RuntimeError):
        state.submit("refresh")


def test_expression_math_returns_to_neutral_and_stays_in_redraw_region(tmp_path):
    root = Path(__file__).resolve().parents[2]
    compiler = root / ".tools/msys64/ucrt64/bin/g++.exe"
    if not compiler.exists():
        pytest.skip("Workspace C++ compiler unavailable")
    source = tmp_path / "expressions.cpp"
    source.write_text('''#include "expression.h"
#include <cassert>
int main() {
    for (int kind=0; kind<=7; ++kind) {
        auto expression=static_cast<vibe::Expression>(kind);
        for (int ms=0; ms<=2800; ms+=10) {
            auto f=vibe::face(expression,ms/1000.0f);
            assert(f.left>0 && f.left<=1.2f && f.right>0 && f.right<=1.2f);
            for (int side=0; side<2; ++side) {
                float cx=233+(side?42:-42)+f.x;
                float cy=215+f.y+(side?f.rightY:f.leftY);
                float height=156.8f*(side?f.right:f.left);
                assert(cx-40>100 && cx+40<365);
                assert(cy-height/2>95 && cy+height/2<340);
            }
        }
        auto end=vibe::face(expression,2.8f);
        assert(end.left==1 && end.right==1 && end.x==0 && end.y==0 && !end.happy);
    }
    assert(vibe::expression("unknown")==vibe::Expression::None);
}
''')
    executable = tmp_path / "expressions.exe"
    environment = os.environ.copy()
    environment["PATH"] = str(compiler.parent) + os.pathsep + environment.get("PATH", "")
    subprocess.run([str(compiler), "-static", "-std=c++17", "-I", str(root / "main/apps/app_codex/view"),
                    str(source), "-o", str(executable)], check=True, capture_output=True, env=environment)
    subprocess.run([str(executable)], check=True, capture_output=True, env=environment)
