import asyncio
import io
import json
import os
import tempfile
import unicodedata
from pathlib import Path

import soundfile as sf
from fastapi import HTTPException

from ..schemas import HTTPService
from ..store import atomic, require, uid
from . import engine_registry as registry
from . import http_api
from .audio import normalize, sha
from .cdp import stop


def key_for(line, engine, voice, fp):
    spec = {
        "adapter": 2,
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


def reference(store, engine, speaker, preset):
    c = store.read("characters", speaker)
    voice = c.voices.get(preset or c.default_voice_id)
    require(voice and voice.consent.confirmed, f"{c.name} 缺少已授权的参考音色", 422)
    require(
        engine != "gpt_sovits_v5" or voice.prompt_text,
        "请输入参考音频对应的台词",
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
    return voice, dict(
        prompt_text=voice.prompt_text, prompt_lang=voice.prompt_lang, reference=str(ref)
    )


def resolve(store, p, line, fp):
    if p.engine_id == "http_api":
        return http_api.resolve(store, p, line, fp)
    voice, options = reference(store, p.engine_id, line.speaker, line.voice_preset)
    require(
        line.text and not line.voice_emotion and not line.inference,
        "请填写台词并使用支持的推理参数",
        422,
    )
    key = key_for(line, p.engine_id, voice, fp)
    output = store.path("projects", p.id).parent / "audio_cache" / key
    args = {
        "text": line.text,
        "text_lang": line.text_lang,
        "seed": line.seed,
        **options,
    }
    return output, args


def valid(path):
    try:
        meta = json.loads((path / "meta.json").read_text())
        data = (path / "audio.wav").read_bytes()
        info = sf.info(io.BytesIO(data))
        return (
            sha(data) == meta["sha256"]
            and info.samplerate == 48000
            and info.channels == 1
            and info.subtype == "PCM_16"
            and info.frames == meta["samples"] > 0
        )
    except (OSError, ValueError, KeyError, TypeError, sf.LibsndfileError):
        return False


class Worker:
    def __init__(self, store):
        self.store = store
        self.process = None
        self.name = None
        self.version = None
        self.workspace = None

    async def unload(self):
        if self.process:
            if self.process.stdin:
                self.process.stdin.close()
            await stop(self.process)
            if self.workspace:
                self.workspace.cleanup()
                self.workspace = None
            self.process = None
            self.name = None

    async def receive(self, timeout):
        raw = await asyncio.wait_for(self.process.stdout.readline(), timeout)
        if not raw:
            raise EOFError()
        result = json.loads(raw)
        if not isinstance(result, dict) or result.get("v") != 1:
            raise ValueError()
        return result

    async def start(self, engine, fp, root):
        if (
            self.name == engine
            and self.version == (root, fp)
            and self.process.returncode is None
        ):
            return
        await self.unload()
        self.workspace = tempfile.TemporaryDirectory(
            dir=self.store.base / "tmp", prefix=engine + "-"
        )
        work = Path(self.workspace.name)
        env = dict(
            os.environ,
            PYTHONUTF8="1",
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONIOENCODING="utf-8",
            HF_HUB_OFFLINE="1",
            HF_HOME=str(work / "hf"),
            NUMBA_CACHE_DIR=str(work / "numba"),
            TORCH_HOME=str(work / "torch"),
            TRANSFORMERS_OFFLINE="1",
        )
        self.process = await asyncio.create_subprocess_exec(
            str(registry.interpreter(root)),
            str(Path(__file__).parents[1] / "workers/local_tts.py"),
            engine,
            str(root.resolve()),
            str(work),
            fp,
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
        if (
            ready.get("fingerprint") != fp
            or ready.get("engine") != engine
            or "synthesize" not in ready.get("capabilities", [])
        ):
            raise ValueError()
        self.name = engine
        self.version = (root, fp)

    async def synthesize(self, engine, fp, args, root):
        for attempt in range(2):
            try:
                await self.start(engine, fp, root)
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
            except (HTTPException, asyncio.CancelledError):
                await self.unload()
                raise


async def verify(store, worker, engine, speaker, preset):
    settings = store.read("settings")
    record = settings.tts.pending.get(engine) or settings.tts.engines.get(engine)
    require(record, "请先关联或安装引擎", 409)
    root = Path(record.root_path)
    require(not registry.missing(engine, root), "请先补齐引擎缺件", 409)
    _, opts = reference(store, engine, speaker, preset)
    fp = registry.fingerprint(engine, root)
    await worker.unload()
    audio = await worker.synthesize(
        engine,
        fp,
        dict(
            text=registry.manifest(engine)["smoke_test"]["text"],
            text_lang="all_zh",
            seed=42,
            **opts,
        ),
        root,
    )
    require(
        fp == registry.fingerprint(engine, root), "测试期间环境已变化，请重新验证", 409
    )
    atomic(store.base / "tmp" / f"{engine}-sample.wav", audio)
    registry.publish(store, record, fp)


def register(app, store, lock):
    worker = Worker(store)

    @app.post("/api/projects/{id}/synthesize")
    async def synthesize(
        id: str, revision: int, confirmed_service: HTTPService | None = None
    ):
        async with lock:
            p = store.read("projects", id)
            require(p.revision == revision, "工程已更新", 409)
            if p.engine_id == "http_api":
                config = store.read("settings").http_api
                fp = http_api.fingerprint(config)
                require(
                    confirmed_service == config, "请确认外部配音服务和发送内容", 409
                )
                return await batch(p, None, fp, config)
            require(
                p.engine_id in registry.ENGINES, "请先在配音设置中选择本地引擎", 422
            )
            with registry.exclusive(store, p.engine_id):
                root, fp = await asyncio.to_thread(
                    registry.verified, store, p.engine_id
                )
                return await batch(p, root, fp)

    async def batch(p, root, fp, service=None):
        id = p.id
        for line in p.lines:
            if line.audio_source == "manual":
                continue
            dest, args = resolve(store, p, line, fp)
            if valid(dest):
                continue
            if service:
                require(
                    store.read("projects", p.id).revision == p.revision,
                    "工程已更新，停止发送",
                    409,
                )
                audio = await http_api.synthesize(service.endpoint, args)
            else:
                audio = await worker.synthesize(p.engine_id, fp, args, root)
            atomic(dest / "audio.wav", audio)
            atomic(
                dest / "meta.json",
                json.dumps(
                    {
                        "schema_version": 1,
                        "sha256": sha(audio),
                        "fingerprint": fp,
                        "samples": sf.info(io.BytesIO(audio)).frames,
                        "created_at": registry.now(),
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
