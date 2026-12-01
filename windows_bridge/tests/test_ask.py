import asyncio
import json
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from m5vibe.__main__ import ask_doctor, execute
from m5vibe.ask import AskError, NoRedirect
from m5vibe.bridge import Bridge
from m5vibe.config import Config
from m5vibe.grokbot_voice import SubscriptionVoice
from m5vibe.protocol import MIC_CONTROL


def packet(index=0):
    return struct.pack("<HBBIHhBB", index, 1, 0, index * 320, 320, 1000, 0, 0) + bytes(160)


def configured():
    return Config(grokbot_voice_agent_id="configured-agent")


def ask_bridge(tmp_path):
    bridge = Bridge(configured(), tmp_path / "state.json")
    bridge.ask_ready = True
    bridge.client = SimpleNamespace(is_connected=True)
    bridge.microphone = Mock()
    bridge.write = AsyncMock()
    bridge.status = AsyncMock()
    bridge.native_voice = SimpleNamespace(check=Mock(), begin=Mock(), push=Mock(),
                                          finish=AsyncMock(), cancel=AsyncMock())
    return bridge


def test_http_redirect_rejected():
    assert NoRedirect().redirect_request(None, None, 302, "", {}, "https://other.invalid") is None


def test_config_migration_discards_only_retired_fields(tmp_path):
    path = tmp_path / "config.json"
    old = {"ask_provider": "webhook", "grokbot_webhook_url": "https://private.invalid",
           "grokbot_webhook_key": "private-key", "reply_ntfy_topic": "private-topic", "reply_key": "private-key",
           "grokbot_voice_agent_id": "configured-agent", "idle_seconds": 27, "desktop_theme": "brutalist"}
    path.write_text(json.dumps(old), encoding="utf-8")
    config = Config.load(path)
    assert not config.ask_config_error()
    config.save(path)
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["grokbot_voice_agent_id"] == "configured-agent"
    assert stored["idle_seconds"] == 27 and stored["desktop_theme"] == "brutalist"
    assert set(old).difference(stored) == {
        "ask_provider", "grokbot_webhook_url", "grokbot_webhook_key", "reply_ntfy_topic", "reply_key"}
    assert "private" not in path.read_text(encoding="utf-8")
    path.write_text('{"unknown_setting": true}', encoding="utf-8")
    with pytest.raises(TypeError):
        Config.load(path)


def test_init_and_doctor_are_local_and_require_bot(tmp_path, monkeypatch, capsys):
    check = Mock()
    monkeypatch.setattr(SubscriptionVoice, "check", check)
    args = SimpleNamespace(command="init", config=tmp_path / "config.json")
    assert asyncio.run(execute(args)) == 0
    assert "grokbot_voice_agent_id" in capsys.readouterr().out
    assert asyncio.run(ask_doctor(Config()))["ask"] == "unavailable"
    check.assert_not_called()
    assert asyncio.run(ask_doctor(configured()))["ask"] == "ready"
    check.assert_called_once()
    check.side_effect = AskError("Native login unavailable")
    assert asyncio.run(ask_doctor(configured()))["ask"] == "unavailable"


def test_ask_audio_bypasses_virtual_output_and_deduplicates_events(tmp_path):
    async def scenario():
        bridge = ask_bridge(tmp_path)
        start = '{"type":"ask","action":"start","id":1}'
        stop = '{"type":"ask","action":"stop","id":1}'
        await bridge.handle_event(start)
        await bridge.handle_event(start)
        for index in range(5):
            bridge.on_audio(None, packet(index))
        await bridge.handle_event("input_primary_up")
        assert bridge.recording and len(bridge.ask_pcm) == 3200
        await bridge.handle_event(stop)
        await bridge.handle_event(stop)
        await bridge.handle_event(start)
        await bridge.ask_task
        bridge.native_voice.begin.assert_called_once_with("1")
        assert bridge.native_voice.push.call_count == 5
        bridge.native_voice.finish.assert_awaited_once()
        bridge.microphone.begin.assert_not_called()
        bridge.microphone.push.assert_not_called()
        assert [call.args for call in bridge.write.call_args_list] == [
            (MIC_CONTROL, b"\x03"), (MIC_CONTROL, b"\x04")]
        assert bridge.status.call_args.args[0]["ask_status"] == "processing"
    asyncio.run(scenario())


def test_empty_capture_cancels_without_committing(tmp_path):
    async def scenario():
        bridge = ask_bridge(tmp_path)
        await bridge.handle_ask({"id": 1, "action": "start"})
        await bridge.handle_ask({"id": 1, "action": "stop"})
        await bridge.ask_task
        bridge.native_voice.finish.assert_not_awaited()
        bridge.native_voice.cancel.assert_awaited_once()
        assert bridge.status.call_args.args[0]["ask_status"] == "failed"
    asyncio.run(scenario())


def test_ask_preparation_is_independent_of_virtual_cable(tmp_path):
    async def scenario():
        bridge = ask_bridge(tmp_path)
        stats = bytearray(20)
        stats[2] = 1
        stats[4:8] = (16000).to_bytes(4, "little")
        bridge.client = SimpleNamespace(read_gatt_char=AsyncMock(return_value=stats))
        bridge.mic_ready = False
        await bridge.prepare_ask()
        assert bridge.ask_ready and not bridge.mic_ready
        bridge.native_voice.check.assert_called_once()
        bridge.microphone.open.assert_not_called()
    asyncio.run(scenario())


@pytest.mark.parametrize("action", ["cancel", "gap", "limit"])
def test_canceled_or_incomplete_ask_never_commits(tmp_path, action):
    async def scenario():
        bridge = ask_bridge(tmp_path)
        await bridge.handle_ask({"id": 1, "action": "start"})
        if action == "cancel":
            await bridge.handle_ask({"id": 1, "action": "cancel"})
        else:
            if action == "limit":
                bridge.ask_pcm = bytearray(30 * 16000 * 2)
            bridge.on_audio(None, packet())
            bridge.on_audio(None, packet())
            assert bridge.fault
            await bridge.interrupt(bridge.fault)
        await bridge.handle_ask({"id": 1, "action": "stop"})
        assert bridge.ask_task is None and not bridge.recording and not bridge.ask_pcm
        bridge.native_voice.finish.assert_not_awaited()
        bridge.native_voice.cancel.assert_awaited_once()
    asyncio.run(scenario())


@pytest.mark.parametrize("new_connection", [False, True])
def test_failure_is_not_replayed_and_cannot_mutate_new_connection(tmp_path, new_connection):
    async def scenario():
        bridge = ask_bridge(tmp_path)
        bridge.native_voice.finish.side_effect = AskError("Native delivery unconfirmed; no retry")
        await bridge.handle_ask({"id": 9, "action": "start"})
        for index in range(5):
            bridge.on_audio(None, packet(index))
        await bridge.handle_ask({"id": 9, "action": "stop"})
        if new_connection:
            bridge.client = SimpleNamespace(is_connected=True)
        await bridge.ask_task
        await bridge.handle_ask({"id": 9, "action": "stop"})
        await bridge.handle_ask({"id": 9, "action": "start"})
        bridge.native_voice.finish.assert_awaited_once()
        assert bridge.status.call_args.args[0]["ask_status"] == ("processing" if new_connection else "failed")
    asyncio.run(scenario())
