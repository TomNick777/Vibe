import json
import urllib.error
import urllib.request

import pytest

from m5vibe.runtime import start_health


def test_health_and_duplicate_instance():
    server = start_health(0)
    port = server.server_address[1]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/health") as response:
            assert json.load(response) == {"service": "vibe-bridge"}
        assert start_health(port) is None
        with pytest.raises(urllib.error.HTTPError) as error:
            opener.open(f"http://127.0.0.1:{port}/other")
        assert error.value.code == 404
    finally:
        server.shutdown()
        server.server_close()
