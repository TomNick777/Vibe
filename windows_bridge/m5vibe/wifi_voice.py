"""Pinned TLS LAN audio transport. Credentials live only in .state/wifi.json."""
import asyncio
import ipaddress
import json
import logging
import secrets
import ssl
import struct
import time
from contextlib import suppress
from datetime import UTC, datetime, timedelta

from .grokbot_voice import SubscriptionVoice
from .reply_audio import encode_adpcm

LOG = logging.getLogger("m5vibe")
MAX_FRAME = 16384


async def read_frame(reader, timeout=15):
    size = struct.unpack("!I", await asyncio.wait_for(reader.readexactly(4), timeout))[0]
    if not 1 <= size <= MAX_FRAME:
        raise ValueError("Invalid Wi-Fi frame length")
    raw = await asyncio.wait_for(reader.readexactly(size), timeout)
    return raw[:1], raw[1:]


def packet(kind, data):
    if kind not in (b"J", b"P", b"A") or len(data) + 1 > MAX_FRAME:
        raise ValueError("Invalid Wi-Fi frame")
    return struct.pack("!I", len(data) + 1) + kind + data


def load_settings(directory):
    path = directory / "wifi.json"
    if not path.exists():
        return None
    value = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(value.get("ssid"), str) or not 1 <= len(value["ssid"].encode()) <= 32
            or not isinstance(value.get("password"), str) or len(value["password"].encode()) > 63
            or not isinstance(value.get("token"), str) or len(value["token"]) != 64
            or type(value.get("port")) is not int or not 1024 <= value["port"] <= 65535):
        raise ValueError("Invalid local Wi-Fi settings")
    ipaddress.IPv4Address(value["host"])
    return value


def create_settings(directory, ssid, password, host, port=18744):
    """Called by local setup, never by doctor or the running voice handler."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    ipaddress.IPv4Address(host)
    directory.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "vibe-bridge.local")])
    now = datetime.now(UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("vibe-bridge.local")]), critical=False)
            .sign(key, hashes.SHA256()))
    value = {"ssid": ssid, "password": password, "host": host, "port": port,
             "token": secrets.token_hex(32), "cert": cert.public_bytes(serialization.Encoding.PEM).decode()}
    path = directory / "wifi.json"
    temporary = directory / "wifi.tmp"
    temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    # Validate before replacing an existing working configuration.
    if not 1 <= len(ssid.encode()) <= 32 or len(password.encode()) > 63 or not 1024 <= port <= 65535:
        temporary.unlink()
        raise ValueError("Invalid Wi-Fi configuration")
    (directory / "wifi-key.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    (directory / "wifi-cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    temporary.replace(path)
    return value


class WifiVoiceServer:
    def __init__(self, bridge, settings, directory, provider_factory=SubscriptionVoice):
        self.bridge, self.settings, self.directory = bridge, settings, directory
        self.provider_factory = provider_factory
        self.server = None
        self.peer = None
        self.handlers = set()

    async def start(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(self.directory / "wifi-cert.pem", self.directory / "wifi-key.pem")
        self.server = await asyncio.start_server(self.handle, "0.0.0.0", self.settings["port"],
                                                 ssl=context, ssl_handshake_timeout=5, limit=MAX_FRAME + 4)
        LOG.info("Wi-Fi voice TLS listener ready on port %d", self.settings["port"])

    async def close(self):
        if self.server:
            self.server.close()
            await self.server.wait_closed()
        for task in list(self.handlers):
            task.cancel()
        if self.handlers:
            await asyncio.gather(*self.handlers, return_exceptions=True)

    async def handle(self, reader, writer):
        task = asyncio.current_task()
        self.handlers.add(task)
        peer = WifiVoicePeer(self, reader, writer)
        try:
            kind, raw = await read_frame(reader, 5)
            value = json.loads(raw) if kind == b"J" else {}
            if (value.get("type") != "hello" or value.get("version") != 1
                    or not isinstance(value.get("token"), str)
                    or not secrets.compare_digest(value["token"], self.settings["token"])):
                raise ValueError("Wi-Fi authentication rejected")
            if self.peer is not None:
                raise ValueError("Wi-Fi device already connected")
            self.peer = peer
            await asyncio.to_thread(peer.voice.check)
            self.bridge.report(wifi_connection="connected")
            LOG.info("Wi-Fi voice device authenticated; BLE connection is independent")
            await peer.run()
        except asyncio.CancelledError:
            raise
        except Exception:
            # Never log peer input, credentials, audio, or exception bodies.
            LOG.info("Wi-Fi voice session ended; no recording or request replayed")
        finally:
            await peer.close()
            if self.peer is peer:
                self.peer = None
                self.bridge.report(wifi_connection="disconnected")
            self.handlers.discard(task)


class WifiVoicePeer:
    def __init__(self, server, reader, writer):
        self.server, self.reader, self.writer = server, reader, writer
        self.voice = server.provider_factory(server.bridge.config.grokbot_voice_agent_id, self.reply)
        self.lock = asyncio.Lock()
        self.replies = asyncio.Queue(maxsize=8)
        self.capture = None
        self.seen = set()
        self.generation = 0
        self.samples = self.energy = 0
        self.processing = None
        self.closed = False
        self.allow_reply = False
        self.latest_capture = None
        self.tasks = []
        self.cleanup_tasks = set()
        self.playback_until = 0

    async def send(self, value):
        async with self.lock:
            self.writer.write(packet(b"J", json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()))
            await asyncio.wait_for(self.writer.drain(), 5)

    async def state(self, status):
        phase = {"recording": "recording", "processing": "processing", "failed": "error"}.get(status, "idle")
        self.server.bridge.report(wifi_phase=phase)
        await self.send({"type": "state", "status": status})

    def reply(self, capture, text, pcm):
        if not self.closed and self.allow_reply and str(capture) == str(self.latest_capture):
            try:
                self.replies.put_nowait((self.generation, capture, text, pcm))
            except asyncio.QueueFull:
                self.writer.close()

    async def finish(self, capture, generation):
        try:
            await self.voice.finish()
        except asyncio.CancelledError:
            raise
        except Exception:
            if not self.closed and generation == self.generation:
                await self.state("failed")
            LOG.warning("Wi-Fi Grok request failed; nothing retried")

    async def command(self, value):
        kind = value.get("type")
        if kind == "ping":
            await self.send({"type": "pong"})
        elif kind == "start":
            capture = value.get("id")
            if type(capture) is not int or not 0 < capture < 2**32 or capture in self.seen:
                raise ValueError("Invalid or repeated Wi-Fi capture")
            if self.capture is not None or (self.processing and not self.processing.done()) or len(self.seen) >= 4096:
                raise ValueError("Wi-Fi capture busy")
            self.seen.add(capture)
            self.generation += 1
            self.capture = capture
            self.latest_capture = capture
            self.allow_reply = True
            self.samples = self.energy = 0
            self.playback_until = 0
            self.voice.begin(str(capture))
            await self.state("recording")
            LOG.info("Wi-Fi Grok recording started")
        elif kind in ("stop", "cancel"):
            if self.capture is None or value.get("id") != self.capture:
                raise ValueError("Mismatched Wi-Fi capture")
            capture, self.capture = self.capture, None
            if kind == "cancel" or self.samples < 1600 or self.energy / max(1, self.samples) < 11:
                self.allow_reply = False
                await self.voice.cancel()
                await self.state("failed")
                return
            LOG.info("Wi-Fi Grok capture ended: %.2fs", self.samples / 16000)
            await self.state("processing")
            self.processing = asyncio.create_task(self.finish(capture, self.generation))
        elif kind == "mode":
            if value.get("grok") is not True:
                self.allow_reply = False
                self.generation += 1
                self.capture = None
                if self.processing:
                    self.processing.cancel()
                    await asyncio.gather(self.processing, return_exceptions=True)
                old_voice = self.voice
                self.voice = self.server.provider_factory(
                    self.server.bridge.config.grokbot_voice_agent_id, self.reply)
                cleanup = asyncio.create_task(old_voice.cancel())
                self.cleanup_tasks.add(cleanup)
                cleanup.add_done_callback(self.cleanup_tasks.discard)
                await self.state("idle")
        else:
            raise ValueError("Unsupported Wi-Fi command")

    async def run(self):
        await self.send({"type": "ready", "version": 1})
        self.tasks = [asyncio.create_task(self.reply_loop()), asyncio.create_task(self.panels())]
        for task in self.tasks:
            task.add_done_callback(self.background_done)
        while True:
            kind, raw = await read_frame(self.reader)
            if kind == b"J":
                value = json.loads(raw)
                if not isinstance(value, dict):
                    raise ValueError("Invalid Wi-Fi command")
                await self.command(value)
            elif kind == b"P":
                if self.capture is None or len(raw) != 640:
                    raise ValueError("Unexpected Wi-Fi audio")
                if self.samples + 320 > 30 * 16000:
                    raise ValueError("Wi-Fi capture exceeds 30s")
                self.samples += 320
                self.energy += sum(x * x for (x,) in struct.iter_unpack("<h", raw))
                self.voice.push(raw)
            else:
                raise ValueError("Unexpected Wi-Fi frame")

    def background_done(self, task):
        if not task.cancelled() and task.exception() is not None:
            self.writer.close()  # Wake the reader and clean up this generation.

    async def panels(self):
        while True:
            bridge = self.server.bridge
            panel = bridge.state.build(time.time(), bridge.threads, bridge.quota_error,
                                       threads_at=getattr(bridge, "threads_at", 0))
            panel["pet"] = bridge.pet_panel()
            await self.send({"type": "panel", "panel": panel})
            await asyncio.sleep(10)

    async def reply_loop(self):
        while True:
            generation, capture, text, pcm = await self.replies.get()
            while generation == self.generation and time.monotonic() < self.playback_until:
                await asyncio.sleep(0.05)
            if generation != self.generation or self.capture is not None:
                continue
            audio = await asyncio.to_thread(encode_adpcm, pcm)
            # Holding the writer lock keeps one reply's header/blocks/end ordered.
            async with self.lock:
                if generation != self.generation:
                    continue
                header = {"type": "reply", "id": str(capture), "text": text,
                          "size": len(audio), "samples": len(pcm) // 2}
                self.writer.write(packet(b"J", json.dumps(header, ensure_ascii=False).encode()))
                for offset in range(0, len(audio), 164 * 16):
                    if generation != self.generation:
                        break
                    self.writer.write(packet(b"A", audio[offset:offset + 164 * 16]))
                    await asyncio.wait_for(self.writer.drain(), 5)
                else:
                    self.writer.write(packet(b"J", b'{"type":"reply_end"}'))
                    await asyncio.wait_for(self.writer.drain(), 5)
                    self.playback_until = time.monotonic() + len(pcm) / 32000 + 0.8
            LOG.info("Wi-Fi Grok reply transferred: %d bytes", len(audio))
            self.server.bridge.report(wifi_phase="idle")

    async def close(self):
        self.closed = True
        for task in self.tasks + ([self.processing] if self.processing else []):
            task.cancel()
        await asyncio.gather(*self.tasks, *([self.processing] if self.processing else []), return_exceptions=True)
        await self.voice.cancel()
        await asyncio.gather(*self.cleanup_tasks, return_exceptions=True)
        self.writer.close()
        with suppress(OSError, TimeoutError):
            await asyncio.wait_for(self.writer.wait_closed(), 2)
