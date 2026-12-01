import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from m5vibe.bridge import Bridge
from m5vibe.config import Config
from m5vibe.protocol import STATUS, audio_stream_chunks


def reply_bridge(tmp_path):
    bridge = Bridge(Config(), tmp_path / "state.json")
    bridge.client = SimpleNamespace(is_connected=True, mtu_size=247)
    bridge.reply_text_supported = bridge.reply_audio_supported = True
    return bridge


@pytest.mark.parametrize("payload", [174, 244, 511])
def test_binary_audio_framing_and_att_limits(payload):
    import struct
    raw = bytes(164 * 415)
    chunks = audio_stream_chunks(raw, 2147483646, payload)
    offset = 0
    for chunk in chunks:
        assert len(chunk) <= payload
        assert struct.unpack("<2sII", chunk[:10]) == (b"VA", 2147483646, offset)
        assert (len(chunk) - 10) % 164 == 0
        offset += len(chunk) - 10
    assert b"".join(chunk[10:] for chunk in chunks) == raw


@pytest.mark.parametrize("raw,seq,payload", [
    (b"", 1, 511), (bytes(165), 1, 511), (bytes(164), -1, 511),
    (bytes(164), 2**31, 511), (bytes(164), 1, 173), (bytes(164), 1, 512),
    (bytes(164 * 1001), 1, 511),
], ids=["empty", "partial-block", "negative-sequence", "large-sequence", "small-mtu", "large-mtu", "too-long"])
def test_binary_audio_rejects_invalid_input(raw, seq, payload):
    with pytest.raises(ValueError):
        audio_stream_chunks(raw, seq, payload)


@pytest.mark.parametrize("reject_at", [None, 16 * 164])
def test_stream_batches_acknowledge_offsets_and_stop_on_gap(tmp_path, reject_at):
    async def scenario():
        bridge = reply_bridge(tmp_path)
        bridge.reply_stream_supported = True
        raw = bytes(164 * 50)
        received = bytearray()
        controls = []

        async def write(uuid, payload, response=True):
            assert uuid == STATUS
            if payload[:2] == b"VA":
                assert not response
                assert int.from_bytes(payload[6:10], "little") == len(received)
                received.extend(payload[10:])
                return
            assert response
            value = json.loads(payload)
            controls.append(value)
            kind = value.get("type", "")
            if kind.startswith("ask_stream_"):
                offset = value.get("offset", 0)
                bridge.on_event(None, json.dumps({"type": "ask_audio_ack", "seq": value["seq"],
                                                 "part": offset, "ok": offset != reject_at}).encode())
        bridge.write = write
        await bridge.send_reply("7", "流式测试", bytes(640 * 50))
        fences = [v["offset"] for v in controls if v.get("type") == "ask_stream_fence"]
        assert fences[0] == 16 * 164
        if reject_at:
            assert len(received) == reject_at
            assert not any(v.get("type") == "ask_stream_end" for v in controls)
        else:
            assert received == raw
            assert fences == [16 * 164, 32 * 164, 48 * 164, 50 * 164]
            assert controls[-1]["type"] == "ask_stream_end"
        assert bridge.reply_ack is None
    asyncio.run(scenario())


def test_text_audio_flow_ack_window_and_timeout(tmp_path, caplog):
    caplog.set_level("INFO", logger="m5vibe")
    async def scenario():
        bridge = reply_bridge(tmp_path)
        writes = []

        async def write(uuid, payload):
            assert uuid == STATUS
            value = json.loads(payload)
            assert len(payload) <= 244
            writes.append(value)
            kind = value.get("type")
            if kind in ("ask_audio_begin", "ask_audio_chunk", "ask_audio_end"):
                part = 0 if kind.endswith("begin") else value.get("part", bridge.reply_ack_key[1])
                bridge.on_event(None, json.dumps({"type": "ask_audio_ack", "seq": value["seq"],
                                                 "part": part, "ok": True}).encode())
        bridge.write = write
        await bridge.send_reply("7", "测试回复", bytes(640))
        kinds = [x.get("type") for x in writes]
        assert kinds.index("ask_reply_chunk") < kinds.index("ask_audio_begin") < kinds.index("ask_audio_end")
        assert any(x.get("ask_status") == "reply" for x in writes)
        assert bridge.reply_ack is None
    asyncio.run(scenario())
    assert "Ask reply ready: id=7 text_chars=4 adpcm_bytes=164" in caplog.text
    assert "测试回复" not in caplog.text


def test_audio_failure_keeps_text_and_unrelated_ack_cannot_advance(tmp_path):
    async def scenario():
        bridge = reply_bridge(tmp_path)
        bridge.write = AsyncMock()
        await bridge.send_reply("7", "保留文字", b"")
        assert any(json.loads(c.args[1]).get("ask_status") == "reply" for c in bridge.write.call_args_list)
        bridge.reply_ack = asyncio.get_running_loop().create_future()
        bridge.reply_ack_key = (4, 1)
        bridge.on_event(None, b'{"type":"ask_audio_ack","seq":3,"part":1,"ok":true}')
        assert not bridge.reply_ack.done()
        bridge.reply_ack.cancel()
        bridge.status = AsyncMock(side_effect=TimeoutError())
        with pytest.raises(TimeoutError):
            await bridge.audio_message({"seq": 4}, bridge.client, "7", 0)
        assert bridge.reply_ack is None
    asyncio.run(scenario())


@pytest.mark.parametrize("mode", ["disconnected", "legacy"])
def test_unavailable_watch_does_not_receive_reply(tmp_path, mode):
    async def scenario():
        bridge = reply_bridge(tmp_path)
        bridge.write = AsyncMock()
        if mode == "disconnected":
            bridge.client.is_connected = False
        elif mode == "legacy":
            bridge.reply_text_supported = False
        await bridge.send_reply("7", "测试", bytes(640))
        bridge.write.assert_not_called()
    asyncio.run(scenario())


def test_late_valid_reply_waits_for_recording_and_still_sends(tmp_path):
    async def scenario():
        bridge = reply_bridge(tmp_path)
        bridge.recording = True
        bridge.reply_audio_supported = False
        bridge.write = AsyncMock()
        task = asyncio.create_task(bridge.send_reply("7", "稍早的回复", bytes(640)))
        await asyncio.sleep(0)
        bridge.write.assert_not_called()
        bridge.recording = False
        await task
        assert any(json.loads(c.args[1]).get("ask_status") == "reply" for c in bridge.write.call_args_list)
    asyncio.run(scenario())
