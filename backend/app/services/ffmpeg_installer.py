"""Portable FFmpeg / FFprobe discovery, capability verification, and one-click installation."""

import asyncio
import gzip
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from fastapi import HTTPException
from filelock import FileLock, Timeout

from ..store import ROOT, inside, require, uid
from . import engine_registry as reg
from . import model_download as net

SPEC = json.loads((reg.REGISTRY / "ffmpeg.json").read_bytes())


def bin_dir(store=None):
    override = os.getenv("GGYY_BIN_DIR")
    if override:
        return Path(override).resolve()
    if store is not None and store.base != (ROOT / "data").resolve():
        candidate = store.base / "bin"
        if candidate.is_dir():
            return candidate
    return ROOT / "bin"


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


def verify_binaries(ffmpeg_exe, ffprobe_exe):
    if not ffmpeg_exe or not ffprobe_exe:
        return False, ["ffmpeg" if not ffmpeg_exe else "ffprobe"]
    try:
        subprocess.run(
            [ffprobe_exe, "-version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        out = subprocess.run(
            [ffmpeg_exe, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False, ["无法运行 FFmpeg 或 FFprobe"]
    missing_codecs = [c for c in SPEC["required_encoders"] if c not in out]
    return not missing_codecs, missing_codecs


def status(store=None):
    ffmpeg_exe = tool_path("ffmpeg", store)
    ffprobe_exe = tool_path("ffprobe", store)
    ok, missing_codecs = verify_binaries(ffmpeg_exe, ffprobe_exe)
    return {
        "ffmpeg": bool(ffmpeg_exe and ok),
        "ffprobe": bool(ffprobe_exe and ok),
        "ffmpeg_missing": [] if ok else missing_codecs,
    }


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
    ).resolve()
    require(not dest_dir.is_symlink(), "拒绝重定向工具目录", 409)
    lock = FileLock(store.base / "tmp/ffmpeg.lock", timeout=0, thread_local=False)
    try:
        with lock:
            downloads = store.base / "tmp/ffmpeg_downloads"
            staging = store.base / "tmp" / ("ffmpeg-stage-" + uid())
            staging.mkdir(parents=True, exist_ok=True)
            try:
                preferred = None
                async with net.client(proxy) as http:
                    if mirror == "auto" and any(
                        not (downloads / f["sha256"]).is_file() for f in v["files"]
                    ):
                        # Fast 3s probe on the first tool URL
                        first = v["files"][0]["urls"]
                        probes = []
                        for grp in net.sources(first, mirror):
                            url = net.url_list(first[grp])[0]
                            probes.append((grp, url))
                        best = None
                        for grp, url in probes:
                            try:
                                async with asyncio.timeout(3):
                                    t0 = asyncio.get_running_loop().time()
                                    async with http.stream(
                                        "GET", url, headers={"Range": "bytes=0-63"}
                                    ) as r:
                                        if r.status_code in (200, 206):
                                            dt = asyncio.get_running_loop().time() - t0
                                            if best is None or dt < best[0]:
                                                best = (dt, grp)
                            except Exception:
                                continue
                        if best:
                            preferred = best[1]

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
                ok, missing_codecs = await asyncio.to_thread(
                    verify_binaries, str(staged_ffmpeg), str(staged_ffprobe)
                )
                require(
                    ok,
                    "便携版 FFmpeg 校验未通过：" + "、".join(missing_codecs),
                    502,
                )
                dest_dir.mkdir(parents=True, exist_ok=True)
                for item in v["files"]:
                    target_path = inside(dest_dir, item["target"])
                    require(not target_path.is_symlink(), "拒绝覆盖链接文件", 409)
                    os.replace(staging / item["target"], target_path)
            except net.Paused as exc:
                raise HTTPException(502, str(exc))
            finally:
                shutil.rmtree(staging, ignore_errors=True)
    except Timeout:
        raise HTTPException(409, "FFmpeg 正在安装中，请稍候")
    return status(store)
