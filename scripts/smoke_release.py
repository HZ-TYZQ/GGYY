"""Exercise the native release launcher from a clean directory on each OS."""

import hashlib
import http.client
import json
import os
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path


def check(port):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET", "/api/system/health")
        resp = conn.getresponse()
        if resp.status != 200:
            raise RuntimeError(f"Health check returned HTTP {resp.status}")
        body = json.loads(resp.read())
        return body["service"] == "ggyy-studio" and body["ready"] and body["instance"]
    finally:
        conn.close()


def smoke(packages, folder):
    windows = sys.platform == "win32"
    target = "windows-x64" if windows else "linux-x64"
    manifest = json.loads((packages / "release_manifest.json").read_bytes())
    (item,) = (p for p in manifest["packages"] if p["target"] == target)
    archive = packages / item["filename"]
    if hashlib.sha256(archive.read_bytes()).hexdigest() != item["sha256"]:
        raise RuntimeError("Package checksum mismatch")
    if windows:
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(folder)
        command = ["cmd.exe", "/d", "/c", "start.bat"]
    else:
        with tarfile.open(archive) as tf:
            tf.extractall(folder, filter="data")
        command = ["./start.sh"]
    (root,) = folder.iterdir()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith("GGYY_")}
    env.update(GGYY_PORT=str(port), GGYY_NO_BROWSER="1", GGYY_MIRROR="global")
    options = dict(cwd=root, env=env, stdin=subprocess.DEVNULL)
    proc = subprocess.Popen(command, **options)
    try:
        deadline = time.monotonic() + 480
        while proc.poll() is None and time.monotonic() < deadline:
            try:
                identity = check(port)
                if identity:
                    break
            except OSError:
                pass
            time.sleep(1)
        else:
            raise RuntimeError(f"Launcher did not become ready (exit {proc.poll()})")
        subprocess.run(command, check=True, timeout=45, **options)
        if proc.poll() is not None or check(port) != identity:
            raise RuntimeError("The second launch did not reuse the running instance")
        print(f"{target} startup and reuse passed")
    finally:
        if proc.poll() is None:
            if windows:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)])
            else:
                proc.terminate()
        proc.wait(timeout=20)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="GGYY 演播 ") as tmp:
        smoke(Path(sys.argv[1]), Path(tmp))
