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


def check_port(port, data):
    # Connect directly to loopback. Never use a proxy or follow redirects.
    try:
        sock = socket.create_connection(("127.0.0.1", port), timeout=1.5)
    except ConnectionRefusedError:
        return "free"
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
    print(check_port(int(sys.argv[1]), os.getenv("GGYY_DATA_DIR") or ROOT / "data"))
