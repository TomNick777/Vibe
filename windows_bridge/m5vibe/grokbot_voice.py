"""Grok Bot subscription calls using native desktop login; no audio files."""
import asyncio
import base64
import json
import logging
import time
import urllib.parse
from contextlib import suppress
from uuid import uuid4

from .ask import AskError
from .grokbot_account import DesktopAccount

LOG = logging.getLogger("m5vibe")


def voice_url(credential, clock=time.time):
    url = urllib.parse.urlsplit(credential["websocketUrl"])
    if (url.scheme != "wss" or url.hostname != "api.x.ai" or url.port not in (None, 443)
            or url.path != "/v1/realtime" or url.username or url.password or url.fragment):
        raise AskError("Grok Bot voice endpoint unsupported")
    query = urllib.parse.parse_qs(url.query, strict_parsing=True)
    if set(query) - {"enable_async_updates", "model"}:
        raise AskError("Grok Bot voice parameters changed")
    if not credential.get("clientSecret") or int(credential["expiresAtUnixSeconds"]) - clock() < 30:
        raise AskError("Grok Bot temporary voice credential unavailable")
    query["model"] = [credential["model"]]
    return urllib.parse.urlunsplit(url._replace(query=urllib.parse.urlencode(query, doseq=True)))


async def open_socket(credential):
    try:
        from websockets.asyncio.client import connect
    except ImportError:
        raise AskError("Reinstall windows_bridge dependencies to enable Grok Bot subscription calls") from None

    class NoRedirectConnect(connect):
        def process_redirect(self, exception):
            return exception

    return await NoRedirectConnect(voice_url(credential),
                                  subprotocols=["xai-client-secret." + credential["clientSecret"]],
                                  open_timeout=15, close_timeout=3, max_size=2 * 1024 * 1024)


def landed_rows(response, call_id, since_ms, seen):
    """Accept only results addressed to this call in the configured Bot's owner transcript."""
    result = []
    for row in response.get("entries", []):
        try:
            entry = json.loads(base64.b64decode(row["body"], validate=True))
            message = entry.get("message", {})
            identity = entry["id"]
            if (entry.get("kind") != "send-message" or message.get("type") != "text"
                    or message.get("channel") != "voice:" + call_id
                    or entry.get("timestampMs", 0) < since_ms or identity in seen):
                continue
            text = message.get("content")
            if not isinstance(text, str) or not text.strip() or len(text.encode()) > 12000:
                continue
            seen.add(identity)
            result.append(text)
        except (ValueError, TypeError, KeyError):
            continue
    return result


class SubscriptionVoice:
    def __init__(self, agent_id, callback, account=None, connector=open_socket):
        self.agent_id = agent_id
        self.callback = callback
        self.account = account or DesktopAccount()
        self.connector = connector
        self.socket = None
        self.opening = None
        self.reader = self.maintenance = self.pump = None
        self.tools = set()
        self.pending_tools = set()
        self.tool_ids = set()
        self.pending_work = []
        self.seen_results = set()
        self.turns = []
        self.nudges = []
        self.recording = False
        self.capture_id = None
        self.waiter = None
        self.input_queue = None
        self.response_done = asyncio.Event()
        self.response_done.set()
        self.audio = bytearray()
        self.text = ""
        self.call_id = ""
        self.conversation_id = None
        self.started_ms = 0
        self.last_activity = 0
        self.closed = True
        self.send_lock = asyncio.Lock()
        self.cleanup_done = asyncio.Event()
        self.cleanup_done.set()

    def check(self):
        import importlib.util
        if importlib.util.find_spec("websockets") is None:
            raise AskError("Reinstall windows_bridge dependencies for subscription calls")
        self.account.check()

    async def send(self, value):
        async with self.send_lock:
            if self.closed or self.socket is None:
                raise AskError("Grok Bot voice disconnected; no request replayed")
            await asyncio.wait_for(self.socket.send(json.dumps(value, ensure_ascii=False)), 5)

    async def connect(self):
        await self.cleanup_done.wait()
        if self.socket is not None and not self.closed:
            return
        self.closed = False
        self.call_id = "vibe-" + uuid4().hex
        self.conversation_id = None
        self.started_ms = int(time.time() * 1000)
        self.last_activity = time.monotonic()
        self.turns.clear()
        self.nudges.clear()
        self.pending_work.clear()
        self.tool_ids.clear()
        self.seen_results.clear()
        try:
            plan, credential = await asyncio.gather(
                asyncio.to_thread(self.account.rpc, "VoiceCallHarnessSession", {
                    "agentId": self.agent_id, "agentName": "Grok Bot", "spokenLanguage": "zh-CN"}),
                asyncio.to_thread(self.account.rpc, "MintSandVoiceCallSecret", {}))
            self.model = credential["model"]
            self.tools = {tool["name"] for tool in plan["tools"]} & {
                "send_task", "search_conversations", "end_the_call"}
            self.socket = await self.connector(credential)
            event = json.loads(await asyncio.wait_for(self.socket.recv(), 10))
            if event.get("type") != "session.created":
                raise AskError("Grok Bot voice session rejected")
            await self.send({"type": "session.update", "session": {
                "instructions": plan["instructions"] + (
                    "\n当前使用Vibe圆屏手表，按住说话、松手听回复。请用简短中文回答，"
                    "通常一两句，最多六十字。任务完成前不要声称已完成；保持原有审批要求。"),
                "tools": [tool for tool in plan["tools"] if tool["name"] in self.tools],
                "turn_detection": {"type": None}, "resumption": {"enabled": True},
                "audio": {"input": {"format": {"type": "audio/pcm", "rate": 16000},
                                    "transcription": {"model": "grok-transcribe", "language_hint": "zh"}},
                          "output": {"format": {"type": "audio/pcm", "rate": 16000}}}}})
            while True:
                event = json.loads(await asyncio.wait_for(self.socket.recv(), 10))
                if event["type"] == "conversation.created":
                    self.conversation_id = event.get("conversation", {}).get("id")
                if event["type"] == "session.updated":
                    break
                if event["type"] == "error":
                    raise AskError("Grok Bot voice configuration rejected")
            await asyncio.to_thread(self.account.gateway, "setVoiceCallPresence", {
                "id": self.agent_id, "callId": self.call_id, "isOnTheLine": True, "acceptsOverheard": False})
            self.reader = asyncio.create_task(self.receive())
            self.maintenance = asyncio.create_task(self.maintain())
            LOG.info("Grok Bot subscription voice connected; native login, PCM16 16kHz")
        except BaseException:
            await self.close("failed")
            raise

    def begin(self, capture_id):
        if self.recording:
            raise AskError("Grok Bot voice capture already active")
        self.recording = True
        self.capture_id = capture_id
        self.last_activity = time.monotonic()
        self.input_queue = asyncio.Queue(maxsize=1600)
        self.waiter = asyncio.get_running_loop().create_future()
        # Consume a failure even if the user cancels before finish() awaits it.
        self.waiter.add_done_callback(lambda future: None if future.cancelled() else future.exception())
        self.pump = asyncio.create_task(self.upload())

    def push(self, pcm):
        if self.recording and self.input_queue is not None:
            try:
                self.input_queue.put_nowait(pcm)
            except asyncio.QueueFull:
                raise AskError("Grok Bot voice input overflow; capture canceled") from None

    async def upload(self):
        try:
            await self.connect()
            if not self.response_done.is_set():
                await self.send({"type": "response.cancel"})
                await asyncio.wait_for(self.response_done.wait(), 5)
            while True:
                pcm = await self.input_queue.get()
                if pcm is None:
                    return
                await self.send({"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm).decode()})
        except asyncio.CancelledError:
            raise
        except Exception:
            self.fail("Grok Bot voice upload failed; no request replayed")

    def fail(self, message):
        if self.waiter is not None and not self.waiter.done():
            self.waiter.set_exception(AskError(message))

    async def finish(self):
        self.recording = False
        await self.input_queue.put(None)
        await asyncio.wait_for(asyncio.shield(self.pump), 30)
        if self.waiter.done():
            await self.waiter
        self.released_at = time.monotonic()
        await self.send({"type": "input_audio_buffer.commit"})
        await self.request_response()
        await asyncio.wait_for(asyncio.shield(self.waiter), 60)

    async def request_response(self):
        while self.recording and not self.closed:
            await asyncio.sleep(0.05)
        await asyncio.wait_for(self.response_done.wait(), 20)
        await self.send({"type": "response.create"})

    async def cancel(self):
        self.recording = False
        if self.pump and not self.pump.done():
            self.pump.cancel()
            await asyncio.gather(self.pump, return_exceptions=True)
        # No automatic reconnect/replay. Close discards even a partially uploaded turn.
        await self.close("disconnected")

    async def receive(self):
        try:
            while not self.closed:
                event = json.loads(await self.socket.recv())
                kind = event["type"]
                self.last_activity = time.monotonic()
                if kind == "conversation.created":
                    self.conversation_id = event.get("conversation", {}).get("id")
                elif kind == "response.created":
                    self.audio.clear()
                    self.text = ""
                    self.response_done.clear()
                    if self.recording:
                        await self.send({"type": "response.cancel"})
                elif kind in ("response.audio.delta", "response.output_audio.delta"):
                    if not self.audio:
                        LOG.info("Grok Bot voice first audio: %.2fs after release",
                                 time.monotonic() - getattr(self, "released_at", time.monotonic()))
                    self.audio.extend(base64.b64decode(event["delta"], validate=True))
                    if len(self.audio) > 640000 or len(self.audio) % 2:
                        raise AskError("Grok Bot voice reply exceeds twenty seconds")
                elif kind in ("response.audio_transcript.done", "response.output_audio_transcript.done"):
                    self.text = event.get("transcript", "")
                elif kind == "conversation.item.input_audio_transcription.completed":
                    if event.get("status") != "in_progress":
                        self.add_turn("user", event.get("transcript", ""), event.get("item_id"))
                elif kind == "response.function_call_arguments.done":
                    task = asyncio.create_task(self.tool(event, self.capture_id))
                    self.pending_tools.add(task)
                    task.add_done_callback(self.pending_tools.discard)
                elif kind == "response.done":
                    self.response_done.set()
                    if event.get("response", {}).get("status") == "cancelled":
                        self.audio.clear()
                        self.text = ""
                        continue
                    if self.audio and self.text.strip():
                        self.add_turn("assistant", self.text, event.get("response", {}).get("id"))
                        self.callback(self.capture_id, self.text, bytes(self.audio))
                        if self.waiter is not None and not self.waiter.done():
                            self.waiter.set_result(None)
                    elif event.get("response", {}).get("status") not in (None, "completed"):
                        raise AskError("Grok Bot voice response incomplete")
                elif kind == "error":
                    raise AskError("Grok Bot voice protocol error; nothing retried")
        except asyncio.CancelledError:
            raise
        except Exception:
            self.fail("Grok Bot voice disconnected; nothing retried")
            LOG.warning("Grok Bot voice receive failed; no audio or request replayed")
            await self.close("disconnected")

    def add_turn(self, speaker, text, identity=None):
        if not isinstance(text, str) or not text.strip() or len(self.turns) >= 100:
            return
        if len(text.encode()) > 12000:
            raise AskError("Grok Bot voice transcript exceeds limit")
        if identity:
            for turn in self.turns:
                if turn["id"] == identity:
                    turn["text"] = text
                    return
        self.turns.append({"id": identity or uuid4().hex, "speaker": speaker, "text": text,
                           "atMs": int(time.time() * 1000)})

    async def tool(self, event, capture):
        call = event.get("call_id")
        name = event.get("name")
        if not isinstance(call, str) or call in self.tool_ids:
            return
        self.tool_ids.add(call)  # Consume before any I/O; never repeat a tool after ambiguity.
        try:
            if name not in self.tools or len(self.tool_ids) > 128:
                raise AskError("Grok Bot voice tool not supported")
            arguments = event.get("arguments", "{}")
            if len(arguments.encode()) > 12000:
                raise AskError("Grok Bot voice tool arguments exceed limit")
            value = json.loads(arguments)
            if not isinstance(value, dict):
                raise AskError("Grok Bot voice tool arguments invalid")
            result = await asyncio.to_thread(self.account.rpc, "VoiceCallHarnessTool", {
                "agentId": self.agent_id, "callId": self.call_id, "name": name, "input": value,
                "line": {"theyJustTalked": True, "newsOwed": False, "receiptOwed": False,
                         "alreadySpokeThisTurn": bool(self.audio)}})
            output = result.get("output", {})
            served = result.get("kind") == "VOICE_CALL_HARNESS_TOOL_OUTCOME_KIND_SERVED"
            if name == "send_task" and served and output.get("relay") == "accepted":
                self.pending_work.append((capture, time.monotonic()))
                self.nudges.append({"id": call, "request": value.get("request", ""), "answer": None,
                                    "atMs": int(time.time() * 1000), "direction": "to-main"})
            await self.send({"type": "conversation.item.create", "item": {
                "type": "function_call_output", "call_id": call, "output": json.dumps(output)}})
            if name == "end_the_call":
                await asyncio.wait_for(self.response_done.wait(), 20)
                await self.close("hung-up")
            elif name == "search_conversations" or not self.audio:
                await self.request_response()
            LOG.info("Grok Bot voice native tool: %s outcome=%s", name, "served" if served else "refused")
        except asyncio.CancelledError:
            raise
        except Exception:
            self.fail("Grok Bot voice tool delivery unconfirmed; no request retried")
            LOG.warning("Grok Bot voice tool failed; no request retried")

    async def maintain(self):
        try:
            while not self.closed:
                await asyncio.sleep(2)
                now = time.monotonic()
                if self.pending_work and now - self.pending_work[0][1] > 180:
                    LOG.info("Grok Bot task still pending; result remains in Bot chat")
                    self.pending_work.clear()
                if self.recording or not self.response_done.is_set():
                    continue
                if self.pending_work:
                    response = await asyncio.to_thread(self.account.rpc, "ListGrokBotTranscriptEntries", {
                        "agentId": self.agent_id, "sessionId": "", "limit": 100})
                    if self.recording or not self.response_done.is_set():
                        continue
                    for text in landed_rows(response, self.call_id, self.started_ms, self.seen_results):
                        if not self.pending_work:
                            break
                        self.capture_id, _ = self.pending_work.pop(0)
                        await self.send({"type": "async_update.add", "event_id": "vibe-result-" + uuid4().hex,
                                         "async_update": {"topic": "work_landed", "payload": [{
                                             "message": {"type": "text", "content": text},
                                             "timestampMs": int(time.time() * 1000)}]}})
                elif now - self.last_activity > 45:
                    await self.close("hung-up")
        except asyncio.CancelledError:
            raise
        except Exception:
            LOG.warning("Grok Bot voice lifecycle interrupted; closing call")
            await self.close("disconnected")

    async def close(self, ending="hung-up"):
        if self.closed:
            return
        self.closed = True
        self.cleanup_done.clear()
        self.recording = False
        self.fail("Grok Bot voice call ended; nothing replayed")
        current = asyncio.current_task()
        # A dispatched native tool may already have side effects. Let its one
        # bounded RPC finish so the call record can retain its receipt.
        inflight = [task for task in self.pending_tools if task is not current and not task.done()]
        if inflight:
            await asyncio.wait(inflight, timeout=16)
        tasks = [task for task in (self.reader, self.maintenance, *self.pending_tools)
                 if task and task is not current and not task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self.socket is not None:
            with suppress(Exception):
                await self.socket.close()
            self.socket = None
        if self.started_ms:
            end = int(time.time() * 1000)
            record = {"callId": self.call_id, "agentId": self.agent_id, "model": getattr(self, "model", ""),
                      "realtimeConversationId": self.conversation_id, "startedAtMs": self.started_ms,
                      "endedAtMs": end, "durationMs": max(0, end - self.started_ms), "ending": ending,
                      "turns": self.turns, "nudges": self.nudges, "events": [], "toolCalls": [], "overheard": []}
            for method, body in (("recordVoiceCall", {"record": record}), ("setVoiceCallPresence", {
                    "id": self.agent_id, "callId": self.call_id, "isOnTheLine": False, "acceptsOverheard": False})):
                try:
                    await asyncio.to_thread(self.account.gateway, method, body)
                except Exception:
                    LOG.warning("Grok Bot voice %s unconfirmed; not retried", method)
            self.started_ms = 0
        self.account.gateway_info = None
        self.response_done.set()
        self.cleanup_done.set()
