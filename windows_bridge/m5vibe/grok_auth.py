"""Ask the official CLI to renew its own credentials, without starting a session."""
import asyncio
import json
import os
import shutil
import subprocess


async def _renew(auth_path):
    executable = shutil.which("grok")
    if not executable:
        raise RuntimeError("Grok CLI not found; install it to enable automatic sign-in renewal")
    environment = dict(os.environ, GROK_AUTH_PATH=str(auth_path.resolve()), GROK_DISABLE_AUTOUPDATER="1")
    process = await asyncio.create_subprocess_exec(
        executable, "agent", "--no-leader", "stdio", stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    async def request(request_id, method, params):
        process.stdin.write((json.dumps({"jsonrpc": "2.0", "id": request_id,
                                        "method": method, "params": params}) + "\n").encode())
        await process.stdin.drain()
        while line := await process.stdout.readline():
            message = json.loads(line)
            if not isinstance(message, dict):
                raise RuntimeError("Grok CLI returned an invalid renewal response")
            if "method" in message:
                if "id" in message:
                    process.stdin.write((json.dumps({"jsonrpc": "2.0", "id": message["id"],
                        "error": {"code": -32601, "message": "Unsupported request"}}) + "\n").encode())
                    await process.stdin.drain()
                continue
            if message.get("id") == request_id:
                if "error" in message:
                    raise RuntimeError("Grok CLI sign-in renewal failed")
                result = message.get("result", {})
                if not isinstance(result, dict):
                    raise RuntimeError("Grok CLI returned an invalid renewal response")
                return result
        raise RuntimeError("Grok CLI disconnected during sign-in renewal")

    async def exchange():
        await request(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
        # No session/new, prompt, authenticate or browser login. The CLI owns refresh and storage.
        response = await request(2, "_x.ai/auth/getBearerToken", {})
        result = response.get("result") or {}
        if not isinstance(result, dict) or not result.get("token"):
            raise RuntimeError("Grok sign-in required; run grok login --oauth")

    try:
        await asyncio.wait_for(exchange(), 25)
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        # Drain remaining notifications: wait() alone can hang on a full stdout pipe after kill().
        await asyncio.wait_for(process.communicate(), 5)


def renew_login(auth_path):
    """Discard the exported token; callers re-read the official login file."""
    try:
        asyncio.run(_renew(auth_path))
    except (OSError, ValueError, TimeoutError):
        raise RuntimeError("Grok CLI sign-in renewal unavailable; retrying on next quota poll") from None
