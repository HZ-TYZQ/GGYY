import asyncio
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.services import engine_registry as reg
from backend.app.services import ffmpeg_installer
from backend.app.services import model_download as net
from backend.app.services import tts
from backend.app.services import tts_installer as install
from backend.app.store import ROOT, Store
from backend.tests.test_studio import archive, tone

ENGINE = "voxcpm2"


def fixture(root):
    for path in [
        reg.interpreter(root),
        root / ".venv/pyvenv.cfg",
        root / ".venv/lib/python3.12/site-packages/torch/__init__.py",
        *(root / p for p in reg.required(ENGINE)),
    ]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")
    return root


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ext = fixture(self.base / "external")
        self.enterContext(
            patch.dict(reg.EXTERNAL, {ENGINE: self.ext, "indextts_25": self.base})
        )
        self.enterContext(
            patch.object(reg, "detect_gpus", return_value=[{"total_mib": 8151}])
        )
        app = create_app(self.base / "studio")
        self.store = app.state.store
        self.c = self.enterContext(TestClient(app))
        self.c.headers["x-studio-token"] = self.c.get("/api/session").json()["token"]
        self.url = "/api/models/" + ENGINE

    def row(self):
        return next(
            e for e in self.c.get("/api/models/catalog").json() if e["id"] == ENGINE
        )

    def test_readonly_discovery_and_tampering(self):
        self.assertEqual(self.row()["status"], "discovered")
        self.assertEqual(self.c.post("/api/models/indextts_25/adopt").status_code, 409)
        plan = install.plan(self.store, ENGINE, "cn")
        self.assertEqual(plan["channels"]["torch"], ["cn"])
        self.assertEqual(plan["gpus"][0]["total_mib"], 8151)
        self.assertFalse(self.store.path("settings").exists())
        self.c.post(self.url + "/adopt").raise_for_status()
        self.assertEqual(self.row()["status"], "pending_test")
        self.assertEqual(self.c.post(self.url + "/activate").status_code, 409)
        data = self.c.get("/api/settings").json()
        data["tts"]["engines"][ENGINE]["status"] = "ready"
        self.assertEqual(self.c.put("/api/settings", json=data).status_code, 422)
        self.assertEqual(self.c.post(self.url + "/test", json={}).status_code, 422)
        self.c.delete(self.url).raise_for_status()
        self.assertEqual(self.row()["status"], "discovered")
        self.assertEqual(reg.interpreter(self.ext).read_bytes(), b"fixture")

    def test_test_activate_invalidation(self):
        self.c.post(self.url + "/adopt").raise_for_status()
        c = self.c.post(
            "/api/characters",
            data={"name": "角色"},
            files={"archive": ("x.zip", archive())},
        ).json()
        c = self.c.post(
            "/api/characters/" + c["id"] + "/voices",
            data={"name": "测试", "consent_confirmed": True},
            files={"file": ("tone.wav", tone(144000))},
        ).json()
        sample = {"character_id": c["id"], "voice_id": c["default_voice_id"]}
        with patch.object(tts.Worker, "synthesize", return_value=tone()) as synth:
            for _ in range(2):
                self.c.post(self.url + "/test", json=sample).raise_for_status()
            self.assertEqual(synth.call_count, 2)
        self.assertEqual(self.c.get(self.url + "/sample").content, tone())
        self.assertEqual(self.row()["status"], "ready")
        self.assertTrue(self.row()["default"])
        self.c.post("/api/models/manual/activate").raise_for_status()
        self.assertFalse(self.row()["default"])
        self.c.post(self.url + "/activate").raise_for_status()
        (self.ext / "models/VoxCPM2/config.json").write_bytes(b"changed")
        self.assertEqual(self.row()["status"], "repair_required")
        self.assertEqual(self.c.post(self.url + "/activate").status_code, 409)
        self.c.delete(self.url).raise_for_status()
        self.assertEqual(self.store.read("settings").default_engine, "manual")

    def test_managed_uninstall_checks_owner_and_links(self):
        managed = fixture(install.managed(self.store, ENGINE) / "versions/v1")
        reg.stage(self.store, ENGINE, managed, "managed")
        with reg.exclusive(self.store, ENGINE):
            self.assertEqual(self.c.delete(self.url).status_code, 409)
        self.assertEqual(self.c.delete(self.url).status_code, 409)
        (managed / ".studio-owner").write_text(ENGINE + "/v1")
        link = managed / "outside"
        link.symlink_to(self.ext, target_is_directory=True)
        self.assertEqual(self.c.delete(self.url).status_code, 409)
        link.unlink()
        (managed / ".venv/lib64").symlink_to("lib", target_is_directory=True)
        self.c.delete(self.url).raise_for_status()
        self.assertFalse(managed.exists())
        self.assertTrue(reg.interpreter(self.ext).is_file())

    def test_release_lock_digests(self):
        for engine, spec in reg.ENGINES.items():
            self.assertEqual(engine, spec["engine_id"])
            for variant in spec["variants"]:
                for lock in variant["locks"].values():
                    path = reg.REGISTRY / lock["path"]
                    self.assertTrue(net.matches(path, lock))
                    for line in path.read_text().replace("\\\n", "").splitlines():
                        self.assertIn("==", line)
                        self.assertIn("--hash=sha256:", line)

    def test_indextts_cross_python_variant_and_layouts(self):
        v = reg.variant("indextts_25")
        self.assertIsNotNone(v)
        self.assertEqual(v["python"], "3.11.13")
        suffix, marker = net.probe_marker(reg.manifest("indextts_25"), "torch")
        self.assertEqual(suffix, "/torch/")
        self.assertIn(b"torch-2.8.0+cu128-cp311-cp311", marker)

        managed_root = self.base / "managed_index"
        for path in [
            reg.interpreter(managed_root),
            managed_root / ".venv/pyvenv.cfg",
            managed_root / ".venv/lib/python3.11/site-packages/torch/__init__.py",
            *(managed_root / p for p in reg.required("indextts_25")),
        ]:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture")
        self.assertEqual(reg.missing("indextts_25", managed_root), [])
        fp1 = reg.fingerprint("indextts_25", managed_root)
        (managed_root / "src/indextts/infer_v2_5.py").write_bytes(b"updated")
        self.assertNotEqual(fp1, reg.fingerprint("indextts_25", managed_root))

    def test_bootstrap_and_ffmpeg_manifests_and_install_route(self):
        boot = json.loads((ROOT / "backend/bootstrap_manifest.json").read_bytes())
        lock_path = ROOT / boot["backend_lock"]["path"]
        self.assertTrue(lock_path.is_file())
        self.assertEqual(
            hashlib.sha256(lock_path.read_bytes()).hexdigest(),
            boot["backend_lock"]["sha256"],
        )
        for line in lock_path.read_text().replace("\\\n", "").splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                self.assertIn("==", stripped)
                self.assertIn("--hash=sha256:", stripped)

        with patch.dict("os.environ", {"GGYY_DISABLE_SYSTEM_FFMPEG": "1"}):
            sys_status = self.c.get("/api/system/status").json()
            self.assertFalse(sys_status["ffmpeg"])
            self.assertFalse(sys_status["ffprobe"])

        import gzip

        async def fake_download(http, item, folder, mirror, preferred, progress):
            folder.mkdir(parents=True, exist_ok=True)
            out = folder / item["sha256"]
            with gzip.open(out, "wb") as gz:
                gz.write(b"#!/bin/sh\nexit 0\n")
            return out

        with (
            patch.object(net, "download", fake_download),
            patch.object(ffmpeg_installer, "verify_binaries", return_value=(True, [])),
        ):
            res = self.c.post("/api/models/ffmpeg/install", json={"mirror": "cn"})
            self.assertEqual(res.status_code, 200, res.text)
            self.assertTrue(res.json()["ffmpeg"])
            self.assertTrue(res.json()["ffprobe"])
            self.assertTrue((self.store.base / "bin" / ffmpeg_installer.exe_name("ffmpeg")).is_file())
            self.assertTrue((self.store.base / "bin" / "FFMPEG-LICENSE.txt").is_file())

    def test_release_builder_allowlist_and_no_secrets(self):
        import tarfile
        import zipfile
        from scripts import build_release

        out = self.base / "release"
        manifest = build_release.build_all(out, "v1.0.0")
        self.assertEqual(len(manifest["packages"]), 2)
        self.assertTrue((out / "SHA256SUMS.txt").is_file())

        win_zip = out / "GGYY-Live2D-Studio-v1.0.0-windows-x64.zip"
        lin_tgz = out / "GGYY-Live2D-Studio-v1.0.0-linux-x64.tar.gz"
        with zipfile.ZipFile(win_zip) as zf:
            names = zf.namelist()
            self.assertTrue(any(n.endswith("/start.bat") for n in names))
            self.assertTrue(any(n.endswith("/frontend/dist/index.html") for n in names))
            self.assertTrue(any(n.endswith("/frontend/dist/render-stage.html") for n in names))
            self.assertTrue(any(n.endswith("/frontend/dist/slot.html") for n in names))
            self.assertTrue(any(n.endswith("/frontend/dist/live2dcubismcore.min.js") for n in names))
            self.assertTrue(any(n.endswith("/docs/DELIVERY_GUIDE.md") for n in names))
            self.assertFalse(any("DEEPSEEK_API_KEY" in n or "/Legacy/" in n or "/model/" in n for n in names))
            self.assertFalse(any(n.endswith(".wav") or n.endswith(".mp4") or n.endswith(".moc3") for n in names))
        with tarfile.open(lin_tgz, "r:gz") as tf:
            members = {m.name: m for m in tf.getmembers()}
            start_entry = next(m for k, m in members.items() if k.endswith("/start.sh"))
            self.assertEqual(start_entry.mode & 0o755, 0o755)


class Tasks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.folder)
        self.api = install.Installer(self.store)
        self.cli = install.Installer(self.store)
        self.enterContext(
            patch.object(reg, "variant", return_value={"python": "3.12.3"})
        )
        self.enterContext(patch.object(install.shutil, "which", return_value="/uv"))

    async def test_cancel_from_second_client(self):
        async def prepare(store, job, proxy, report):
            report("下载")
            await asyncio.sleep(30)

        with patch.object(install, "prepare", prepare):
            key = self.api.start(ENGINE, proxy="http://secret:pwd@localhost")["job_id"]
            self.assertEqual(self.cli.start(ENGINE)["job_id"], key)
            self.assertNotIn("secret", self.cli.path(key).read_text())
            cancelling = self.cli.cancel(key)
            await asyncio.wait_for(self.api.tasks[key], 2)
            self.assertEqual(self.cli.current(key)["state"], "cancelled")
            self.assertGreater(
                self.cli.current(key)["event_id"], cancelling["event_id"]
            )
            with self.assertRaises(HTTPException):
                self.api.start(ENGINE, resume=key)
            self.assertFalse(self.store.path("settings").exists())

    async def test_resume_keeps_verified_version_until_test(self):
        old = reg.stage(self.store, ENGINE, fixture(self.folder / "ext"), "external")
        reg.publish(self.store, old, reg.fingerprint(ENGINE, Path(old.root_path)))
        with patch.object(install, "prepare", side_effect=net.Paused("连接中断")):
            key = self.api.start(ENGINE)["job_id"]
            await self.api.tasks[key]
        self.assertEqual(self.cli.current(key)["state"], "paused")
        new = fixture(self.folder / "candidate")
        with patch.object(install, "prepare", return_value=new):
            self.cli.start(ENGINE, resume=key)
            await self.cli.tasks[key]
        self.assertEqual(self.api.current(key)["state"], "succeeded")
        self.assertEqual(reg.verified(self.store, ENGINE)[0], Path(old.root_path))
        self.assertEqual(
            self.store.read("settings").tts.pending[ENGINE].root_path, str(new)
        )

    async def test_restart(self):
        self.api.save(dict(job_id="test", engine_id=ENGINE, state="running"))
        self.assertEqual(self.cli.current("test")["state"], "paused")

    async def transfer(self, fn, mode="auto", partial=False):
        item = dict(
            size=6,
            sha256=hashlib.sha256(b"abcdef").hexdigest(),
            urls={"cn": "https://cn.invalid/f", "global": "https://global.invalid/f"},
        )
        if partial:
            (self.folder / (item["sha256"] + ".part")).write_bytes(b"abc")
            (self.folder / (item["sha256"] + ".json")).write_text(
                json.dumps(dict(source="cn", etag='"v1"'))
            )
        async with httpx.AsyncClient(transport=httpx.MockTransport(fn)) as http:
            return await net.download(
                http, item, self.folder, mode, None, lambda n, size: None
            )

    async def test_resume_range(self):
        def get(req):
            self.assertEqual(req.headers["Range"], "bytes=3-")
            self.assertEqual(req.headers["If-Range"], '"v1"')
            return httpx.Response(
                206,
                headers={"ETag": '"v1"', "Content-Range": "bytes 3-5/6"},
                content=b"def",
            )

        self.assertEqual(
            (await self.transfer(get, partial=True)).read_bytes(), b"abcdef"
        )

    async def test_changed_validator_restarts(self):
        calls = []

        def get(req):
            calls.append(req.headers.get("range"))
            if len(calls) == 1:
                return httpx.Response(
                    206,
                    headers={"ETag": '"v2"', "Content-Range": "bytes 3-5/6"},
                    content=b"def",
                )
            return httpx.Response(200, content=b"abcdef")

        await self.transfer(get, "cn", True)
        self.assertEqual(calls, ["bytes=3-", None])

    async def test_bad_hash_and_forced_source(self):
        calls = []

        def get(req):
            calls.append(req.url.host)
            return httpx.Response(
                200, content=b"broken" if req.url.host == "cn.invalid" else b"abcdef"
            )

        with self.assertRaises(net.Paused):
            await self.transfer(get, "cn")
        self.assertEqual(set(calls), {"cn.invalid"})
        self.assertTrue(list(self.folder.glob("*.bad")))
        self.assertEqual((await self.transfer(get)).read_bytes(), b"abcdef")

    async def test_space(self):
        with patch.object(net.shutil, "disk_usage") as usage:
            usage.return_value.free = 0
            with self.assertRaises(net.Paused):
                await self.transfer(lambda req: httpx.Response(200, content=b"abcdef"))
        self.assertFalse(list(self.folder.glob("*.part")))
