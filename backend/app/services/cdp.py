import asyncio
import json
import os
import shutil
import signal
import subprocess
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import websockets


def browser_path():
    for name in ["google-chrome", "chromium", "chromium-browser", "microsoft-edge"]:
        if file := shutil.which(name):
            return file
    for var in ["ProgramFiles", "ProgramFiles(x86)", "LocalAppData"]:
        if var in os.environ:
            for rel in [
                "Google/Chrome/Application/chrome.exe",
                "Microsoft/Edge/Application/msedge.exe",
            ]:
                file = Path(os.environ[var]) / rel
                if file.is_file():
                    return str(file)
    return None


async def stop(proc):
    if proc.returncode is not None:
        return
    if os.name == "nt":
        await asyncio.to_thread(
            subprocess.run,
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
            capture_output=True,
        )
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
    try:
        await asyncio.wait_for(proc.wait(), 5)
    except TimeoutError:
        if os.name != "nt":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            proc.kill()
        await proc.wait()


class CDP:
    def __init__(self, ws):
        self.ws = ws
        self.serial = 0

    async def call(self, method, **params):
        self.serial += 1
        await self.ws.send(
            json.dumps({"id": self.serial, "method": method, "params": params})
        )
        async with asyncio.timeout(60):
            while True:
                response = json.loads(await self.ws.recv())
                if response.get("id") == self.serial:
                    if "error" in response:
                        raise RuntimeError(str(response["error"]))
                    return response["result"]

    async def eval(self, expression):
        r = await self.call(
            "Runtime.evaluate",
            expression=expression,
            returnByValue=True,
            awaitPromise=True,
        )
        if "exceptionDetails" in r:
            raise RuntimeError(str(r["exceptionDetails"])[:500])
        return r["result"].get("value")


@asynccontextmanager
async def browser(mode="auto"):
    exe = browser_path()
    if not exe:
        raise RuntimeError("未找到 Chrome、Edge 或 Chromium")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        flags = [
            "--headless=new",
            "--remote-debugging-port=0",
            "--user-data-dir=" + tmp,
            "--disable-dev-shm-usage",
            "--disable-background-networking",
            "--no-first-run",
            "--no-default-browser-check",
            "--window-size=1440,960",
        ]
        if hasattr(os, "getuid") and os.getuid() == 0:
            if not Path("/run/.containerenv").exists():
                raise RuntimeError("请使用普通用户运行 Chrome")
            flags.append("--no-sandbox")
        if mode == "swiftshader" or (
            mode == "auto" and os.name != "nt" and not os.getenv("DISPLAY")
        ):
            flags += [
                "--use-gl=angle",
                "--use-angle=swiftshader-webgl",
                "--enable-unsafe-swiftshader",
            ]
        proc = await asyncio.create_subprocess_exec(
            exe,
            *flags,
            "about:blank",
            stderr=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            start_new_session=os.name != "nt",
        )
        try:
            portfile = Path(tmp) / "DevToolsActivePort"
            async with asyncio.timeout(20):
                while not portfile.exists():
                    if proc.returncode is not None:
                        raise RuntimeError("浏览器启动失败")
                    await asyncio.sleep(0.1)
                port = int(portfile.read_text().splitlines()[0])
                async with httpx.AsyncClient(trust_env=False) as client:
                    targets = (
                        await client.get(f"http://127.0.0.1:{port}/json/list")
                    ).json()
                endpoint = next(
                    t["webSocketDebuggerUrl"] for t in targets if t["type"] == "page"
                )
            async with websockets.connect(
                endpoint, max_size=None, compression=None, close_timeout=2
            ) as ws:
                yield CDP(ws)
        finally:
            await stop(proc)
