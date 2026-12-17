"""Forward a loopback-only TCP listener to the container via a shared Unix socket."""

import os
import selectors
import socket
import socketserver
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PORT = int(os.getenv("GGYY_PORT", "8765"))
CONTAINER = "/root/Projects/GGYY_LLMLive2D"
SOCKET = f"studio-{PORT}.sock"


class Bridge(socketserver.BaseRequestHandler):
    def handle(self):
        with (
            socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as backend,
            selectors.DefaultSelector() as sel,
        ):
            try:
                backend.connect(str(ROOT / "data" / SOCKET))
                sel.register(self.request, selectors.EVENT_READ, backend)
                sel.register(backend, selectors.EVENT_READ, self.request)
                while True:
                    for key, _ in sel.select():
                        data = key.fileobj.recv(65536)
                        if not data:
                            return
                        key.data.sendall(data)
            except OSError:
                return


class LocalServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    with LocalServer(("127.0.0.1", PORT), Bridge) as server:
        env = ["-e", f"GGYY_PORT={PORT}"]
        for name in (
            "GGYY_SOVITS_DIR",
            "GGYY_VOXCPM_DIR",
            "GGYY_INDEXTTS_DIR",
            "GGYY_DATA_DIR",
        ):
            if name in os.environ:
                env += ["-e", name]
        cmd = [
            "podman",
            "exec",
            "-i",
            "-w",
            CONTAINER,
            *env,
            "for-agents",
            "/root/workspace/gpt-sovits-v5/.venv/bin/python",
            "scripts/podman_studio.py",
            "serve",
        ]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
            server.timeout = 0.5
            print(f"GGYY Studio · http://127.0.0.1:{PORT}", flush=True)
            try:
                while proc.poll() is None:
                    server.handle_request()
                return proc.returncode
            except KeyboardInterrupt:
                return 0
            finally:
                proc.stdin.close()


def serve():
    import threading

    import uvicorn

    sys.path.insert(0, str(ROOT))
    path = ROOT / "data" / SOCKET
    path.parent.mkdir(exist_ok=True)
    with (
        socket.socket() as local,
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as ipc,
    ):
        local.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        local.bind(("127.0.0.1", PORT))
        if path.is_socket():
            path.unlink()
        ipc.bind(str(path))
        path.chmod(0o600)
        config = uvicorn.Config("backend.app.main:app", access_log=False)
        server = uvicorn.Server(config)

        def monitor():
            sys.stdin.read()
            server.should_exit = True

        threading.Thread(target=monitor, daemon=True).start()
        try:
            server.run(sockets=[local, ipc])
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["serve"]:
        serve()
    else:
        sys.exit(main())
