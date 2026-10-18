"""Local process readiness and single-instance guard for launchers."""
import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 18743
SERVICE = "vibe-bridge"


class ExclusiveServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/health":
            self.send_error(404)
            return
        body = json.dumps({"service": SERVICE}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def start_health(port=PORT):
    """Return a running server, or None when this bridge is already running.

    Readiness only means the process is alive, not BLE or quota availability.
    """
    try:
        server = ExclusiveServer(("127.0.0.1", port), HealthHandler)
    except OSError:
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(f"http://127.0.0.1:{port}/health", timeout=2) as response:
                if json.loads(response.read(4096)).get("service") == SERVICE:
                    return None
        except (OSError, ValueError, urllib.error.URLError):
            pass
        raise RuntimeError(f"Vibe Bridge local port {port} is occupied") from None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
