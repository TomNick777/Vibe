import asyncio
import json
import logging
import math
import secrets
import struct
import time
from collections import deque
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.winrt.util import uninitialize_sta
from bleak.exc import BleakError
from sounddevice import PortAudioError

from .ask import AskError
from .audio import VirtualMicrophone
from .codex import CodexRPC
from .config import Config
from .desktop_state import EXPRESSIONS, SETTING_KEYS
from .grok import GrokUsage, GrokUsageError
from .grokbot_voice import SubscriptionVoice
from .panel import PanelState
from .protocol import (
    EVENT,
    MIC_AUDIO,
    MIC_CONTROL,
    MIC_STATS,
    PANEL,
    STATUS,
    AudioContinuity,
    audio_stream_chunks,
    decode_audio,
    json_bytes,
    panel_chunks,
    reply_chunks,
)
from .reply_audio import encode_adpcm
from .wifi_voice import WifiVoiceServer, create_settings, load_settings

LOG = logging.getLogger("m5vibe")


async def discover(address="", timeout=10):
    # PortAudio can initialize the main thread as STA during import. A CLI
    # has no GUI message loop, so WinRT BLE must restore its MTA apartment.
    uninitialize_sta()
    devices = await BleakScanner.discover(timeout=timeout, return_adv=True)
    return [device for device, adv in devices.values()
            if (address and device.address.lower() == address.lower())
            or (not address and (adv.local_name or device.name or "").startswith(("Vibe-", "M5Codex-")))]


class Bridge:
    def __init__(self, config: Config, state_path: Path, dashboard=None):
        self.config = config
        self.state = PanelState(state_path)
        self.codex = CodexRPC(config.codex_command)
        self.grok = GrokUsage(config.grok_auth_file)
        self.microphone = VirtualMicrophone(monitor=config.audio_diagnostics)
        self.continuity = AudioContinuity()
        self.client = None
        self.write_lock = asyncio.Lock()
        self.events = asyncio.Queue(maxsize=32)
        self.recording = False
        self.interrupted = False
        self.fault = ""
        self.mic_ready = False
        self.last_audio = 0
        self.started_at = 0
        self.last_tick = 0
        self.panel_sequence = 0
        self.threads = []
        self.quota_error = "Quota waiting"
        self.last_quota_poll = 0
        self.last_panel = 0
        self.last_ready = 0
        self.dashboard = dashboard
        self.refresh_requested = asyncio.Event()
        self.reconnect_requested = False
        self.expression = ""
        self.expression_event = 0
        self.expression_until = 0
        self.preroll = deque(maxlen=8)
        self.preroll_at = 0
        self.ask_ready = False
        self.ask_capture = None
        self.ask_seen = set()
        self.ask_pcm = bytearray()
        self.ask_task = None
        self.reply_queue = asyncio.Queue(maxsize=32)
        self.reply_sequence = 0
        self.reply_text_supported = self.reply_audio_supported = False
        self.reply_stream_supported = False
        self.reply_ack = None
        self.reply_ack_key = None
        self.reply_audio_until = 0
        self.native_voice = SubscriptionVoice(config.grokbot_voice_agent_id, self.queue_reply)
        self.wifi_directory = state_path.parent
        self.wifi_server = None
        self.wifi_supported = False

    def report(self, **values):
        if self.dashboard:
            self.dashboard.publish(**values)

    async def desktop_action(self, action, value=None):
        if action == "wifi":
            if self.recording or (self.wifi_server and self.wifi_server.peer and
                                  (self.wifi_server.peer.capture is not None or
                                   (self.wifi_server.peer.processing and not self.wifi_server.peer.processing.done()))):
                raise ValueError("请结束录音和回复后再保存 Wi-Fi 配置")
            if not isinstance(value, dict) or set(value) != {"ssid", "password", "host"}:
                raise ValueError("Wi-Fi 配置字段不完整")
            await asyncio.to_thread(create_settings, self.wifi_directory, **value)
            if self.wifi_server:
                await self.wifi_server.close()
            await self.start_wifi()
            if self.client and self.client.is_connected and self.wifi_supported:
                await self.provision_wifi()
        elif action == "refresh":
            self.refresh_requested.set()
        elif action == "reconnect":
            if self.recording:
                raise ValueError("请结束录音后再重新连接")
            self.reconnect_requested = True
        elif action == "expression":
            if value not in EXPRESSIONS:
                raise ValueError("未知表情")
            if not self.client or not self.client.is_connected:
                raise ValueError("请先连接设备并打开 Vibe")
            if self.recording:
                raise ValueError("录音时不能试播表情")
            self.expression = value
            self.expression_event = secrets.randbelow(2**31 - 1) + 1
            self.expression_until = time.monotonic() + 5
            self.last_panel = 0
        elif action in ("settings", "expressions", "theme"):
            keys = (SETTING_KEYS if action == "settings" else
                    {"desktop_theme"} if action == "theme" else {"idle_expression_mask"})
            if not isinstance(value, dict) or set(value) != keys:
                raise ValueError("设置字段不完整或不支持")
            config = replace(self.config, **value)
            config.validate()
            config.save(self.dashboard.config_path)
            self.config = config
            if action != "theme":
                self.last_panel = 0
                self.refresh_requested.set()
            self.report(settings={key: getattr(config, key) for key in
                                  SETTING_KEYS | {"idle_expression_mask", "desktop_theme"}})
        else:
            raise ValueError("未知操作")

    def pet_panel(self):
        remaining = max(0, min(5000, int((self.expression_until - time.monotonic()) * 1000)))
        return {"idle_enabled": self.config.idle_animations, "idle_seconds": self.config.idle_seconds,
                "idle_mask": self.config.idle_expression_mask,
                "expression": self.expression if remaining else "", "event_id": self.expression_event,
                "remaining_ms": remaining}

    async def start_wifi(self):
        settings = load_settings(self.wifi_directory)
        if settings:
            self.wifi_server = WifiVoiceServer(self, settings, self.wifi_directory)
            await self.wifi_server.start()

    async def provision_wifi(self):
        if not self.wifi_server or not self.wifi_supported:
            return
        # Existing encrypted/bonded GATT connection carries network secrets once.
        settings = self.wifi_server.settings
        raw = json.dumps(settings, ensure_ascii=False, separators=(",", ":")).encode()
        payload = min(511, self.client.mtu_size - 3)
        for chunk in reply_chunks(raw, secrets.randbelow(2**30), kind="wifi_config", max_payload=payload):
            await self.write(STATUS, chunk)
        LOG.info("Wi-Fi settings provisioned over paired BLE (no secrets logged)")

    async def write(self, uuid, data, response=True):
        client = self.client
        async with self.write_lock:
            if not client or client is not self.client or not client.is_connected:
                raise BleakError("BLE connection changed before write")
            await asyncio.wait_for(client.write_gatt_char(uuid, data, response=response), 5)

    async def status(self, value):
        await self.write(STATUS, json_bytes(value))

    async def ready(self, ready):
        await self.status({"type": "bridge_ready", "microphone_gate_enabled": self.config.microphone,
                           "microphone_ready": ready, "ask_ready": self.ask_ready})
        self.mic_ready = ready
        self.report(microphone=ready)
        self.last_ready = time.monotonic()

    async def voice(self, phase):
        self.report(phase=phase)
        await self.status({"voice_active": phase in ("recording", "processing"), "phase": phase})

    def on_event(self, _characteristic, data):
        event = bytes(data).decode("utf-8", errors="replace")
        if event.startswith("{"):
            try:
                value = json.loads(event)
                if isinstance(value, dict) and value.get("type") == "ask_audio_ack":
                    if (self.reply_ack and not self.reply_ack.done() and
                            (value.get("seq"), value.get("part")) == self.reply_ack_key):
                        self.reply_ack.set_result(value.get("ok") is True)
                    return
            except ValueError:
                pass
        try:
            self.events.put_nowait(event)
        except asyncio.QueueFull:
            self.fault = "Device event overflow; record again"

    def on_audio(self, _characteristic, data):
        if self.interrupted:
            return
        try:
            frame = decode_audio(bytes(data))
            if not self.recording:
                if frame.sample_index == 0:
                    self.preroll.clear()
                    self.preroll_at = time.monotonic()
                if time.monotonic() - self.preroll_at < 0.2:
                    self.preroll.append(frame)
                return
            self.continuity.accept(frame)
            if self.ask_capture is not None:
                if len(self.ask_pcm) + frame.pcm.nbytes > 30 * 16000 * 2:
                    raise ValueError("Ask capture exceeds 30 seconds; record again")
                self.ask_pcm.extend(frame.pcm.astype("<i2", copy=False).tobytes())
                self.native_voice.push(frame.pcm.astype("<i2", copy=False).tobytes())
            else:
                self.microphone.push(frame.pcm)
            self.last_audio = time.monotonic()
        except (ValueError, RuntimeError) as exc:
            self.fault = str(exc)
            self.microphone.end()

    async def configure(self):
        # Close the gate before changing bindings. Keep every write below ATT payload.
        self.ask_ready = False
        await self.ready(False)
        values = self.config.ready_message(False)
        for keys in (("input_mode", "primary_key", "primary_modifier"),
                     ("confirm_key", "confirm_modifier"),
                     ("confirm_long_key", "confirm_long_modifier", "confirm_long_action", "shake_action")):
            await self.status({"type": "bridge_ready", **{key: values[key] for key in keys}})
        await self.voice("idle")

    async def prepare_ask(self):
        error = self.config.ask_config_error()
        if error:
            LOG.warning("%s", error)
            return
        try:
            await asyncio.to_thread(self.native_voice.check)
            await self.write(MIC_CONTROL, b"\x02")
            stats = bytes(await asyncio.wait_for(self.client.read_gatt_char(MIC_STATS), 5))
            if len(stats) < 20 or not stats[2] or int.from_bytes(stats[4:8], "little") != 16000:
                raise AskError("Ask BLE microphone subscription/format is not ready")
            self.ask_ready = True
        except (AskError, OSError, TimeoutError, BleakError) as exc:
            if not isinstance(exc, AskError):
                exc = AskError("Ask BLE audio setup failed")
            LOG.warning("%s", exc)
        await self.ready(self.mic_ready)

    async def ask_status(self, status):
        phase = {"recording": "recording", "processing": "processing", "failed": "error"}.get(status, "idle")
        self.report(phase=phase)
        await self.status({"type": "ask_state", "ask_status": status, "phase": phase,
                           "voice_active": phase in ("recording", "processing")})

    async def handle_ask(self, event):
        capture = event.get("id")
        if type(capture) is not int or not 0 < capture < 2**32:
            return
        if event.get("action") == "start":
            if capture in self.ask_seen:
                return
            if len(self.ask_seen) >= 4096:
                LOG.warning("Ask capture history full; reconnect before asking again")
                if not self.recording:
                    await self.ask_status("failed")
                return
            self.ask_seen.add(capture)  # Consume even rejected captures; never replay a start.
            if not self.ask_ready or self.recording or (self.ask_task and not self.ask_task.done()):
                LOG.warning("Ask capture rejected: unavailable or busy")
                if not self.recording:
                    await self.ask_status("failed")
                return
            self.ask_capture = capture
            self.ask_pcm.clear()
            self.preroll.clear()
            self.continuity.reset()
            self.fault = ""
            self.interrupted = False
            self.recording = True
            self.started_at = self.last_audio = self.last_tick = time.monotonic()
            self.reply_audio_until = 0
            self.native_voice.begin(str(capture))
            await self.write(MIC_CONTROL, b"\x03")
            await self.ask_status("recording")
            LOG.info("Ask recording (subscription voice; virtual output bypassed)")
        elif event.get("action") in ("stop", "cancel") and capture == self.ask_capture:
            await self.stop_ask(error=event["action"] == "cancel")

    async def stop_ask(self, error=False):
        self.recording = False
        self.ask_capture = None  # Detach before any await: duplicate stop cannot send twice.
        pcm = bytes(self.ask_pcm)
        self.ask_pcm.clear()
        self.preroll.clear()
        self.interrupted = error
        samples = len(pcm) // 2
        energy = sum(sample * sample for (sample,) in struct.iter_unpack("<h", pcm))
        rms = math.sqrt(energy / samples) / 32768 if samples else 0
        LOG.info("Ask audio: %.2fs, RMS %.1fdBFS", samples / 16000,
                 20 * math.log10(rms) if rms else float("-inf"))
        await self.write(MIC_CONTROL, b"\x04")
        if error:
            await self.native_voice.cancel()
            LOG.warning("Ask capture interrupted; nothing sent")
            await self.ask_status("failed")
            return
        await self.ask_status("processing")
        client = self.client

        async def process():
            try:
                if samples < 1600 or rms < 0.0001:
                    await self.native_voice.cancel()
                    raise AskError("Ask empty/silent capture; no voice turn committed")
                await self.native_voice.finish()
                return
            except AskError as exc:
                LOG.warning("%s", exc)
            except Exception:
                LOG.warning("Ask processing failed; nothing retried")
            if client is self.client and client and client.is_connected:
                try:
                    await self.ask_status("failed")
                except (OSError, TimeoutError, BleakError):
                    LOG.warning("Ask result status could not reach device; request will not be resent")

        self.ask_task = asyncio.create_task(process())

    def queue_reply(self, capture_id, text, pcm):
        try:
            self.reply_queue.put_nowait((capture_id, text, pcm))
        except asyncio.QueueFull:
            LOG.warning("Ask reply queue full; reply not sent")

    def reply_target(self, client, capture_id):
        return client is self.client and client and client.is_connected and not self.recording

    async def audio_message(self, value, client, capture_id, part):
        if not self.reply_target(client, capture_id):
            raise AskError("Ask reply audio canceled; watch unavailable or capture changed")
        self.reply_ack_key = (value["seq"], part)
        self.reply_ack = asyncio.get_running_loop().create_future()
        try:
            await self.status(value)
            if not await asyncio.wait_for(self.reply_ack, 5):
                raise AskError("Ask reply audio rejected by watch; text retained")
        finally:
            self.reply_ack = self.reply_ack_key = None

    async def send_reply(self, capture_id, text, pcm):
        client = self.client
        # Queue native task results through an ongoing utterance.
        while client and client is self.client and client.is_connected and self.recording:
            await asyncio.sleep(0.1)
        if self.ask_task and not self.ask_task.done():
            await asyncio.shield(self.ask_task)
        while self.reply_target(client, capture_id) and time.monotonic() < self.reply_audio_until:
            await asyncio.sleep(0.1)
        LOG.info("Ask reply ready: id=%s text_chars=%s adpcm_bytes=0", capture_id, len(text))
        if not self.reply_target(client, capture_id):
            LOG.info("Ask reply not sent: id=%s watch not connected", capture_id)
            return
        if not self.reply_text_supported:
            LOG.info("Ask reply not sent: id=%s watch does not support replies", capture_id)
            return
        self.reply_sequence = (self.reply_sequence + 1) % (2**31 - 1)
        seq = self.reply_sequence
        payload = min(511, client.mtu_size - 3)
        # UTF-8 bytes are hex wrapped; never cut a label string at a chunk boundary.
        raw = json.dumps({"type": "ask_reply", "id": capture_id, "text": text},
                         ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        for chunk in reply_chunks(raw, seq, max_payload=payload):
            if not self.reply_target(client, capture_id):
                raise AskError("Ask reply text interrupted; watch unavailable")
            await self.write(STATUS, chunk)
        await self.ask_status("reply")
        LOG.info("Ask reply text sent: id=%s", capture_id)
        if not self.reply_audio_supported:
            LOG.info("Ask reply audio not sent: id=%s watch does not support audio", capture_id)
            return
        try:
            samples = len(pcm) // 2
            audio = await asyncio.to_thread(encode_adpcm, pcm)
            LOG.info("Ask reply ready: id=%s text_chars=%s adpcm_bytes=%s", capture_id, len(text), len(audio))
            if not audio:
                raise AskError("Ask reply audio empty; text retained")
            if self.reply_stream_supported:
                await self.send_audio_stream(client, capture_id, seq, audio, samples, payload)
                self.reply_audio_until = time.monotonic() + samples / 16000 + 0.2
                return
            chunks = reply_chunks(audio, seq, kind="ask_audio_chunk", max_payload=payload)
            await self.audio_message({"type": "ask_audio_begin", "seq": seq, "size": len(audio),
                                      "samples": samples, "parts": len(chunks)}, client, capture_id, 0)
            for part, chunk in enumerate(chunks, 1):
                await self.audio_message(json.loads(chunk), client, capture_id, part)
            await self.audio_message({"type": "ask_audio_end", "seq": seq}, client, capture_id, len(chunks) + 1)
            LOG.info("Ask reply audio sent: id=%s", capture_id)
            self.reply_audio_until = time.monotonic() + samples / 16000 + 0.2
        except Exception:
            LOG.warning("Ask reply audio failed: id=%s text retained", capture_id)

    async def send_audio_stream(self, client, capture_id, seq, audio, samples, payload):
        started = time.monotonic()
        await self.audio_message({"type": "ask_stream_begin", "seq": seq, "size": len(audio),
                                  "samples": samples}, client, capture_id, 0)
        chunks = audio_stream_chunks(audio, seq, payload)
        offset = 0
        for start in range(0, len(chunks), 16):
            for chunk in chunks[start:start + 16]:
                if not self.reply_target(client, capture_id):
                    raise AskError("Ask reply stream canceled; no request reposted")
                await self.write(STATUS, chunk, response=False)
                offset += len(chunk) - 10
            await self.audio_message({"type": "ask_stream_fence", "seq": seq, "offset": offset},
                                     client, capture_id, offset)
        await self.audio_message({"type": "ask_stream_end", "seq": seq, "offset": offset},
                                 client, capture_id, offset)
        LOG.info("Ask reply audio streamed: id=%s bytes=%s transfer_seconds=%.2f",
                 capture_id, len(audio), time.monotonic() - started)

    async def reply_loop(self):
        while True:
            capture_id, text, pcm = await self.reply_queue.get()
            try:
                await self.send_reply(capture_id, text, pcm)
            except Exception:
                LOG.warning("Ask reply send failed: id=%s; no request reposted", capture_id)

    async def prepare_microphone(self):
        if not self.config.microphone:
            await self.ready(False)
            return
        self.microphone.close()
        try:
            await asyncio.to_thread(self.microphone.open)
            await self.write(MIC_CONTROL, b"\x02")  # Arm on demand, acknowledged write.
            stats = bytes(await asyncio.wait_for(self.client.read_gatt_char(MIC_STATS), 5))
            if len(stats) < 20 or not stats[2] or int.from_bytes(stats[4:8], "little") != 16000:
                raise RuntimeError("BLE microphone subscription/format is not ready")
            self.microphone.validate_route()
            await self.ready(True)
            LOG.info("Microphone ready -> CABLE Output (VB-Audio Virtual Cable)")
        except (RuntimeError, OSError, ValueError, PortAudioError, BleakError) as exc:
            self.microphone.close()
            await self.ready(False)
            LOG.warning("Microphone unavailable: %s", exc)

    async def begin_recording(self):
        if self.ask_task and not self.ask_task.done():
            return
        if not self.config.microphone:
            return
        if not self.microphone.ready or not self.mic_ready:
            await self.prepare_microphone()
        if not self.microphone.ready or not self.mic_ready:
            await self.voice("error")
            return
        self.microphone.begin()
        self.continuity.reset()
        self.interrupted = False
        self.fault = ""
        self.started_at = self.last_audio = self.last_tick = time.monotonic()
        self.recording = True
        if self.preroll and self.preroll[0].sample_index == 0 and time.monotonic() - self.preroll_at < 0.2:
            for frame in self.preroll:
                self.continuity.accept(frame)
                self.microphone.push(frame.pcm)
        self.preroll.clear()
        try:
            await self.write(MIC_CONTROL, b"\x03")
            await self.voice("recording")
        except BaseException:
            self.recording = False
            self.microphone.end()
            raise
        self.state.activity(time.time(), starts=1)
        LOG.info("Recording")

    async def stop_recording(self, error=False):
        if self.ask_capture is not None:
            await self.stop_ask(error=error)
            return
        self.recording = False
        self.microphone.end()
        self.preroll.clear()
        stats = self.microphone.statistics()
        LOG.info("Audio: BLE %.2fs, virtual output %.2fs, RMS %.1fdBFS, peak %.1fdBFS",
                 stats["input_seconds"], stats["output_seconds"], stats["rms_dbfs"], stats["peak_dbfs"])
        if self.config.audio_diagnostics:
            LOG.info("CABLE input: %.2fs, RMS %.1fdBFS, peak %.1fdBFS", stats["capture_seconds"],
                     stats["capture_rms_dbfs"], stats["capture_peak_dbfs"])
        await self.write(MIC_CONTROL, b"\x04")
        self.state.save()
        self.interrupted = error
        await self.voice("error" if error else "idle")
        LOG.info("Record again" if error else "Ready")

    async def interrupt(self, reason):
        self.fault = ""
        if self.ask_capture is not None:
            LOG.warning("Ask recording interrupted: %s", reason)
            await self.stop_ask(error=True)
            return
        await self.stop_recording(error=True)
        await self.ready(False)
        LOG.warning("Recording interrupted: %s", reason)
        # Rebuild the local output and re-arm BLE, but never resume the utterance.
        await self.prepare_microphone()

    async def handle_event(self, event):
        self.state.activity(time.time(), operations=1)
        if event.startswith("{"):
            try:
                value = json.loads(event)
            except ValueError:
                return
            if isinstance(value, dict) and value.get("type") == "ask":
                await self.handle_ask(value)
            return
        if self.ask_capture is not None:
            return  # Legacy key edges must never stop or reroute an ask capture.
        if event == "input_primary_down":
            if self.recording:
                await self.stop_recording()
            else:
                await self.begin_recording()
        elif event == "input_primary_up" and self.config.voice_mode == "hold" and self.recording:
            await self.stop_recording()
        elif event == "shake_action":
            if self.recording:
                await self.stop_recording()
        # The device sends voice shortcuts through the standard keyboard HID.
        # The bridge only carries audio and panel data, avoiding duplicate keys.

    async def poll_quota(self):
        try:
            if self.codex.process is None or self.codex.process.returncode is not None:
                await self.codex.close()
                await self.codex.start()
            limits = await self.codex.limits()
            window = self.state.quota(limits, time.time())
            self.quota_error = "" if window else "Weekly quota unavailable"
            try:
                self.threads = (await self.codex.threads()).get("data", [])
                self.threads_at = time.time()
            except (RuntimeError, TimeoutError):
                self.threads = []
        except (RuntimeError, OSError, TimeoutError):
            self.quota_error = "Codex unavailable"
            LOG.warning("Codex state unavailable; keeping cached quota marked stale")
        self.last_quota_poll = time.monotonic()
        if self.config.grok_usage:
            try:
                reading = await asyncio.to_thread(self.grok.read)
                self.state.grok_quota(reading)
                LOG.info("X shared weekly quota: %s%% remaining", reading["left"])
            except GrokUsageError as exc:
                self.state.grok_failure(str(exc), self.grok.account, exc.keep_cache)
                LOG.warning("X shared quota: %s", exc)
        else:
            self.state.grok_failure("X usage disabled")
        self.report(codex_error=self.quota_error,
                    x_error=self.state.data.get("grok_error", "") if self.config.grok_usage else "",
                    quota=self.state.build(time.time(), self.threads, self.quota_error,
                                           threads_at=getattr(self, "threads_at", 0)),
                    quota_checked=time.time())

    async def send_panel(self):
        self.panel_sequence = (self.panel_sequence + 1) % 1_000_000_000
        panel = self.state.build(time.time(), self.threads, self.quota_error,
                                 threads_at=getattr(self, "threads_at", 0))
        panel["pet"] = self.pet_panel()
        payload = min(240, self.client.mtu_size - 3)
        for chunk in panel_chunks(panel, self.panel_sequence, payload):
            if not self.events.empty():
                return  # A new panel starts at part 1 after the input event completes.
            await self.write(PANEL, chunk)
        self.last_panel = time.monotonic()

    async def session(self, device):
        self.recording = self.interrupted = self.mic_ready = False
        self.fault = ""
        self.preroll.clear()
        self.ask_capture = None
        self.ask_pcm.clear()
        self.ask_seen.clear()
        self.reply_text_supported = self.reply_audio_supported = False
        self.reply_stream_supported = False
        self.events = asyncio.Queue(maxsize=32)
        # The firmware advertises a static random address. After unpairing,
        # Windows can no longer infer that type from the old paired cache.
        async with BleakClient(device, pair=True, timeout=60,
                               winrt={"use_cached_services": False, "address_type": "random"}) as client:
            self.client = client
            try:
                for uuid in (EVENT, STATUS, PANEL, MIC_CONTROL, MIC_AUDIO, MIC_STATS):
                    if client.services.get_characteristic(uuid) is None:
                        raise RuntimeError("Required GATT service missing; check integrated firmware")
                if self.config.microphone and client.mtu_size < 177:
                    raise RuntimeError("BLE ATT MTU below 177; microphone cannot stream")
                # Keep only a verified peripheral identity. Windows HID can
                # reconnect first and stop its advertising before this process.
                self.state.data["device_address"] = device.address
                self.state.save()
                await self.configure()
                try:
                    capabilities = json.loads(bytes(await client.read_gatt_char(STATUS)))
                except (ValueError, UnicodeError):
                    capabilities = {}
                if isinstance(capabilities, dict):
                    self.reply_text_supported = capabilities.get("ask_reply") is True
                    self.reply_audio_supported = capabilities.get("ask_reply_audio") is True
                    self.reply_stream_supported = capabilities.get("ask_audio_stream") is True
                    self.wifi_supported = capabilities.get("wifi_voice") is True
                await self.send_panel()  # Set watch time before its pinned TLS handshake.
                await self.provision_wifi()
                await client.start_notify(EVENT, self.on_event)
                if self.config.microphone:
                    await client.start_notify(MIC_AUDIO, self.on_audio)
                    await self.prepare_microphone()
                    await self.prepare_ask()
                LOG.info("Vibe BLE connected; voice shortcuts use standard keyboard HID")
                self.reconnect_requested = False
                self.report(connection="connected", device=device.name or "Vibe", error="")
                while client.is_connected:
                    if self.reconnect_requested and not self.recording:
                        break
                    now = time.monotonic()
                    if self.recording:
                        self.state.activity(time.time(), seconds=min(1, now - self.last_tick))
                        self.last_tick = now
                        reason = self.fault or (self.microphone.fault if self.ask_capture is None else "")
                        if now - self.last_audio > 1.2:
                            reason = "BLE audio stalled"
                        if reason:
                            await self.interrupt(reason)
                        elif self.ask_capture is None:
                            self.microphone.validate_route()
                    try:
                        event = await asyncio.wait_for(self.events.get(), 0.2)
                    except TimeoutError:
                        event = None
                    if event:
                        await self.handle_event(event)
                    # Defer quota and panel writes during capture; heartbeat remains short.
                    if not self.recording:
                        if now - self.last_panel >= 10:
                            await self.send_panel()
                    if now - self.last_ready >= 10:
                        await self.ready(self.microphone.ready and self.mic_ready)
            finally:
                await self.native_voice.cancel()
                self.reply_text_supported = self.reply_audio_supported = False
                self.reply_stream_supported = False
                self.ask_capture = None
                self.ask_pcm.clear()
                self.microphone.end()
                if client.is_connected:
                    with suppress(Exception):
                        await self.write(MIC_CONTROL, b"\x00")
                        await self.voice("error" if self.recording else "idle")
                        await self.ready(False)
                self.recording = self.mic_ready = False
                self.microphone.close()
                self.state.save()
                self.client = None
                self.report(connection="disconnected", microphone=False, phase="idle")

    async def run(self):
        if self.dashboard:
            self.dashboard.bind(self)
            self.report(settings={key: getattr(self.config, key) for key in
                                  SETTING_KEYS | {"idle_expression_mask", "desktop_theme"}})
        try:
            await self.start_wifi()
        except (ValueError, OSError):
            LOG.warning("Wi-Fi listener unavailable; check local setup and port")
        quota_task = asyncio.create_task(self.quota_loop())
        reply_task = asyncio.create_task(self.reply_loop())
        self.refresh_requested.set()
        address = self.config.address or self.state.data.get("device_address", "")
        known_device = BLEDevice(address, "Vibe", None) if address else None
        try:
            while True:
                devices = [known_device] if known_device else await discover(self.config.address)
                if len(devices) > 1:
                    raise RuntimeError("Multiple StopWatch devices found; set address in config.local.json")
                if not devices:
                    self.report(connection="searching")
                    LOG.info("Waiting for Vibe-* or legacy M5Codex-*; open Vibe on StopWatch")
                    await asyncio.sleep(5)
                    continue
                known_device = devices[0]
                LOG.info("Connecting to Vibe at %s", known_device.address)
                self.report(connection="connecting")
                try:
                    await self.session(known_device)
                except (RuntimeError, OSError, TimeoutError, BleakError, PortAudioError) as exc:
                    self.report(connection="disconnected", microphone=False, error=str(exc) or type(exc).__name__)
                    LOG.warning("BLE session ended (%s): %s", type(exc).__name__, str(exc) or "no details")
                await asyncio.sleep(5)
        finally:
            if self.wifi_server:
                await self.wifi_server.close()
            reply_task.cancel()
            with suppress(asyncio.CancelledError):
                await reply_task
            quota_task.cancel()
            with suppress(asyncio.CancelledError):
                await quota_task
            self.microphone.close()
            await self.codex.close()

    async def quota_loop(self):
        while True:
            try:
                await asyncio.wait_for(self.refresh_requested.wait(), self.config.quota_poll_seconds)
            except TimeoutError:
                pass
            self.refresh_requested.clear()
            await self.poll_quota()
