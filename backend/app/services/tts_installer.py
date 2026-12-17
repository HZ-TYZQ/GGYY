"""Shared CLI/Web engine installation, with one durable task per engine."""

import asyncio
import json
import os
import shutil
import sys
import time
import zipfile
from pathlib import Path

import httpx
from fastapi import HTTPException
from filelock import FileLock, Timeout

from ..schemas import check_id
from ..store import atomic, inside, require, uid
from . import engine_registry as reg
from . import model_download as net
from .cdp import stop

ACTIVE = {"queued", "running", "verifying", "cancelling"}


def plan(store, engine, mirror):
    spec = reg.manifest(engine)
    row = next(x for x in reg.catalog(store) if x["id"] == engine)
    artifacts = spec["artifacts"] + (
        [spec["source_archive"]] if spec.get("source_archive") else []
    )
    return dict(
        **row,
        mirror=mirror,
        artifact_bytes=sum(a["size"] for a in artifacts),
        channels={k: net.sources(v, mirror) for k, v in net.INDEXES.items()},
        steps=[
            "检查平台、锁文件与可用空间",
            "校验本地资源或下载",
            "隔离安装依赖",
            "选择授权音色试音",
        ],
    )


def managed(store, engine):
    reg.manifest(engine)
    root = store.base / "tts_engines" / engine
    require(root.resolve() == root, "托管路径存在重定向", 409)
    return root


def owned(store, engine, path):
    parent = managed(store, engine) / "versions"
    require(
        path.parent == parent and path.resolve() == path and not path.is_junction(),
        "托管目录边界异常",
        409,
    )
    proof = path / ".studio-owner"
    require(
        not proof.is_symlink()
        and proof.is_file()
        and proof.read_text() == engine + "/" + path.name,
        "归属信息不匹配，已保留目录",
        409,
    )


def remove(store, engine, pending=False):
    reg.manifest(engine)

    def change(settings):
        records = settings.tts.pending if pending else settings.tts.engines
        record = records.get(engine)
        require(record, "未关联此引擎", 404)
        require(
            pending or engine not in settings.tts.pending, "请先处理待验证的版本", 409
        )
        if record.ownership == "managed":
            root = Path(record.root_path)
            owned(store, engine, root)
            # Never follow the interpreter links created by uv or redirected subdirectories.
            for folder, dirs, _ in os.walk(root, followlinks=False):
                for name in dirs:
                    d = Path(folder) / name
                    if (
                        d == root / ".venv/lib64"
                        and d.is_symlink()
                        and d.resolve() == root / ".venv/lib"
                    ):
                        continue
                    require(
                        not d.is_junction() and not d.is_symlink(),
                        "目录中包含重定向，停止卸载",
                        409,
                    )
            shutil.rmtree(root)
        records.pop(engine)
        if not pending and settings.default_engine == engine:
            settings.default_engine = "manual"
            settings.tts.default_selected = True

    store.update_settings(change)
    (store.base / "tmp" / f"{engine}-sample.wav").unlink(missing_ok=True)


def unpack(path, item, target):
    with zipfile.ZipFile(path) as archive:
        prefix = item["prefix"]
        require(
            sum(f.file_size for f in archive.infolist()) < 2 * reg.GIB, "解压大小超限"
        )
        net.space(target.parent, sum(f.file_size for f in archive.infolist()))
        for file in archive.infolist():
            if file.is_dir() or not file.filename.startswith(prefix):
                continue
            output = inside(target, file.filename[len(prefix) :])
            require(
                not output.is_symlink() and output.resolve() == output, "拒绝重定向文件"
            )
            output.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(file) as source, output.open("wb") as dest:
                shutil.copyfileobj(source, dest, 1024**2)


async def command(args, proxy, extra_env=None, downloads=False):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("UV_", "PIP_")) and not k.lower().endswith("_proxy")
    }
    if proxy:
        env.update(HTTPS_PROXY=proxy, HTTP_PROXY=proxy)
    if extra_env:
        env.update(extra_env)
    flags = ["--no-config"] + ([] if downloads else ["--no-python-downloads"])
    proc = await asyncio.create_subprocess_exec(
        "uv",
        *flags,
        *args,
        env=env,
        start_new_session=os.name != "nt",
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        return (await proc.wait()) == 0
    except asyncio.CancelledError:
        await stop(proc)
        raise


async def dependencies(root, variant, mirror, proxy, preferred, report):
    python = reg.interpreter(root)
    target_py = variant["python"]
    if not python.exists():
        if not await command(
            ["venv", "--python", target_py, "--no-project", str(root / ".venv")],
            proxy,
        ):
            report("准备 Python " + target_py)
            for key in net.sources(net.PYTHON_MIRRORS, mirror):
                extra = (
                    {"UV_PYTHON_INSTALL_MIRROR": net.PYTHON_MIRRORS[key]}
                    if net.PYTHON_MIRRORS[key]
                    else None
                )
                if await command(
                    ["python", "install", target_py],
                    proxy,
                    extra_env=extra,
                    downloads=True,
                ) and await command(
                    ["venv", "--python", target_py, "--no-project", str(root / ".venv")],
                    proxy,
                ):
                    break
            else:
                raise net.Paused(
                    f"准备 Python {target_py} 隔离环境失败，请检查 uv、网络及写入权限"
                )
    for channel, lock in variant["locks"].items():
        file = inside(reg.REGISTRY, lock["path"])
        require(net.matches(file, lock), "依赖锁摘要不符，请重新获取安装包", 409)
        report("安装 " + channel + " 依赖")
        args = [
            "pip",
            "install",
            "--no-deps",
            "--require-hashes",
            "--link-mode",
            "copy",
            "--python",
            str(python),
            "-r",
            str(file),
        ]
        urls = net.INDEXES[channel]
        choices = net.sources(urls, mirror, preferred.get(channel))
        for offline in [True, False]:
            ok = False
            for key in choices:
                for index_url in net.url_list(urls[key]):
                    if await command(
                        [*args, "--default-index", index_url]
                        + (["--offline"] if offline else []),
                        proxy,
                    ):
                        ok = True
                        break
                if ok:
                    break
            if ok:
                break
        else:
            raise net.Paused(channel + " 依赖安装失败，请检查网络、版本及磁盘后恢复")


async def disk_write(func, *args):
    # A thread carrying out a file copy cannot be interrupted. Keep the engine
    # lease until it has stopped writing, even when cancellation was requested.
    pending = asyncio.create_task(asyncio.to_thread(func, *args))
    try:
        await asyncio.shield(pending)
    except asyncio.CancelledError:
        await pending
        raise


async def prepare(store, job, proxy, report):
    engine = job["engine_id"]
    spec = reg.manifest(engine)
    variant = reg.variant(engine)
    require(variant and shutil.which("uv"), "此平台尚无匹配的安装清单或缺少 uv", 409)
    for lock in variant["locks"].values():
        require(
            net.matches(inside(reg.REGISTRY, lock["path"]), lock), "依赖锁校验失败", 409
        )
    home = managed(store, engine)
    root = home / "versions" / job["job_id"]
    require(
        root.resolve() == root and (home / "downloads").resolve() == home / "downloads",
        "拒绝重定向目录",
        409,
    )
    if not root.exists():
        root.mkdir(parents=True)
        atomic(root / ".studio-owner", (engine + "/" + root.name).encode())
    owned(store, engine, root)
    mirror = job["mirror"]
    report("检查本地资源")
    items = [a for a in [spec.get("source_archive"), *spec["artifacts"]] if a]
    preferred = {}
    async with net.client(proxy) as http:
        for i, item in enumerate(items, 1):
            name = Path(item["path"]).name
            stage = f"准备 {name} · {i}/{len(items)}"
            report(stage)
            target = inside(root, item["path"])
            require(target.resolve() == target, "安装目标发生重定向")
            files = item.get("members", [item])
            base = target if "members" in item else root
            if "prefix" not in item or "members" in item:
                local = (
                    reg.EXTERNAL[engine] / item["path"]
                    if "members" in item
                    else reg.EXTERNAL[engine]
                )
                for f in files:
                    dest = inside(base, f["path"])
                    if await asyncio.to_thread(net.matches, dest, f):
                        continue
                    source = local / f["path"]
                    if not await asyncio.to_thread(net.matches, source, f):
                        break
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    net.space(dest.parent, f["size"])
                    await disk_write(shutil.copyfile, source, dest)
                    require(
                        await asyncio.to_thread(net.matches, dest, f),
                        "复用资源校验失败",
                    )
                else:
                    continue
            if (
                not preferred
                and mirror == "auto"
                and not (home / "downloads" / item["sha256"]).exists()
            ):
                preferred = (await net.probe(spec, mirror, proxy))["preferred"]
            cache = await net.download(
                http,
                item,
                home / "downloads",
                mirror,
                preferred.get(item["channel"]),
                lambda n, total: report(stage, n, total),
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            if "prefix" in item:
                await disk_write(unpack, cache, item, target)
                for f in item.get("members", []):
                    require(
                        await asyncio.to_thread(net.matches, target / f["path"], f),
                        "解压资源校验失败",
                    )
            else:
                net.space(target.parent, item["size"])
                await disk_write(shutil.copyfile, cache, target)
                require(
                    await asyncio.to_thread(net.matches, target, item), "权重校验失败"
                )
    await dependencies(root, variant, mirror, proxy, preferred, report)
    return root


class Installer:
    def __init__(self, store):
        self.store = store
        self.folder = store.base / "jobs/models"
        self.tasks = {}
        self.guard = FileLock(store.base / "tmp/models.lock", timeout=5)

    def path(self, key):
        return self.folder / (check_id(key) + ".json")

    def save(self, job, **change):
        job.update(change, updated_at=reg.now(), event_id=job.get("event_id", 0) + 1)
        atomic(self.path(job["job_id"]), json.dumps(job, ensure_ascii=False).encode())
        return job.copy()

    def read(self, key):
        path = self.path(key)
        require(path.is_file(), "安装任务不存在", 404)
        return json.loads(path.read_bytes())

    def current(self, key):
        with self.guard:
            job = self.read(key)
            if job["state"] in ACTIVE:
                try:
                    with reg.engine_lock(self.store, job["engine_id"]):
                        record = self.store.read("settings").tts
                        if any(
                            r and Path(r.root_path).name == key
                            for r in [
                                record.engines.get(job["engine_id"]),
                                record.pending.get(job["engine_id"]),
                            ]
                        ):
                            return self.save(job, state="succeeded", stage="安装完成")
                        return self.save(
                            job, state="paused", stage="安装中断，已保留文件"
                        )
                except Timeout:
                    pass
            return job

    def jobs(self):
        return sorted(
            [self.current(p.stem) for p in self.folder.glob("*.json")],
            key=lambda j: j["updated_at"],
            reverse=True,
        )

    def start(self, engine, mirror="auto", proxy=None, resume=None):
        reg.manifest(engine)
        require(mirror in {"auto", "cn", "global"}, "未知镜像策略")
        require(
            reg.variant(engine) and shutil.which("uv"),
            "此平台暂无可用安装组合，请关联现有环境",
            409,
        )
        with self.guard:
            for job in self.jobs():
                if job["engine_id"] == engine and job["state"] in ACTIVE:
                    return job
            lease = reg.engine_lock(self.store, engine)
            try:
                lease.acquire()
            except Timeout:
                raise HTTPException(409, "引擎正在使用")
            try:
                settings = self.store.read("settings").tts
                record = settings.engines.get(engine)
                require(
                    engine not in settings.pending
                    and not (
                        record
                        and record.ownership == "managed"
                        and record.status == "pending_test"
                    ),
                    "请先完成现有版本试音或卸载",
                    409,
                )
                if resume:
                    job = self.read(resume)
                    require(
                        job["engine_id"] == engine and job["state"] == "paused",
                        "任务无法恢复",
                        409,
                    )
                else:
                    job = dict(job_id=uid(), engine_id=engine, kind="install")
                self.save(
                    job,
                    state="queued",
                    stage="等待安装",
                    mirror=mirror,
                    completed=0,
                    total=None,
                    unit="bytes",
                    error=None,
                )
                self.tasks[job["job_id"]] = asyncio.create_task(
                    self.run(job, lease, proxy)
                )
                return job.copy()
            except BaseException:
                lease.release()
                raise

    def cancel(self, key):
        with self.guard:
            job = self.current(key)
            if job["state"] == "paused":
                return self.save(job, state="cancelled", stage="已取消")
            if job["state"] in ACTIVE:
                return self.save(job, state="cancelling", stage="正在取消")
            return job

    async def run(self, job, lease, proxy):
        key = job["job_id"]
        last = 0

        def report(stage, n=0, total=None):
            nonlocal last
            if n and n != total and time.monotonic() - last < 0.4:
                return
            last = time.monotonic()
            with self.guard:
                if self.read(key)["state"] == "cancelling":
                    raise asyncio.CancelledError
                self.save(job, state="running", stage=stage, completed=n, total=total)

        task = asyncio.create_task(prepare(self.store, job, proxy, report))
        try:
            while not task.done():
                if self.read(key)["state"] == "cancelling" and not task.cancelling():
                    task.cancel()
                await asyncio.wait([task], timeout=0.3)
            root = await task
            with self.guard:
                if self.read(key)["state"] == "cancelling":
                    raise asyncio.CancelledError
                self.save(job, state="verifying", stage="校验环境")
                reg.stage(self.store, job["engine_id"], root, "managed")
                self.save(job, state="succeeded", stage="已安装，请选择授权音色试音")
        except asyncio.CancelledError:
            if not task.cancelling():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            with self.guard:
                latest = self.read(key)
                cancelled = latest["state"] == "cancelling"
                self.save(
                    latest,
                    state="cancelled" if cancelled else "paused",
                    stage="已取消" if cancelled else "安装中断，已保留文件",
                )
        except Exception as exc:
            retry = isinstance(exc, (net.Paused, OSError, httpx.HTTPError))
            detail = (
                exc.detail
                if isinstance(exc, HTTPException)
                else str(exc)
                if isinstance(exc, net.Paused)
                else "请检查安装文件、磁盘及网络"
            )
            with self.guard:
                latest = self.read(key)
                if latest["state"] == "cancelling":
                    self.save(latest, state="cancelled", stage="已取消")
                else:
                    self.save(
                        job,
                        state="paused" if retry else "failed",
                        stage="已保留下载缓存",
                        error=detail,
                    )
        finally:
            lease.release()
            self.tasks.pop(key, None)

    async def shutdown(self):
        await asyncio.sleep(0)
        for task in self.tasks.values():
            task.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)
