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


def test_theme_persists_without_touching_device_settings_or_refresh(tmp_path):
    async def scenario():
        path = tmp_path / "config.json"
        bridge = Bridge(Config(idle_seconds=42, idle_expression_mask=63), tmp_path / "panel.json",
                        DesktopState(path))
        original_panel = bridge.pet_panel()
        assert Config.load(path).desktop_theme == "classic"
        for theme in ("brutalist", "classic"):
            await bridge.desktop_action("theme", {"desktop_theme": theme})
            assert Config.load(path).desktop_theme == theme
            assert bridge.dashboard.snapshot()["settings"]["desktop_theme"] == theme
            assert bridge.pet_panel() == original_panel
            assert not bridge.refresh_requested.is_set()
        original = path.read_bytes()
        for patch in ({"desktop_theme": "unknown"}, {"desktop_theme": []},
                      {"desktop_theme": "brutalist", "idle_seconds": 10}):
            with pytest.raises(ValueError):
                await bridge.desktop_action("theme", patch)
            assert path.read_bytes() == original
        # Older preference forms remain compatible and preserve the separate theme choice.
        await bridge.desktop_action("theme", {"desktop_theme": "brutalist"})
        await bridge.desktop_action("settings", {"idle_animations": True, "idle_seconds": 20,
                                                "grok_usage": True, "quota_poll_seconds": 300})
        assert Config.load(path).desktop_theme == "brutalist"
    asyncio.run(scenario())


def test_expression_math_returns_to_neutral_and_stays_in_redraw_region(tmp_path):
    root = Path(__file__).resolve().parents[2]
    compiler = root / ".tools/msys64/ucrt64/bin/g++.exe"
    if not compiler.exists():
        pytest.skip("Workspace C++ compiler unavailable")
    source = tmp_path / "expressions.cpp"
    source.write_text('''#include "expression.h"
#include <cassert>
int main() {
    uint8_t cursor=0;
    assert(vibe::nextIdle(0,cursor)==vibe::Expression::None);
    for (int i=0; i<1000; ++i) assert(vibe::nextIdle(32,cursor)==vibe::Expression::Nod);
    cursor=0;
    for (int i=0; i<1000; ++i) {
        assert(vibe::nextIdle(33,cursor)==vibe::Expression::Glance);
        assert(vibe::nextIdle(33,cursor)==vibe::Expression::Nod);
    }
    for (int i=0; i<1000; ++i) assert(vibe::nextIdle(65536,cursor)==vibe::Expression::Combo);
    assert(vibe::nextIdle(1u<<20,cursor)==vibe::Expression::None);
    for (int kind=0; kind<=23; ++kind) {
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


def test_expression_selection_persists_and_is_independent_of_preferences(tmp_path):
    async def scenario():
        path = tmp_path / "config.json"
        bridge = Bridge(Config(), tmp_path / "panel.json", DesktopState(path))
        assert bridge.pet_panel()["idle_mask"] == 31
        for mask in (32, 0, 63):
            await bridge.desktop_action("expressions", {"idle_expression_mask": mask})
            assert Config.load(path).idle_expression_mask == mask
            assert bridge.pet_panel()["idle_mask"] == mask
            assert bridge.dashboard.snapshot()["settings"]["idle_expression_mask"] == mask
        original = path.read_bytes()
        for mask in (-1, 131072, True, "31"):
            with pytest.raises(ValueError):
                await bridge.desktop_action("expressions", {"idle_expression_mask": mask})
            assert path.read_bytes() == original
        await bridge.desktop_action("settings", {"idle_animations": False, "idle_seconds": 20,
                                                "grok_usage": True, "quota_poll_seconds": 300})
        assert bridge.config.idle_expression_mask == 63
        assert not bridge.pet_panel()["idle_enabled"]
    asyncio.run(scenario())


def test_imported_catalogue_and_preview_only_guard(tmp_path):
    from m5vibe.desktop_state import EXPRESSIONS
    from m5vibe.expressions import ALL_IDLE_MASK, EXPRESSION_CATALOG, IDLE_EXPRESSIONS, PREVIEW_ONLY

    assert len(EXPRESSION_CATALOG) == 23  # The 22 reference expressions plus the existing double blink.
    assert len(EXPRESSIONS) == 23 and len(IDLE_EXPRESSIONS) == 17
    assert ALL_IDLE_MASK == (1 << 17) - 1
    assert set(EXPRESSIONS) - {"double_blink"} == {
        "neutral", "wink", "curious", "happy", "laugh", "surprise", "drowsy", "sleep", "wake",
        "glance", "shy", "puzzled", "nod", "shake", "sad", "listen", "thinking", "waiting",
        "approval", "connected", "fault", "combo",
    }
    async def scenario():
        bridge = Bridge(Config(), tmp_path / "panel.json", DesktopState(tmp_path / "config.json"))
        bridge.client = SimpleNamespace(is_connected=True)
        for index, (name, _, _) in enumerate(EXPRESSION_CATALOG):
            await bridge.desktop_action("expression", name)
            assert bridge.pet_panel()["expression"] == name
            if name in PREVIEW_ONLY:
                with pytest.raises(ValueError):
                    await bridge.desktop_action("expressions", {"idle_expression_mask": 1 << index})
        await bridge.desktop_action("expressions", {"idle_expression_mask": ALL_IDLE_MASK})
        assert Config.load(bridge.dashboard.config_path).idle_expression_mask == ALL_IDLE_MASK
    asyncio.run(scenario())
