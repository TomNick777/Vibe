"""Read the existing Windows Grok Bot login; never export, refresh or rewrite it."""
import base64
import ctypes
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from uuid import uuid4

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .ask import AskError, NoRedirect

CLIENT_VERSION = "0.72.1"
RPC_METHODS = {"VoiceCallHarnessSession", "VoiceCallHarnessTool", "MintSandVoiceCallSecret",
               "EnsureSandBox", "ListGrokBotTranscriptEntries"}
GATEWAY_METHODS = {"setVoiceCallPresence", "recordVoiceCall", "getVoiceCall"}


class Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def unprotect(raw):
    source = ctypes.create_string_buffer(raw)
    value = Blob(len(raw), ctypes.cast(source, ctypes.POINTER(ctypes.c_ubyte)))
    result = Blob()
    if not ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(value), None, None, None, None, 1, ctypes.byref(result)):
        raise AskError("Grok Bot Windows secure storage unavailable")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(result.data)


def checksum(machine, now):
    stamp = int(now / 1000)
    parts = [(stamp >> (shift % 32)) & 255 for shift in (40, 32, 24, 16, 8, 0)]
    previous = 165
    for i in range(6):
        parts[i] = ((parts[i] ^ previous) + i) % 256
        previous = parts[i]
    return base64.urlsafe_b64encode(bytes(parts)).decode().rstrip("=") + machine


def safe_gateway_url(raw):
    url = urllib.parse.urlsplit(raw)
    host = url.hostname or ""
    allowed = any(host == suffix or host.endswith("." + suffix)
                  for suffix in ("cursor.sh", "cursor.com", "cursorvm.com"))
    if (url.scheme != "https" or not allowed or url.username or url.password or url.query or url.fragment
            or url.port not in (None, 443)):
        raise AskError("Grok Bot gateway endpoint unsupported")
    return raw.rstrip("/")


class DesktopAccount:
    def __init__(self, root=None, opener=None, decrypt_key=unprotect, clock=time.time):
        self.root = root or Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming")) / "Grok Bot"
        self.opener = opener or urllib.request.build_opener(NoRedirect())
        self.decrypt_key = decrypt_key
        self.clock = clock
        self.scope = None
        self.gateway_info = None

    def headers(self):
        try:
            state = json.loads((self.root / "Local State").read_text(encoding="utf-8"))
            encrypted = base64.b64decode(state["os_crypt"]["encrypted_key"], validate=True)
            if encrypted[:5] != b"DPAPI":
                raise ValueError
            aes = AESGCM(self.decrypt_key(encrypted[5:]))

            def decrypt(value):
                data = base64.b64decode(value, validate=True)
                if data[:3] != b"v10":
                    raise ValueError
                return aes.decrypt(data[3:15], data[15:], None).decode("utf-8")

            secrets = json.loads((self.root / "sand-secrets.json").read_text(encoding="utf-8"))
            accounts = json.loads(secrets["cursor-accounts"])
            scope = hashlib.sha256(str(accounts["active"]).encode()).hexdigest()
            if self.scope is not None and self.scope != scope:
                raise AskError("Grok Bot account changed; check the configured Bot and restart Bridge")
            account = accounts["accounts"][accounts["active"]]
            token = decrypt(account["cursor-access-token"])
            machine = decrypt(secrets["cursor-machine-id"])
            self.scope = scope
            headers = {"authorization": "Bearer " + token, "content-type": "application/json",
                       "connect-protocol-version": "1", "x-cursor-client-type": "sand",
                       "x-cursor-client-version": CLIENT_VERSION, "x-cursor-client-source": "sand-desktop",
                       "x-cursor-client-os": "win32", "x-sand-box-namespace": "prod", "x-ghost-mode": "true",
                       "x-cursor-checksum": checksum(machine, self.clock()), "x-request-id": str(uuid4()),
                       "x-cursor-timezone": "Asia/Shanghai"}
            if account.get("cursor-selected-team-id"):
                headers["x-cursor-team-id"] = decrypt(account["cursor-selected-team-id"])
            return headers
        except AskError:
            raise
        except Exception:
            raise AskError("Grok Bot desktop login unavailable; open Grok Bot and sign in") from None

    def check(self):
        self.headers()  # Local only: doctor does not mint a credential or send any request.

    def request(self, url, body, headers):
        try:
            request = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
            with self.opener.open(request, timeout=15) as response:
                raw = response.read(2 * 1024 * 1024 + 1)
                if len(raw) > 2 * 1024 * 1024:
                    raise AskError("Grok Bot response exceeds limit")
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as error:
            code = error.code
            error.close()
            raise AskError(f"Grok Bot native HTTP {code}; no request retried") from None
        except AskError:
            raise
        except Exception:
            raise AskError("Grok Bot native transport failed; delivery unconfirmed, no retry") from None

    def rpc(self, method, body):
        if method not in RPC_METHODS:
            raise AskError("Grok Bot RPC not supported")
        return self.request("https://api2.cursor.sh/aiserver.v1.GrokBotService/" + method, body, self.headers())

    def gateway(self, method, body):
        if method not in GATEWAY_METHODS:
            raise AskError("Grok Bot gateway method not supported")
        self.check()  # Reject an account switch before reusing any sandbox credentials.
        if self.gateway_info is None:
            self.gateway_info = self.rpc("EnsureSandBox", {"wake": True, "supportsAsleepBox": True})
        info = self.gateway_info
        url = safe_gateway_url(info["gatewayUrl"]) + "/api/" + method
        return self.request(url, body, {"Authorization": "Bearer " + info["gatewayToken"],
                                      "content-type": "application/json",
                                      "x-anyrun-network-token": info["networkToken"]})
