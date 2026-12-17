"""Release manifests are read-only. Discovery never invokes a candidate interpreter."""

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from fastapi import HTTPException
from filelock import FileLock, Timeout

from ..schemas import Registration
from ..store import ROOT, require

REGISTRY = ROOT / "backend/engine_registry"
EXTERNAL = {
    "gpt_sovits_v5": Path(
        os.getenv("GGYY_SOVITS_DIR", "/root/workspace/gpt-sovits-v5")
    ),
    "voxcpm2": Path(os.getenv("GGYY_VOXCPM_DIR", "/root/workspace/voxcpm2")),
    "indextts_25": Path(os.getenv("GGYY_INDEXTTS_DIR", ROOT / "index-tts")),
}
ENGINES = {key: json.loads((REGISTRY / f"{key}.json").read_bytes()) for key in EXTERNAL}
GIB = 1024**3


def now():
    return datetime.now(UTC).isoformat()


def manifest(engine):
    require(engine in ENGINES, "未知引擎", 404)
    return ENGINES[engine]


def arch():
    value = platform.machine().lower()
    return "x86_64" if value in {"amd64", "x86_64"} else value


def variant(engine):
    return next(
        (
            v
            for v in manifest(engine)["variants"]
            if v["platform"] == sys.platform and v["arch"] == arch()
        ),
        None,
    )


def interpreter(root):
    return root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def index_entry(root):
    for candidate in ("src/indextts/infer_v2_5.py", "indextts/infer_v2_5.py"):
        if (root / candidate).is_file() and (root / candidate).stat().st_size:
            return candidate
    return "indextts/infer_v2_5.py"


def required(engine, root=None):
    spec = manifest(engine)
    yield from spec.get("required", [])
    if engine == "gpt_sovits_v5":
        yield "src/GPT_SoVITS/TTS_infer_pack/TTS.py"
    elif engine == "indextts_25":
        yield index_entry(root) if root else "src/indextts/infer_v2_5.py"
    for artifact in spec["artifacts"]:
        if "members" in artifact:
            for item in artifact["members"]:
                yield artifact["path"] + "/" + item["path"]
        else:
            yield artifact["path"]


def missing(engine, root):
    files = [
        interpreter(root).relative_to(root).as_posix(),
        ".venv/pyvenv.cfg",
        *required(engine, root),
    ]
    lib = root / ".venv"
    missing_torch = not (
        (lib / "Lib/site-packages/torch/__init__.py").exists()
        or any((lib / "lib").glob("python*/site-packages/torch/__init__.py"))
    )
    return [
        f for f in files if not (root / f).is_file() or not (root / f).stat().st_size
    ] + (["torch"] if missing_torch else [])


def fingerprint(engine, root):
    # Fingerprint the inputs and installed package versions, ignoring generated work files.
    paths = [
        interpreter(root),
        root / ".venv/pyvenv.cfg",
        *(root / f for f in required(engine, root)),
    ]
    for lib in [root / ".venv/Lib", root / ".venv/lib"]:
        paths.extend(lib.glob("*/site-packages/*.dist-info/METADATA"))
        paths.extend(lib.glob("site-packages/*.dist-info/METADATA"))
    if engine != "voxcpm2":
        for folder in (
            ["src/GPT_SoVITS"]
            if engine == "gpt_sovits_v5"
            else ["src/indextts", "indextts", "checkpoints"]
        ):
            if (root / folder).is_dir():
                paths.extend(
                    p
                    for p in (root / folder).rglob("*")
                    if p.suffix
                    in {".py", ".pt", ".pth", ".bin", ".safetensors", ".yaml", ".onnx"}
                )
    h = hashlib.sha256()
    h.update((Path(__file__).parents[1] / "workers/local_tts.py").read_bytes())
    for p in sorted(set(paths)):
        info = p.stat()
        h.update(f"{p.relative_to(root)}:{info.st_size}:{info.st_mtime_ns}\n".encode())
    return h.hexdigest()


def detect_gpus():
    try:
        out = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=index,name,driver_version,compute_cap,memory.total,memory.free",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=True,
        )
        return [
            dict(
                id=int(i),
                name=name,
                driver=d,
                compute=cc,
                total_mib=int(total),
                free_mib=int(free),
            )
            for i, name, d, cc, total, free in (
                line.split(", ") for line in out.stdout.splitlines()
            )
        ]
    except (ValueError, OSError, subprocess.SubprocessError):
        return []


def state(engine, record=None):
    root = Path(record.root_path) if record else EXTERNAL[engine]
    if not root.is_dir():
        return ("repair_required" if record else "absent"), ["引擎目录"]
    absent = missing(engine, root)
    if absent:
        return (
            "repair_required" if record and record.fingerprint else "incomplete"
        ), absent
    if not record:
        return "discovered", []
    if record.fingerprint and fingerprint(engine, root) != record.fingerprint:
        return "repair_required", ["环境已变化，请重新试音"]
    return record.status, []


def verified(store, engine):
    record = store.read("settings").tts.engines.get(engine)
    require(
        record and state(engine, record)[0] == "ready",
        "请先在模型中心关联引擎并通过发声测试",
        409,
    )
    return Path(record.root_path), record.fingerprint


def catalog(store, worker=None):
    settings = store.read("settings")
    gpus = detect_gpus()
    free = shutil.disk_usage(store.base).free
    rows = []
    for engine, spec in ENGINES.items():
        record = settings.tts.engines.get(engine)
        pending = settings.tts.pending.get(engine)
        status, absent = state(engine, record)
        rows.append(
            dict(
                id=engine,
                title=spec["title"],
                status=status,
                missing=absent,
                ownership=record.ownership if record else None,
                root_path=record.root_path if record else str(EXTERNAL[engine]),
                pending=pending.model_dump() if pending else None,
                verified_at=record.verified_at if record else None,
                running=bool(
                    worker
                    and worker.name == engine
                    and worker.process.returncode is None
                ),
                default=settings.default_engine == engine,
                can_install=bool(variant(engine) and shutil.which("uv")),
                gpus=gpus,
                free_bytes=free,
                **spec["resources"],
                capabilities=spec["capabilities"],
            )
        )
    return rows


def engine_lock(store, engine):
    manifest(engine)
    return FileLock(
        store.base / "tmp" / f"{engine}.lock", timeout=0, thread_local=False
    )


@contextmanager
def exclusive(store, engine):
    try:
        with engine_lock(store, engine):
            yield
    except Timeout:
        raise HTTPException(409, "引擎正在使用，请稍后重试")


def stage(store, engine, root, ownership):
    require(not missing(engine, root), "引擎环境不完整，请先补齐缺件", 409)
    record = Registration(
        engine_id=engine,
        ownership=ownership,
        root_path=str(root),
        python_path=str(interpreter(root)),
    )

    def change(settings):
        active = settings.tts.engines.get(engine)
        require(engine not in settings.tts.pending, "请先处理待验证版本", 409)
        require(
            not active
            or active.status == "ready"
            or active.ownership == "external"
            and ownership == "managed",
            "已有待验证版本",
            409,
        )
        if active and active.status == "ready":
            require(
                active.root_path != record.root_path, "此环境已关联，请直接试音", 409
            )
            settings.tts.pending[engine] = record
        else:
            settings.tts.engines[engine] = record

    store.update_settings(change)
    return record


def publish(store, record, fp):
    def change(settings):
        engine = record.engine_id
        require(
            (settings.tts.pending.get(engine) or settings.tts.engines.get(engine))
            == record,
            "引擎登记已更改",
            409,
        )
        settings.tts.engines[engine] = record.model_copy(
            update=dict(status="ready", verified_at=now(), fingerprint=fp)
        )
        settings.tts.pending.pop(engine, None)
        if not settings.tts.default_selected and settings.default_engine == "manual":
            settings.default_engine = engine
            settings.tts.default_selected = True

    return store.update_settings(change)
