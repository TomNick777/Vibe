"""Exercise real TLS framing and capture/reply lifecycle without cloud traffic."""
import asyncio
import json
import ssl
import struct
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from m5vibe.protocol import reply_chunks
from m5vibe.wifi_voice import WifiVoiceServer, create_settings, load_settings, packet, read_frame


class Voice:
    instances = []

    def __init__(self, agent, callback):
        self.callback = callback
        self.begin = Mock(side_effect=self.started)
        self.push = Mock()
        self.finished = self.cancelled = self.closed = 0
        self.capture = None
        self.instances.append(self)

    def check(self):
        pass

    def started(self, capture):
        self.capture = capture

    async def finish(self):
        self.finished += 1
        # 1s valid native PCM, encoded by the real reply encoder.
        self.callback(self.capture, "局域网回复", struct.pack("<h", 1200) * 16000)

    async def cancel(self):
        self.cancelled += 1
        await self.close()

    async def close(self):
        self.closed += 1


def fake_bridge():
    return SimpleNamespace(config=SimpleNamespace(grokbot_voice_agent_id="test-agent"), report=Mock(),
                           state=SimpleNamespace(build=lambda *args, **kwargs: {"server_epoch": 1792700000}),
                           threads=[], quota_error="", pet_panel=lambda: {})


async def connection(server, settings, token=None, trusted=True):
    context = ssl.create_default_context()
    if trusted:
        context.load_verify_locations(cadata=settings["cert"])
    port = server.server.sockets[0].getsockname()[1]
    reader, writer = await asyncio.open_connection("127.0.0.1", port, ssl=context,
                                                    server_hostname="vibe-bridge.local")
    writer.write(packet(b"J", json.dumps({"type": "hello", "version": 1,
                                          "token": token or settings["token"]}).encode()))
    await writer.drain()
    return reader, writer


async def send(writer, value):
    writer.write(packet(b"J", json.dumps(value).encode()))
    await writer.drain()


async def next_json(reader, kind):
    while True:
        frame, raw = await read_frame(reader, 2)
        assert frame == b"J"
        value = json.loads(raw)
        if value["type"] == kind:
            return value


def settings_for(tmp_path):
    settings = create_settings(tmp_path, "Test Network", "local-secret", "127.0.0.1")
    settings["port"] = 0  # OS chooses an unused port for tests only.
    return settings


def test_wifi_credentials_local_and_provision_chunks_fit_mtu(tmp_path):
    settings = create_settings(tmp_path, "中文 Wi-Fi", "local-secret", "192.168.1.10")
    assert load_settings(tmp_path) == settings
    raw = json.dumps(settings, ensure_ascii=False, separators=(",", ":")).encode()
    for mtu in (177, 247, 514):
        chunks = reply_chunks(raw, 12, kind="wifi_config", max_payload=min(511, mtu - 3))
        assert all(len(chunk) <= mtu - 3 for chunk in chunks)
        assert b"".join(bytes.fromhex(json.loads(chunk)["data"]) for chunk in chunks) == raw
    before = (tmp_path / "wifi.json").read_bytes()
    key_before = (tmp_path / "wifi-key.pem").read_bytes()
    with pytest.raises(ValueError):
        create_settings(tmp_path, "x" * 33, "bad", "192.168.1.10")
    assert (tmp_path / "wifi.json").read_bytes() == before
    assert (tmp_path / "wifi-key.pem").read_bytes() == key_before


@pytest.mark.parametrize("size", [0, 16385, 2**32 - 1])
def test_frame_lengths_bounded_before_reading_payload(size):
    async def run():
        reader = asyncio.StreamReader()
        reader.feed_data(struct.pack("!I", size))
        with pytest.raises(ValueError):
            await read_frame(reader, 0.1)
    asyncio.run(run())


def test_partial_and_truncated_frames():
    async def run():
        reader = asyncio.StreamReader()
        raw = packet(b"P", bytes(640))
        async def feed():
            for offset in range(0, len(raw), 37):
                reader.feed_data(raw[offset:offset + 37])
                await asyncio.sleep(0)
        feeder = asyncio.create_task(feed())
        assert await read_frame(reader) == (b"P", bytes(640))
        await feeder
        reader.feed_data(raw[:-1])
        reader.feed_eof()
        with pytest.raises(asyncio.IncompleteReadError):
            await read_frame(reader)
    asyncio.run(run())


def test_tls_audio_roundtrip_survives_ble_unavailable(tmp_path):
    async def run():
        settings = settings_for(tmp_path)
        bridge = fake_bridge()  # Has no BLE client or virtual output at all.
        server = WifiVoiceServer(bridge, settings, tmp_path, Voice)
        await server.start()
        reader, writer = await connection(server, settings)
        try:
            assert (await next_json(reader, "ready"))["version"] == 1
            assert "panel" in await next_json(reader, "panel")
            await send(writer, {"type": "start", "id": 42})
            assert (await next_json(reader, "state"))["status"] == "recording"
            voice = Voice.instances[-1]
            for _ in range(10):
                writer.write(packet(b"P", struct.pack("<h", 1000) * 320))
            await send(writer, {"type": "stop", "id": 42})
            assert (await next_json(reader, "state"))["status"] == "processing"
            reply = await next_json(reader, "reply")
            assert reply["text"] == "局域网回复" and reply["samples"] == 16000
            audio = bytearray()
            while True:
                kind, raw = await read_frame(reader, 2)
                if kind == b"J":
                    assert json.loads(raw)["type"] == "reply_end"
                    break
                assert kind == b"A" and len(raw) % 164 == 0
                audio.extend(raw)
            assert len(audio) == reply["size"]
            assert voice.push.call_count == 10 and voice.finished == 1
            await send(writer, {"type": "ping"})
            await next_json(reader, "pong")
            await send(writer, {"type": "start", "id": 43})
            assert (await next_json(reader, "state"))["status"] == "recording"
            await send(writer, {"type": "cancel", "id": 43})
            assert (await next_json(reader, "state"))["status"] == "failed"
            assert voice.cancelled == 1 and voice.finished == 1
            # Replaying an already consumed id closes the connection, never commits twice.
            await send(writer, {"type": "start", "id": 42})
            assert await asyncio.wait_for(reader.read(), 2) == b""
            assert voice.finished == 1
        finally:
            writer.close()
            await writer.wait_closed()
            await server.close()
        assert voice.closed
    asyncio.run(run())


def test_wrong_token_and_untrusted_certificate_rejected(tmp_path):
    async def run():
        settings = settings_for(tmp_path)
        server = WifiVoiceServer(fake_bridge(), settings, tmp_path, Voice)
        await server.start()
        try:
            with pytest.raises(ssl.SSLCertVerificationError):
                await connection(server, settings, trusted=False)
            reader, writer = await connection(server, settings, token="wrong-token")
            assert await asyncio.wait_for(reader.read(), 2) == b""
            assert server.peer is None
            writer.close()
            await writer.wait_closed()
        finally:
            await server.close()
    asyncio.run(run())


def test_switch_mode_cancels_and_drops_late_reply(tmp_path):
    async def run():
        settings = settings_for(tmp_path)
        server = WifiVoiceServer(fake_bridge(), settings, tmp_path, Voice)
        await server.start()
        reader, writer = await connection(server, settings)
        try:
            await next_json(reader, "ready")
            await next_json(reader, "panel")
            await send(writer, {"type": "start", "id": 1})
            await next_json(reader, "state")
            voice = Voice.instances[-1]
            await send(writer, {"type": "mode", "grok": False})
            assert (await next_json(reader, "state"))["status"] == "idle"
            voice.callback("1", "过期回复", bytes(640))
            await send(writer, {"type": "ping"})
            await next_json(reader, "pong")
            assert server.peer.replies.empty()
            assert voice.finished == 0 and voice.closed
        finally:
            writer.close()
            await writer.wait_closed()
            await server.close()
    asyncio.run(run())
