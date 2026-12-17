"""Shared launcher probe. Keep this file runnable with the Python standard library."""

import hashlib
import http.client
import json
import os
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def instance_id(data):
    paths = (os.path.normcase(str(p.resolve())) for p in (ROOT, Path(data)))
    return hashlib.sha256("\0".join(paths).encode("utf-8")).hexdigest()


def can_listen(address):
    # Windows may time out before it reports WSAECONNREFUSED on an idle port.
    # Check whether we can listen, without reusing any existing listener.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if os.name == "nt":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            # Match uvicorn's reuse of recently closed connections on Unix.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(address)
            probe.listen(1)
        except OSError:
            return False
        return True


def check_port(port, data, *, starting=False):
    address = ("127.0.0.1", port)
    if not starting and can_listen(address):
        return "free"
    # Connect directly to loopback. Never use a proxy or follow redirects.
    try:
        sock = socket.create_connection(address, timeout=1.5)
    except OSError:
        return "occupied"
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)
    conn.sock = sock
    try:
        conn.request("GET", "/api/system/health")
        response = conn.getresponse()
        if response.status == 200:
            body = json.loads(response.read(4096))
            if (
                isinstance(body, dict)
                and body.get("service") == "ggyy-studio"
                and body.get("ready") is True
                and body.get("instance") == instance_id(data)
            ):
                return "studio"
    except (ValueError, OSError, http.client.HTTPException):
        pass
    finally:
        conn.close()
    return "occupied"


if __name__ == "__main__":
    print(
        check_port(
            int(sys.argv[1]),
            os.getenv("GGYY_DATA_DIR") or ROOT / "data",
            starting="--starting" in sys.argv[2:],
        )
    )
