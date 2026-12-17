"""Portable FFmpeg / FFprobe discovery, capability verification, and one-click installation."""

import asyncio
import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException
from filelock import FileLock, Timeout

from ..store import ROOT, inside, require, uid
from . import engine_registry as reg
from . import model_download as net

SPEC = json.loads((reg.REGISTRY / "ffmpeg.json").read_bytes())


OUTPUT = {
    "mp4": [
        "-c:v",
        "libx264",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
    ],
    "webm": [
        "-c:v",
        "libvpx-vp9",
        "-pix_fmt",
        "yuva420p",
        "-crf",
        "24",
        "-b:v",
        "0",
        "-row-mt",
        "1",
        "-cpu-used",
        "4",
        "-c:a",
        "libopus",
    ],
    "mov": [
        "-c:v",
        "prores_ks",
        "-profile:v",
        "4444",
        "-pix_fmt",
        "yuva444p10le",
        "-c:a",
        "pcm_s16le",
    ],
}


def exe_name(name):
    return name + (".exe" if os.name == "nt" else "")


def tool_path(name, store=None):
    require(name in {"ffmpeg", "ffprobe"}, "未知媒体工具")
    filename = exe_name(name)
    candidates = []
    override = os.getenv("GGYY_BIN_DIR")
    if override:
        candidates.append(Path(override) / filename)
    if store is not None:
        candidates.append(store.base / "bin" / filename)
    candidates.append(ROOT / "bin" / filename)
    for path in candidates:
        if path.is_file() and not path.is_symlink():
            return str(path)
    if os.getenv("GGYY_DISABLE_SYSTEM_FFMPEG") == "1":
        return None
    return shutil.which(name)


def _check_format(ffmpeg, ffprobe, folder, fmt):
    def run(*args, data=None):
        return subprocess.run(
            args, input=data, capture_output=True, timeout=10, check=True
        ).stdout

    path = str(folder / ("probe." + fmt))
    # Encode a frame with transparent and opaque halves, plus 48 kHz mono audio.
    row = bytes([32, 64, 96, 0]) * 16 + bytes([32, 64, 96, 255]) * 16
    run(
        ffmpeg,
        "-v",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgba",
        "-s",
        "32x32",
        "-r",
        "30",
        "-i",
        "pipe:0",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=48000:cl=mono:d=0.1",
        *OUTPUT[fmt],
        path,
        data=row * 32,
    )
    result = run(ffprobe, "-v", "error", "-show_streams", "-of", "json", path)
    codecs = {s["codec_type"]: s["codec_name"] for s in json.loads(result)["streams"]}
    expected = {
        "mp4": ("h264", "aac"),
        "webm": ("vp9", "opus"),
        "mov": ("prores", "pcm_s16le"),
    }
    if (codecs.get("video"), codecs.get("audio")) != expected[fmt]:
        return False
    decoder = ["-c:v", "libvpx-vp9"] if fmt == "webm" else []
    pixels = run(
        ffmpeg,
        "-nostdin",
        "-v",
        "error",
        *decoder,
        "-i",
        path,
        "-frames:v",
        "1",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgba",
        "pipe:1",
    )
    return len(pixels) == 4096 and (
        fmt == "mp4" or (pixels[3] < 16 and pixels[-1] > 239)
    )


@lru_cache(maxsize=8)
def _probe(ffmpeg, ffprobe, signatures):
    missing = []
    with tempfile.TemporaryDirectory() as tmp:
        for fmt in OUTPUT:
            try:
                if _check_format(ffmpeg, ffprobe, Path(tmp), fmt):
                    continue
            except (
                OSError,
                subprocess.SubprocessError,
                ValueError,
                KeyError,
                TypeError,
            ):
                pass
            missing.append(fmt)
    return tuple(missing)


def verify_binaries(ffmpeg_exe, ffprobe_exe):
    paths = (ffmpeg_exe, ffprobe_exe)
    absent = [name for name, path in zip(("ffmpeg", "ffprobe"), paths) if not path]
    if absent:
        return False, absent
    try:
        stats = [Path(p).stat() for p in paths]
        signatures = tuple(
            (s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns) for s in stats
        )
        missing = list(_probe(*paths, signatures))
    except OSError:
        return False, ["无法运行 FFmpeg 或 FFprobe"]
    return not missing, missing


def status(store=None):
    ok, missing = verify_binaries(
        tool_path("ffmpeg", store), tool_path("ffprobe", store)
    )
    usable = ok or (bool(missing) and set(missing) < set(OUTPUT))
    return {"ffmpeg": usable, "ffprobe": usable, "ffmpeg_missing": missing}


def variant():
    return next(
        (
            v
            for v in SPEC["variants"]
            if v["platform"] == sys.platform and v["arch"] == reg.arch()
        ),
        None,
    )


def _decompress_gz(gz_path: Path, dest: Path, executable: bool):
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = dest.with_name("." + uid() + ".tmp")
    try:
        with gzip.open(gz_path, "rb") as src, temp.open("xb") as out:
            shutil.copyfileobj(src, out, 1024**2)
            out.flush()
            os.fsync(out.fileno())
        if executable and os.name != "nt":
            os.chmod(temp, 0o755)
        os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)


def _check_directory(path):
    for part in (*reversed(path.parents), path):
        require(
            not part.is_symlink() and not part.is_junction(), "拒绝重定向工具目录", 409
        )


def _publish(staging, dest, files):
    _check_directory(dest)
    targets = [inside(dest, f["target"]) for f in files]
    for target in targets:
        require(
            not target.is_symlink() and (not target.exists() or target.is_file()),
            "拒绝覆盖链接文件或目录",
            409,
        )
    backup = staging / "previous"
    backup.mkdir()
    changed = []
    try:
        for target in targets:
            old = backup / target.name
            if target.exists():
                os.replace(target, old)
            changed.append((target, old))
            os.replace(staging / target.name, target)
    except OSError:
        failures = []
        for target, old in reversed(changed):
            try:
                if old.exists():
                    os.replace(old, target)
                else:
                    target.unlink(missing_ok=True)
            except OSError:
                failures.append(target.name)
        if failures:
            raise HTTPException(500, f"恢复旧工具失败，已保留备份目录 {backup}")
        raise
    shutil.rmtree(backup, ignore_errors=True)


async def install(store, mirror="auto", proxy=None, target=None):
    require(mirror in {"auto", "cn", "global"}, "未知镜像策略")
    v = variant()
    require(v, "当前平台暂无便携版 FFmpeg 安装清单，请安装系统 FFmpeg", 409)
    dest_dir = Path(
        target
        or os.getenv("GGYY_BIN_DIR")
        or (
            store.base / "bin"
            if store.base != (ROOT / "data").resolve()
            else ROOT / "bin"
        )
    ).absolute()
    _check_directory(dest_dir)
    downloads = store.base / "tmp/ffmpeg_downloads"
    _check_directory(downloads)
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        lock = FileLock(dest_dir / ".ffmpeg.lock", timeout=0, thread_local=False)
        cache_lock = FileLock(
            store.base / "tmp/ffmpeg.lock", timeout=0, thread_local=False
        )
        with lock, cache_lock:
            staging = Path(tempfile.mkdtemp(prefix=".ffmpeg-stage-", dir=dest_dir))
            try:
                preferred = None
                async with net.client(proxy) as http:
                    if mirror == "auto" and any(
                        not (downloads / f["sha256"]).is_file() for f in v["files"]
                    ):
                        results = await asyncio.gather(
                            *(
                                net.check_source(http, "tool", group, i, url, None)
                                for i, (group, url) in enumerate(
                                    net.candidates(v["files"][0]["urls"], mirror)
                                )
                            )
                        )
                        preferred = [
                            r["host"]
                            for r in sorted(results, key=lambda r: r["latency_ms"])
                            if not r["error"]
                        ]

                    for item in v["files"]:
                        cache = await net.download(
                            http,
                            item,
                            downloads,
                            mirror,
                            preferred,
                            lambda n, total: None,
                        )
                        out_file = inside(staging, item["target"])
                        await asyncio.to_thread(
                            _decompress_gz, cache, out_file, item["executable"]
                        )

                staged_ffmpeg = staging / exe_name("ffmpeg")
                staged_ffprobe = staging / exe_name("ffprobe")
                ok, missing_formats = await asyncio.to_thread(
                    verify_binaries, str(staged_ffmpeg), str(staged_ffprobe)
                )
                require(
                    ok,
                    "便携版 FFmpeg 校验未通过：" + "、".join(missing_formats),
                    502,
                )
                _publish(staging, dest_dir, v["files"])
            except net.Paused as exc:
                raise HTTPException(502, str(exc))
            finally:
                backup = staging / "previous"
                if not backup.exists() or not any(backup.iterdir()):
                    shutil.rmtree(staging, ignore_errors=True)
    except Timeout:
        raise HTTPException(409, "FFmpeg 正在安装中，请稍候")
    except OSError as exc:
        raise HTTPException(
            500, "写入工具失败，请检查目录权限、剩余空间及文件占用"
        ) from exc
    return await asyncio.to_thread(status, store)
