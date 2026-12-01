import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from m5vibe.grok_auth import _renew, renew_login


def fake_process(responses):
    sent = []
    process = SimpleNamespace(returncode=None, killed=False)
    def kill():
        process.killed = True
        process.returncode = -1
    process.kill = kill
    process.wait = AsyncMock()
    process.communicate = AsyncMock(return_value=(b"", b""))
    process.stdin = SimpleNamespace(write=lambda data: sent.append(json.loads(data)), drain=AsyncMock())
    process.stdout = SimpleNamespace(readline=AsyncMock(side_effect=[
        json.dumps(response).encode() + b"\n" for response in responses]))
    return process, sent


@pytest.mark.parametrize("result", [{"result": {"token": "secret-token"}}, {"result": {"token": None}},
                                    {"error": "secret upstream failure"}])
def test_official_cli_exchange_and_cleanup(tmp_path, monkeypatch, result):
    process, sent = fake_process([
        {"jsonrpc": "2.0", "id": 1, "result": {}},
        {"jsonrpc": "2.0", "id": 2, "result": result},
    ])
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr("m5vibe.grok_auth.shutil.which", lambda name: "grok.exe")
    monkeypatch.setattr("m5vibe.grok_auth.asyncio.create_subprocess_exec", spawn)
    if result.get("result", {}).get("token"):
        assert renew_login(tmp_path / "auth.json") is None
    else:
        with pytest.raises(RuntimeError, match="sign-in required"):
            renew_login(tmp_path / "auth.json")
    assert process.killed and process.communicate.await_count == 1
    assert [msg["method"] for msg in sent] == ["initialize", "_x.ai/auth/getBearerToken"]
    assert spawn.call_args.args == ("grok.exe", "agent", "--no-leader", "stdio")
    assert spawn.call_args.kwargs["env"]["GROK_AUTH_PATH"] == str((tmp_path / "auth.json").resolve())
    assert spawn.call_args.kwargs["env"]["GROK_DISABLE_AUTOUPDATER"] == "1"


def test_timeout_kills_cli_and_keeps_errors_sanitized(tmp_path, monkeypatch):
    process, _ = fake_process([])
    async def timeout():
        raise TimeoutError("secret-token")
    process.stdout.readline = timeout
    monkeypatch.setattr("m5vibe.grok_auth.shutil.which", lambda name: "grok.exe")
    monkeypatch.setattr("m5vibe.grok_auth.asyncio.create_subprocess_exec", AsyncMock(return_value=process))
    with pytest.raises(RuntimeError, match="renewal unavailable") as error:
        renew_login(tmp_path / "auth.json")
    assert "secret" not in str(error.value)
    assert process.killed and process.communicate.await_count == 1


def test_missing_cli_has_no_interactive_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr("m5vibe.grok_auth.shutil.which", lambda name: None)
    with pytest.raises(RuntimeError, match="CLI not found"):
        asyncio.run(_renew(tmp_path / "auth.json"))
