"""Regression tests for the packaged launchers, platform locks and portable tools."""

import asyncio
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app import instance
from backend.app.main import create_app
from backend.app.services import engine_registry as reg
from backend.app.services import ffmpeg_installer as ff
from backend.app.services import model_download as net
from backend.app.store import ROOT, Store
from scripts import build_release


class PlatformTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_local_identity_uses_both_directories(self):
        data = self.folder / "数据 目录"
        with TestClient(create_app(data)) as client:
            body = client.get("/api/system/health").json()
        self.assertEqual(body["instance"], instance.instance_id(data))

        class Health(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Health) as server:
            port = server.server_port
            thread = threading.Thread(target=server.serve_forever, args=(0.02,))
            thread.start()
            try:
                self.assertEqual(instance.check_port(port, data), "studio")
                self.assertEqual(instance.check_port(port, self.folder), "occupied")
                with patch.object(instance, "ROOT", self.folder):
                    self.assertEqual(instance.check_port(port, data), "occupied")
                body.pop("instance")
                self.assertEqual(instance.check_port(port, data), "occupied")
            finally:
                server.shutdown()
                thread.join()
        with patch.object(
            instance.socket, "create_connection", side_effect=TimeoutError
        ):
            self.assertEqual(instance.check_port(port, data), "free")

    def test_release_launchers_are_self_contained(self):
        for script in ("start.sh", "scripts/bootstrap.sh", "scripts/install_tts.sh"):
            text = (ROOT / script).read_text(encoding="utf-8")
            self.assertNotIn("podman", text)
            self.assertNotIn("/root/workspace", text)
        ps = (ROOT / "scripts/bootstrap.ps1").read_bytes()
        self.assertTrue(ps.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"-NoProxy", ps)
        self.assertIn(b"instance.py", ps)
        for target in build_release.TARGETS:
            self.assertIn(
                "backend/app/instance.py", build_release.collect_allowlist(target)
            )

    def test_target_selection_and_wheel_markers(self):
        for platform, machine, tag in (
            ("linux", "x86_64", b"manylinux_2_28_x86_64.whl"),
            ("win32", "AMD64", b"win_amd64.whl"),
        ):
            with (
                patch.object(reg.sys, "platform", platform),
                patch.object(reg.platform, "machine", return_value=machine),
            ):
                self.assertEqual(ff.variant()["platform"], platform)
                for engine, spec in reg.ENGINES.items():
                    v = reg.variant(engine)
                    self.assertEqual(v["platform"], platform)
                    for channel in ("torch", "pypi"):
                        self.assertTrue(
                            net.probe_marker(spec, channel)[1].endswith(tag)
                        )
                    if platform == "win32":
                        pins = (reg.REGISTRY / v["locks"]["pypi"]["path"]).read_text()
                        self.assertNotRegex(
                            pins, r"(?m)^(nvidia-|triton==|pynini==|uvloop==)"
                        )
                        if engine == "indextts_25":
                            self.assertIn("wetext==", pins)
                            self.assertNotIn("wetextprocessing==", pins)

    def test_release_rejects_missing_or_reused_platform_locks(self):
        spec = reg.manifest("voxcpm2")
        linux = next(v for v in spec["variants"] if v["platform"] == "linux")
        for variants in ([linux], [linux, dict(linux, platform="win32")]):
            with self.assertRaises(RuntimeError):
                build_release.validate_targets("voxcpm2", {"variants": variants})

    def test_probe_tries_second_index_and_rejects_wrong_wheel(self):
        spec = reg.manifest("indextts_25")
        marker = net.probe_marker(spec, "pypi")[1]
        wrong = b"torch-2.8.0%2Bcu128-cp311-cp311-macosx_11_0_arm64.whl"

        def reply(request):
            if request.url.host == "mirrors.aliyun.com":
                return httpx.Response(200, content=marker)
            return httpx.Response(200, content=wrong)

        with patch.object(
            net,
            "client",
            return_value=httpx.AsyncClient(transport=httpx.MockTransport(reply)),
        ):
            result = asyncio.run(net.probe(spec, "cn", for_install=True))
        self.assertNotIn("torch", result)
        chosen = result["pypi"]
        self.assertEqual(chosen, ["mirrors.aliyun.com"])
        choices = net.candidates(net.INDEXES["pypi"], "cn", chosen)
        self.assertIn("aliyun", choices[0][1])
        self.assertEqual([k for k, _ in choices], ["cn", "cn"])

    def test_redirected_tool_parent_is_rejected_before_download(self):
        dest = self.folder / "link"
        external = self.folder / "external"
        external.mkdir()
        try:
            dest.symlink_to(external, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        with self.assertRaises(HTTPException) as error:
            asyncio.run(ff.install(Store(self.folder / "data"), target=dest / "bin"))
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(list(external.iterdir()), [])

    def test_failed_tool_replacement_restores_all_previous_files(self):
        dest = self.folder
        stage = dest / "staging"
        stage.mkdir()
        files = ff.variant()["files"]
        for item in files:
            (dest / item["target"]).write_bytes(b"old")
            (stage / item["target"]).write_bytes(b"new")
        replace = os.replace

        def fail_second(src, target):
            if src == stage / files[1]["target"]:
                raise PermissionError("file in use")
            replace(src, target)

        with (
            patch.object(ff.os, "replace", fail_second),
            self.assertRaises(PermissionError),
        ):
            ff._publish(stage, dest, files)
        for item in files:
            self.assertEqual((dest / item["target"]).read_bytes(), b"old")

    def test_per_format_cache_invalidates_on_replacement(self):
        for tool in ("ffmpeg", "ffprobe"):
            (self.folder / ff.exe_name(tool)).write_bytes(b"fixture")
        with (
            patch.dict(os.environ, GGYY_BIN_DIR=str(self.folder)),
            patch.object(
                ff, "_check_format", side_effect=lambda *args: args[-1] == "mp4"
            ) as check,
        ):
            self.assertEqual(ff.status()["ffmpeg_missing"], ["webm", "mov"])
            self.assertTrue(ff.status()["ffmpeg"])
            self.assertEqual(check.call_count, 3)
            (self.folder / ff.exe_name("ffmpeg")).write_bytes(b"updated version")
            ff.status()
            self.assertEqual(check.call_count, 6)
