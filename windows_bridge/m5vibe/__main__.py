import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from . import __version__
from .config import Config
from .panel import weekly_window


async def ask_doctor(config):
    from .ask import AskError
    from .grokbot_voice import SubscriptionVoice

    error = config.ask_config_error()
    if error:
        return {"ask": "unavailable", "ask_message": error,
                "ask_transcriber": "native Grok Bot subscription voice (cloud audio)",
                "ask_reply": "problem", "ask_reply_message": "Native voice not configured"}
    try:
        await asyncio.to_thread(SubscriptionVoice(config.grokbot_voice_agent_id, lambda *args: None).check)
        return {"ask": "ready", "ask_message": "Native desktop login ready; doctor does not start a voice call",
                "ask_transcriber": "native Grok Bot subscription voice (cloud audio)",
                "ask_reply": "ready", "ask_reply_message": "Native voice ready"}
    except AskError as exc:
        return {"ask": "unavailable", "ask_message": str(exc), "ask_transcriber": "unavailable",
                "ask_reply": "problem", "ask_reply_message": "Native voice not ready"}


async def doctor(config):
    import sounddevice as sd

    from .audio import cable_devices
    from .codex import CodexRPC
    from .grok import GrokUsage, GrokUsageError
    result = {"platform": sys.platform, "audio": "unavailable", "codex": "unavailable"}
    result.update(await ask_doctor(config))
    try:
        output, capture = cable_devices()
        result.update(audio="ready", virtual_output=sd.query_devices(output)["name"],
                      virtual_input=sd.query_devices(capture)["name"])
    except RuntimeError as exc:
        result["audio_message"] = str(exc)
    codex = CodexRPC(config.codex_command)
    try:
        await codex.start()
        result["codex"] = "ready" if weekly_window(await codex.limits()) else "weekly quota unavailable"
        threads = await codex.threads()
        result["stored_threads_readable"] = isinstance(threads.get("data"), list)
        result["keyboard_hid"] = "standard voice shortcuts; verify after flashing"
    except (RuntimeError, OSError, TimeoutError):
        result["codex_message"] = "Codex CLI login or app-server check required"
    finally:
        await codex.close()
    if config.grok_usage:
        try:
            reading = await asyncio.to_thread(GrokUsage(config.grok_auth_file).read)
            result.update(grok="ready", x_shared_left_pct=reading["left"],
                          x_shared_reset=reading["reset"], x_unified=reading["unified"])
        except GrokUsageError as exc:
            result.update(grok="unavailable", grok_message=str(exc))
    else:
        result["grok"] = "disabled"
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if (result["codex"] == "ready" and result["ask"] == "ready" and result["ask_reply"] == "ready"
                 and (result["audio"] == "ready" or not config.microphone)) else 2


async def execute(args, dashboard=None):
    config = Config.load(args.config)
    if args.command == "init":
        config.save(args.config)  # Also remove retired Ask fields from existing configurations.
        print(f"Configuration: {args.config.resolve()}")
        print(config.ask_config_error() or "Ask Grok Bot: subscription voice configured")
        return 0
    if args.command == "doctor":
        return await doctor(config)
    if args.command == "scan":
        from .bridge import discover
        devices = await discover(config.address)
        print(json.dumps([{"name": device.name, "address": device.address} for device in devices],
                         indent=2, ensure_ascii=False))
        return 0
    from .bridge import Bridge
    from .runtime import start_health
    server = dashboard.server if dashboard else start_health()
    if server is None:
        print("Vibe Bridge is already running")
        return 0
    try:
        await Bridge(config, args.config.parent / ".state" / "panel.json", dashboard=dashboard).run()
    finally:
        server.shutdown()
        server.server_close()
    return 0


def main():
    parser = argparse.ArgumentParser(description="Vibe Windows BLE voice and quota bridge")
    parser.add_argument("--version", action="version", version=f"Vibe {__version__}")
    parser.add_argument("command", choices=("init", "doctor", "scan", "run"), nargs="?", default="run")
    parser.add_argument("--headless", action="store_true", help="Run without the Windows tray/settings window")
    parser.add_argument("--show", action="store_true", help="Open the status window when the tray starts")
    parser.add_argument("--config", type=Path, default=Path(__file__).resolve().parents[1] / "config.local.json")
    args = parser.parse_args()
    if args.headless and args.show:
        parser.error("Choose --headless or --show, not both")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if sys.platform != "win32":
        parser.error("This companion runs natively on Windows")
    # Establish MTA before importing PortAudio or PyWinRT; a console has no
    # Windows GUI message pump for STA Bluetooth callbacks.
    import ctypes
    result = ctypes.windll.ole32.CoInitializeEx(None, 0)
    if result not in (0, 1):
        parser.error("Windows COM MTA initialization failed")
    from bleak.exc import BleakError
    try:
        if args.command == "run" and not args.headless:
            from .desktop import run_desktop
            return run_desktop(args, execute)
        return asyncio.run(execute(args))
    except KeyboardInterrupt:
        return 0
    except (ValueError, RuntimeError, BleakError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
