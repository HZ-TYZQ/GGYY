import asyncio
import json
import os
import tempfile
import unicodedata
from pathlib import Path

from fastapi import HTTPException

from ..store import ROOT, atomic, require, uid
from .audio import normalize, sha
from .cdp import stop

ENGINES = {
    "gpt_sovits_v5": (
        "GPT-SoVITS V5 Turbo",
        Path(os.getenv("GGYY_SOVITS_DIR", "/root/workspace/gpt-sovits-v5")),
        "src/GPT_SoVITS/pretrained_models/gsv-v5-pretrained/s2Gv5turbo.pth",
    ),
    "voxcpm2": (
        "VoxCPM2",
        Path(os.getenv("GGYY_VOXCPM_DIR", "/root/workspace/voxcpm2")),
        "models/VoxCPM2/config.json",
    ),
    "indextts_25": ("IndexTTS 2.5", ROOT / "index-tts", "checkpoints/config.yaml"),
}


def interpreter(root):
    return root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def fingerprint(engine):
    _, root, _ = ENGINES[engine]
    resources = root / ("src/GPT_SoVITS" if engine == "gpt_sovits_v5" else "models")
    version = []
    for f in sorted(resources.rglob("*")):
        if f.suffix in {".pth", ".bin", ".safetensors", ".ckpt", ".py", ".onnx"}:
            info = f.stat()
            version.append((str(f.relative_to(root)), info.st_size, info.st_mtime_ns))
    return sha(json.dumps(version).encode())


def key_for(line, engine, voice, fp):
    spec = {
        "adapter": 1,
        "normalization": 1,
        "engine": engine,
        "version": fp,
        "text": line.text,
        "language": line.text_lang,
        "reference": voice.reference_sha256,
        "prompt": voice.prompt_text,
        "prompt_lang": voice.prompt_lang,
        "voice_emotion": line.voice_emotion,
        "seed": line.seed,
        "inference": line.inference,
    }
    encoded = json.dumps(
        spec, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    return sha(unicodedata.normalize("NFC", encoded).encode())


def resolve(store, p, line, fp):
    c = store.read("characters", line.speaker)
    voice = c.voices.get(line.voice_preset or c.default_voice_id)
    require(voice and voice.consent.confirmed, f"{c.name} 缺少已授权的参考音色", 422)
    require(
        p.engine_id != "gpt_sovits_v5" or voice.prompt_text,
        "请输入参考音频对应的台词",
        422,
    )
    require(
        line.text and not line.voice_emotion and not line.inference,
        "请填写台词并使用支持的推理参数",
        422,
    )
    ref = (
        store.path("characters", c.id).parent
        / "voices"
        / (voice.reference_sha256 + ".wav")
    )
    require(
        ref.is_file() and sha(ref.read_bytes()) == voice.reference_sha256,
        "参考音频丢失或已更改",
        422,
    )
    key = key_for(line, p.engine_id, voice, fp)
    output = store.path("projects", p.id).parent / "audio_cache" / key
    args = {
        "text": line.text,
        "text_lang": line.text_lang,
        "seed": line.seed,
        "prompt_text": voice.prompt_text,
        "prompt_lang": voice.prompt_lang,
        "reference": str(ref),
    }
    return output, args


def valid(path):
    try:
        meta = json.loads((path / "meta.json").read_text())
        return sha((path / "audio.wav").read_bytes()) == meta["sha256"]
    except (OSError, ValueError, KeyError, TypeError):
        return False


class Worker:
    def __init__(self, store):
        self.store = store
        self.process = None
        self.name = None
        self.version = None

    async def unload(self):
        if self.process:
            await stop(self.process)
            self.process = None
            self.name = None

    async def receive(self, timeout):
        raw = await asyncio.wait_for(self.process.stdout.readline(), timeout)
        if not raw:
            raise EOFError()
        result = json.loads(raw)
        if result.get("v") != 1:
            raise ValueError()
        return result

    async def start(self, engine, fp):
        if (
            self.name == engine
            and self.version == fp
            and self.process.returncode is None
        ):
            return
        await self.unload()
        _, root, artifact = ENGINES[engine]
        require(
            interpreter(root).exists() and (root / artifact).is_file(),
            "引擎不完整，请检查模型中心",
            409,
        )
        work = self.store.base / "tmp" / engine
        work.mkdir(exist_ok=True)
        env = dict(
            os.environ,
            PYTHONUTF8="1",
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONIOENCODING="utf-8",
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
        )
        self.process = await asyncio.create_subprocess_exec(
            str(interpreter(root)),
            str(Path(__file__).parents[1] / "workers/local_tts.py"),
            engine,
            str(root.resolve()),
            str(work),
            cwd=work,
            env=env,
            start_new_session=os.name != "nt",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        ready = await self.receive(180)
        if not ready.get("ready"):
            await self.unload()
            raise HTTPException(
                503, "引擎启动失败，检查 CUDA、依赖与权重：" + ready.get("error", "")
            )
        self.name = engine
        self.version = fp

    async def synthesize(self, engine, fp, args):
        for attempt in range(2):
            try:
                await self.start(engine, fp)
                with tempfile.TemporaryDirectory(dir=self.store.base / "tmp") as folder:
                    output = Path(folder) / "raw.wav"
                    request = {
                        "v": 1,
                        "op": "synthesize",
                        "request_id": uid(),
                        "args": {**args, "output": str(output)},
                    }
                    self.process.stdin.write((json.dumps(request) + "\n").encode())
                    await self.process.stdin.drain()
                    result = await self.receive(120)
                    if result.get("request_id") != request["request_id"]:
                        raise ValueError()
                    require(
                        result.get("ok"),
                        "推理失败：" + result.get("error", "请检查输入"),
                        422,
                    )
                    return normalize(output.read_bytes())
            except (EOFError, OSError, ValueError, TimeoutError):
                await self.unload()
                if attempt:
                    raise HTTPException(503, "引擎无响应，请检查本地运行环境")
            except asyncio.CancelledError:
                await self.unload()
                raise


def register(app, store, lock):
    worker = Worker(store)

    @app.get("/api/models/catalog")
    def catalog():
        result = []
        for id, (title, root, file) in ENGINES.items():
            running = worker.name == id
            status = (
                "已载入"
                if running
                else "已发现 · 待试音"
                if (root / file).is_file() and interpreter(root).exists()
                else "环境不完整"
                if root.exists()
                else "未安装"
            )
            result.append(
                {"id": id, "title": title, "status": status, "running": running}
            )
        return result

    @app.post("/api/models/{id}/unload")
    async def unload(id: str):
        async with lock:
            if id == worker.name:
                await worker.unload()
        return {"ok": True}

    @app.post("/api/projects/{id}/synthesize")
    async def synthesize(id: str, revision: int):
        async with lock:
            p = store.read("projects", id)
            require(p.revision == revision, "工程已更新", 409)
            require(
                p.engine_id in {"gpt_sovits_v5", "voxcpm2"},
                "请先在配音设置中选择本地引擎",
                422,
            )
            fp = await asyncio.to_thread(fingerprint, p.engine_id)
            for line in p.lines:
                if line.audio_source == "manual":
                    continue
                dest, args = resolve(store, p, line, fp)
                if valid(dest):
                    continue
                audio = await worker.synthesize(p.engine_id, fp, args)
                atomic(dest / "audio.wav", audio)
                atomic(
                    dest / "meta.json",
                    json.dumps(
                        {
                            "schema_version": 1,
                            "sha256": sha(audio),
                            "fingerprint": fp,
                            "sample_rate": 48000,
                            "channels": 1,
                        }
                    ).encode(),
                )
            current = store.read("projects", id)
            require(
                current.revision == p.revision,
                "合成期间工程已更新，旧结果仅保存在缓存",
                409,
            )
            return current

    return worker
