import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.services import tts
from backend.app.services.audio import normalize
from backend.app.services.timeline_builder import envelope


def tone(n=48000, rate=48000):
    file = io.BytesIO()
    sf.write(file, np.sin(np.arange(n) * 0.05) * 0.1, rate, format="WAV")
    return file.getvalue()


def archive(extra=None, texture="tex.png"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "model/a.model3.json",
            json.dumps({"FileReferences": {"Moc": "a.moc3", "Textures": [texture]}}),
        )
        z.writestr("model/a.moc3", b"MOC3")
        z.writestr("model/tex.png", b"png")
        z.writestr("model/a.exp3.json", '{"Parameters":[]}')
        if extra:
            z.writestr(extra, b"bad")
    return buf.getvalue()


class StudioTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = create_app(self.root)
        self.c = self.enterContext(TestClient(self.app))
        self.c.headers["x-studio-token"] = self.c.get("/api/session").json()["token"]
        self.left = self.add("关关")
        self.right = self.add("婴婴")
        self.pid = "/api/projects/test"
        self.project = (
            self.c.post(
                "/api/projects",
                json={
                    "id": "test",
                    "title": "测试",
                    "cast": {
                        "left": {"character_id": self.left["id"], "x": 0.2},
                        "right": {"character_id": self.right["id"], "x": 0.8},
                    },
                    "lines": [
                        {"id": "l1", "speaker": self.left["id"], "text": "第一句"}
                    ],
                },
            )
            .raise_for_status()
            .json()
        )

    def add(self, name):
        return (
            self.c.post(
                "/api/characters",
                data={"name": name},
                files={"archive": ("m.zip", archive())},
            )
            .raise_for_status()
            .json()
        )

    def test_security(self):
        self.assertEqual(
            self.c.post(
                "/api/demo", headers={"origin": "https://bad.invalid"}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.c.get("/api/session", headers={"host": "bad.invalid"}).status_code, 403
        )
        self.assertEqual(self.c.post("/api/llm/suggest-emotions").status_code, 501)
        self.c.headers.pop("x-studio-token")
        self.assertEqual(self.c.put("/api/settings", json={}).status_code, 403)
        self.assertEqual(self.c.get("/api/llm/status").json()["enabled"], False)

    def test_import_boundaries(self):
        self.assertEqual(self.left["expressions"], ["model/a.exp3.json"])
        for blob in [
            archive("../escape"),
            archive("model/TEX.PNG"),
            archive("c:/file"),
            archive(texture="../../secret"),
            archive(texture="no.png"),
        ]:
            r = self.c.post(
                "/api/characters",
                data={"name": "错误"},
                files={"archive": ("m.zip", blob)},
            )
            self.assertEqual(r.status_code, 400)
        self.assertEqual(len(self.c.get("/api/characters").json()), 2)
        self.assertFalse(list((self.root / "tmp").iterdir()))

    def test_scripts(self):
        r = self.c.post(
            self.pid + "/parse", json={"text": "关关【开心】：词：句\n婴婴: 好"}
        )
        self.assertEqual(len(r.json()["warnings"]), 1)
        self.assertEqual(r.json()["lines"][0]["text"], "词：句")
        self.assertIsNone(r.json()["lines"][1]["emotion"])
        r = self.c.post(self.pid + "/parse", json={"text": "关关：好的\n坏行"})
        self.assertIn("第 2 行", r.json()["detail"])
        self.assertEqual(self.c.get(self.pid + "/text").json()["text"], "关关：第一句")

    def test_version_and_recovery(self):
        self.project["title"] = "修改"
        self.assertEqual(self.c.put(self.pid, json=self.project).json()["revision"], 2)
        self.assertEqual(self.c.put(self.pid, json=self.project).status_code, 409)
        path = self.root / "projects/test/project.json"
        path.write_text('{"schema_version":9}')
        self.assertEqual(self.c.post(self.pid + "/restore").status_code, 409)
        path.write_text("broken")
        self.assertEqual(self.c.post(self.pid + "/restore").json()["title"], "测试")
        self.assertEqual(
            self.c.delete("/api/characters/" + self.left["id"]).status_code, 409
        )

    def test_reference_limits(self):
        url = "/api/characters/" + self.left["id"] + "/voices"

        def send(n, consent=True):
            return self.c.post(
                url,
                data={
                    "name": "默认",
                    "prompt_text": "你好",
                    "consent_confirmed": consent,
                },
                files={"file": ("x.wav", tone(n))},
            )

        self.assertEqual(send(144000, False).status_code, 400)
        for n, status in [(143999, 400), (144000, 200), (480000, 200), (480001, 400)]:
            self.assertEqual(send(n).status_code, status)

    def test_audio_and_timeline(self):
        self.assertEqual(
            sf.info(io.BytesIO(normalize(tone(22050, 22050)))).frames, 48000
        )
        key = self.c.post(
            self.pid + "/audio", files={"file": ("a.wav", tone(1601))}
        ).json()
        self.project["lines"][0].update(**key, audio_source="manual", pause_after_ms=0)
        self.project.update(intro_ms=0, outro_ms=0)
        self.project["stage"]["fps"] = 60
        self.c.put(self.pid, json=self.project).raise_for_status()
        timeline = self.c.post(self.pid + "/build?revision=2").raise_for_status().json()
        self.assertEqual(timeline["total_frames"], 3)
        self.assertEqual(timeline["total_samples"], 1601)
        self.assertEqual(len(envelope(np.ones(1601), 1601, 1600)), 1)
        self.assertEqual(len(envelope(np.ones(1601), 1601, 800)), 2)
        self.assertTrue(
            all(0 <= v <= 1 for v in timeline["segments"][0]["mouth_curve"])
        )

    def test_cache(self):
        url = "/api/characters/" + self.left["id"] + "/voices"
        self.c.post(
            url,
            data={"name": "参考", "prompt_text": "你好", "consent_confirmed": True},
            files={"file": ("x.wav", tone(144000))},
        ).raise_for_status()
        p = self.project
        p["engine_id"] = "gpt_sovits_v5"
        with (
            patch.object(tts.registry, "verified", return_value=(self.root, "a" * 64)),
            patch.object(tts.Worker, "synthesize", return_value=tone()) as mock,
        ):
            for field, value, calls in [
                ("seed", 42, 1),
                ("pause_after_ms", 0, 1),
                ("emotion", "happy", 1),
                ("seed", 49, 2),
                ("text", "改稿", 3),
            ]:
                p["lines"][0][field] = value
                p = self.c.put(self.pid, json=p).raise_for_status().json()
                self.c.post(
                    self.pid + "/synthesize?revision=" + str(p["revision"])
                ).raise_for_status()
                self.assertEqual(mock.call_count, calls)

    def test_http_service(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread

        calls = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                payload = json.loads(
                    self.rfile.read(int(self.headers["Content-Length"]))
                )
                calls.append(payload)
                self.send_response(302 if self.path == "/redirect" else 200)
                if self.path == "/redirect":
                    self.send_header("Location", "/tts")
                self.send_header(
                    "Content-Type",
                    "text/html" if self.path == "/error" else "audio/wav",
                )
                if self.path == "/large":
                    self.send_header("Content-Length", str(33 * 1024**2))
                self.end_headers()
                if self.path != "/large":
                    self.wfile.write(tone(22050, 22050))

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        opts = dict(
            model="demo",
            version="v1",
            endpoint=base + "/tts",
            left_voice="L",
            right_voice="R",
        )
        settings = self.c.get("/api/settings").json()

        def save():
            settings.update(
                self.c.put("/api/settings", json={**settings, "http_api": opts})
                .raise_for_status()
                .json()
            )

        save()
        p = self.project
        p["engine_id"] = "http_api"
        p["lines"].append({"id": "l2", "speaker": self.right["id"], "text": "第二句"})
        p = self.c.put(self.pid, json=p).raise_for_status().json()
        url = self.pid + "/synthesize?revision=2"
        self.assertEqual(self.c.post(url).status_code, 409)
        self.assertEqual(
            self.c.post(url, json={**opts, "version": "v0"}).status_code, 409
        )
        self.assertEqual(calls, [])
        for _ in range(2):
            self.c.post(url, json=opts).raise_for_status()
        self.assertEqual([r["voice"] for r in calls], ["L", "R"])
        self.assertEqual(set(calls[0]), {"voice", "language", "model", "text", "seed"})
        timeline = self.c.post(self.pid + "/build?revision=2").raise_for_status().json()
        self.assertTrue(all(line["ready"] for line in timeline["segments"]))
        self.assertEqual(
            timeline["segments"][0]["end_sample"]
            - timeline["segments"][0]["start_sample"],
            48000,
        )
        for path in ["/error", "/redirect", "/large"]:
            opts["endpoint"] = base + path
            save()
            self.assertEqual(self.c.post(url, json=opts).status_code, 502)
        self.assertEqual(len(calls), 5)
        self.assertEqual(
            len(list(self.root.glob("projects/test/audio_cache/*/meta.json"))), 2
        )

    def test_http_secrets_and_scheme(self):
        for addr in [
            "https://secret:pass@example.org",
            "https://example.org/tts?key=secret",
            "http://example.org/tts",
        ]:
            opts = dict(
                model="demo",
                version="v1",
                endpoint=addr,
                left_voice="L",
                right_voice="R",
            )
            result = self.c.put("/api/settings", json={"http_api": opts})
            self.assertEqual(result.status_code, 422)
            self.assertNotIn("secret", result.text)
        self.assertIsNone(self.c.get("/api/settings").json()["http_api"])

    def test_bad_export_combination(self):
        self.project["stage"]["background"] = "transparent"
        self.assertEqual(self.c.put(self.pid, json=self.project).status_code, 422)


if __name__ == "__main__":
    unittest.main()
