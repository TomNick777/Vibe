import asyncio
import base64
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from m5vibe.ask import AskError
from m5vibe.bridge import Bridge
from m5vibe.config import Config
from m5vibe.grokbot_account import DesktopAccount, safe_gateway_url
from m5vibe.grokbot_voice import SubscriptionVoice, landed_rows, voice_url


def credential(url="wss://api.x.ai/v1/realtime?enable_async_updates=true"):
    return {"websocketUrl": url, "model": "native-test", "clientSecret": "synthetic-temporary-secret",
            "expiresAtUnixSeconds": int(time.time()) + 300}


@pytest.mark.parametrize("url", [
    "ws://api.x.ai/v1/realtime", "wss://api.x.ai.evil/v1/realtime", "wss://api.x.ai:444/v1/realtime",
    "wss://user:password@api.x.ai/v1/realtime", "wss://api.x.ai/other", "wss://api.x.ai/v1/realtime#frag",
    "wss://api.x.ai/v1/realtime?unknown=1",
])
def test_voice_rejects_unsafe_urls(url):
    with pytest.raises(AskError):
        voice_url(credential(url))


def test_voice_expiry_and_native_async_parameter():
    assert "enable_async_updates=true" in voice_url(credential())
    assert "model=native-test" in voice_url(credential())
    value = credential()
    value["expiresAtUnixSeconds"] = int(time.time()) - 1
    with pytest.raises(AskError):
        voice_url(value)
    assert safe_gateway_url("https://box.cursorvm.com/") == "https://box.cursorvm.com"
    for url in ("http://box.cursorvm.com", "https://cursorvm.com.evil", "https://u:p@box.cursorvm.com"):
        with pytest.raises(AskError):
            safe_gateway_url(url)


def native_login(tmp_path):
    key = bytes(range(32))
    aes = AESGCM(key)

    def encrypted(text):
        nonce = bytes(range(12))
        return base64.b64encode(b"v10" + nonce + aes.encrypt(nonce, text.encode(), None)).decode()

    state = {"os_crypt": {"encrypted_key": base64.b64encode(b"DPAPI" + b"synthetic").decode()}}
    secrets = {"cursor-machine-id": encrypted("synthetic-machine"), "cursor-accounts": json.dumps({
        "active": "synthetic-user", "accounts": {"synthetic-user": {
            "cursor-access-token": encrypted("synthetic-access-token")}}})}
    (tmp_path / "Local State").write_text(json.dumps(state))
    (tmp_path / "sand-secrets.json").write_text(json.dumps(secrets))
    return DesktopAccount(tmp_path, opener=Mock(), decrypt_key=lambda _: key)


def test_existing_login_is_read_only_bounded_and_account_pinned(tmp_path):
    account = native_login(tmp_path)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    headers = account.headers()
    assert headers["authorization"] == "Bearer synthetic-access-token"
    account.check()
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before
    secrets = json.loads((tmp_path / "sand-secrets.json").read_text())
    values = json.loads(secrets["cursor-accounts"])
    values["active"] = "other-user"
    secrets["cursor-accounts"] = json.dumps(values)
    (tmp_path / "sand-secrets.json").write_text(json.dumps(secrets))
    with pytest.raises(AskError, match="account changed"):
        account.check()


def test_native_transport_redacts_errors_and_does_not_retry(tmp_path):
    account = native_login(tmp_path)
    account.opener.open.side_effect = OSError("synthetic-access-token private URL")
    with pytest.raises(AskError) as error:
        account.rpc("MintSandVoiceCallSecret", {})
    assert "synthetic-access-token" not in str(error.value)
    assert account.opener.open.call_count == 1
    with pytest.raises(AskError):
        account.rpc("SendGrokBotUserMessage", {})
    with pytest.raises(AskError):
        account.gateway("sendPrompt", {})


def row(call="call1", identity="one", at=100, kind="send-message", content="task complete"):
    entry = {"kind": kind, "id": identity, "timestampMs": at,
             "message": {"type": "text", "channel": "voice:" + call, "content": content}}
    return {"body": base64.b64encode(json.dumps(entry).encode()).decode()}


def test_task_results_reject_cross_call_replay_old_rows_and_unrelated_messages():
    seen = set()
    response = {"entries": [row(call="other"), row(at=99), row(kind="message"), row(), row(),
                            {"body": "invalid"}, row(identity="two", content="") ]}
    assert landed_rows(response, "call1", 100, seen) == ["task complete"]
    assert landed_rows(response, "call1", 100, seen) == []


class FakeSocket:
    def __init__(self):
        self.incoming = asyncio.Queue()
        self.incoming.put_nowait(json.dumps({"type": "session.created"}))
        self.sent = []
        self.pcm = bytearray()
        self.closed = False

    async def send(self, raw):
        value = json.loads(raw)
        self.sent.append(value)
        kind = value["type"]
        if kind == "session.update":
            self.incoming.put_nowait(json.dumps({"type": "session.updated"}))
        elif kind == "input_audio_buffer.append":
            self.pcm.extend(base64.b64decode(value["audio"]))
        elif kind == "response.cancel":
            self.incoming.put_nowait(json.dumps({"type": "response.done", "response": {"status": "cancelled"}}))
        elif kind == "response.create":
            for event in [{"type": "response.created"},
                          {"type": "conversation.item.input_audio_transcription.completed", "transcript": "合成",
                           "item_id": "user1", "status": "in_progress"},
                          {"type": "conversation.item.input_audio_transcription.completed", "transcript": "合成测试",
                           "item_id": "user1"},
                          {"type": "conversation.item.input_audio_transcription.completed", "transcript": "合成测试",
                           "item_id": "user1"},
                          {"type": "response.output_audio.delta", "delta": base64.b64encode(bytes(640)).decode()},
                          {"type": "response.output_audio_transcript.done", "transcript": "测试回复"},
                          {"type": "response.done", "response": {"status": "completed"}}]:
                self.incoming.put_nowait(json.dumps(event))

    async def recv(self):
        return await self.incoming.get()

    async def close(self):
        self.closed = True


class FakeAccount:
    def __init__(self):
        self.record = None
        self.calls = []

    def rpc(self, method, body):
        self.calls.append((method, body))
        if method == "MintSandVoiceCallSecret":
            return credential()
        if method == "VoiceCallHarnessSession":
            return {"instructions": "synthetic-private-context", "tools": [
                {"name": name, "type": "function", "parameters": {}} for name in
                ("send_task", "search_conversations", "end_the_call")]}
        if method == "VoiceCallHarnessTool":
            return {"kind": "VOICE_CALL_HARNESS_TOOL_OUTCOME_KIND_SERVED", "output": {"relay": "accepted"}}
        return {"entries": []}

    def gateway(self, method, body):
        self.calls.append((method, body))
        if method == "recordVoiceCall":
            self.record = body["record"]


def test_audio_upload_before_release_native_reply_and_record_cleanup():
    async def scenario():
        account, callback = FakeAccount(), Mock()
        socket = FakeSocket()
        provider = SubscriptionVoice("configured-agent", callback, account, AsyncMock(return_value=socket))
        provider.begin("capture1")
        provider.push(bytes(640))
        provider.push(bytes(1280))
        await asyncio.wait_for(provider.finish(), 2)
        callback.assert_called_once_with("capture1", "测试回复", bytes(640))
        assert socket.pcm == bytes(1920)
        kinds = [value["type"] for value in socket.sent]
        assert kinds.index("input_audio_buffer.append") < kinds.index("input_audio_buffer.commit")
        assert kinds.count("input_audio_buffer.commit") == 1
        await provider.close()
        assert socket.closed
        assert len(account.record["turns"]) == 2
        assert account.record["ending"] == "hung-up"
        assert account.calls[-1][0] == "setVoiceCallPresence"
        assert account.calls[-1][1]["isOnTheLine"] is False
        assert all(body.get("agentId", "configured-agent") == "configured-agent"
                   for method, body in account.calls if method == "VoiceCallHarnessTool")
    asyncio.run(scenario())


def test_cancel_never_commits_and_tool_duplicate_never_dispatches_twice():
    async def scenario():
        account, socket = FakeAccount(), FakeSocket()
        provider = SubscriptionVoice("configured-agent", Mock(), account, AsyncMock(return_value=socket))
        provider.begin("capture1")
        provider.push(bytes(640))
        await provider.cancel()
        assert not any(value["type"] == "input_audio_buffer.commit" for value in socket.sent)
        provider.closed = False
        provider.socket = socket
        provider.tools = {"send_task"}
        provider.call_id = "call1"
        provider.audio = bytearray(bytes(10))
        event = {"call_id": "same-call", "name": "send_task", "arguments": '{"request":"test"}'}
        await provider.tool(event, "capture1")
        await provider.tool(event, "capture1")
        assert sum(method == "VoiceCallHarnessTool" for method, _ in account.calls) == 1
        assert provider.pending_work[0][0] == "capture1"
        provider.closed = True
    asyncio.run(scenario())


def test_new_capture_interrupts_old_generation_without_replaying_partial_audio():
    async def scenario():
        socket, callback = FakeSocket(), Mock()
        provider = SubscriptionVoice("configured-agent", callback, FakeAccount(), AsyncMock(return_value=socket))
        await provider.connect()
        provider.response_done.clear()
        provider.audio = bytearray(bytes(640))
        provider.text = "先前未播完的话"
        provider.begin("new-capture")
        provider.push(bytes(640))
        await asyncio.wait_for(provider.finish(), 2)
        callback.assert_called_once_with("new-capture", "测试回复", bytes(640))
        kinds = [item["type"] for item in socket.sent]
        assert kinds.index("response.cancel") < kinds.index("input_audio_buffer.append")
        await provider.close()
        assert provider.account.gateway_info is None
    asyncio.run(scenario())


def test_native_pcm_reaches_watch_codec(tmp_path):
    async def scenario():
        bridge = Bridge(Config(), tmp_path / "state.json")
        bridge.client = SimpleNamespace(is_connected=True, mtu_size=247)
        bridge.reply_text_supported = bridge.reply_audio_supported = bridge.reply_stream_supported = True
        bridge.write = AsyncMock()
        bridge.send_audio_stream = AsyncMock()
        await bridge.send_reply("capture", "原生回复", bytes(640))
        assert bridge.send_audio_stream.await_count == 1
        assert bridge.send_audio_stream.call_args.args[3] == bytes(164)
    asyncio.run(scenario())


def test_voice_config_requires_bot_id():
    config = Config(grokbot_voice_agent_id="configured-agent")
    config.validate()
    assert config.ask_config_error() == ""
    assert Config().ask_config_error()
