"""Independent CLI for the same installer and verification service as the Studio."""

import argparse
import asyncio
import json
import os
import sys

from fastapi import HTTPException

from .services import engine_registry as reg
from .services import ffmpeg_installer, tts, tts_installer
from .store import ROOT, Store, require


def parse(argv):
    parser = argparse.ArgumentParser(description="GGYY Studio 配音引擎管理")
    parser.add_argument("--engine", choices=reg.ENGINES)
    parser.add_argument("--mirror", choices=["auto", "cn", "global"], default="auto")
    parser.add_argument(
        "--proxy", help="仅本次安装使用，也可通过 GGYY_INSTALL_PROXY 设置"
    )
    parser.add_argument("--character")
    parser.add_argument("--voice")
    group = parser.add_mutually_exclusive_group()
    for name in ["list", "dry-run", "verify", "adopt", "jobs", "ffmpeg"]:
        group.add_argument("--" + name, action="store_true")
    group.add_argument("--resume", metavar="任务ID")
    group.add_argument("--cancel", metavar="任务ID")
    args = parser.parse_args(argv)
    if not argv:
        print("请选择配音引擎")
        for i, s in enumerate(reg.ENGINES.values(), 1):
            print(i, s["title"])
        choice = input("编号（回车查看列表） ").strip()
        if not choice:
            args.list = True
        else:
            require(choice in {"1", "2", "3"}, "无效编号")
            args.engine = list(reg.ENGINES)[int(choice) - 1]
            args.mirror = (
                input("镜像 auto / cn / global（回车自动） ").strip() or "auto"
            )
    if not (
        args.engine
        or args.list
        or args.jobs
        or args.cancel
        or args.resume
        or args.ffmpeg
    ):
        parser.error("请指定 --engine")
    return args


def show(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2), flush=True)


async def main(argv):
    args = parse(argv)
    store = Store(os.getenv("GGYY_DATA_DIR") or ROOT / "data")
    manager = tts_installer.Installer(store)
    engine = args.engine
    if args.list:
        return show(reg.catalog(store))
    if args.ffmpeg:
        return show(
            await ffmpeg_installer.install(
                store, args.mirror, args.proxy or os.getenv("GGYY_INSTALL_PROXY")
            )
        )
    if args.jobs:
        return show(manager.jobs())
    if args.cancel:
        return show(manager.cancel(args.cancel))
    if args.dry_run:
        return show(tts_installer.plan(store, engine, args.mirror))
    if args.adopt:
        with reg.exclusive(store, engine):
            return show(
                reg.stage(
                    store, engine, reg.EXTERNAL[engine].resolve(), "external"
                ).model_dump()
            )
    if args.verify:
        require(
            args.character and args.voice,
            "请指定角色和已授权音色 --character ID --voice ID",
        )
        with reg.exclusive(store, engine):
            worker = tts.Worker(store)
            try:
                await tts.verify(store, worker, engine, args.character, args.voice)
            finally:
                await worker.unload()
            print("发声通过，已登记为可用")
        return
    if args.resume:
        prior = manager.current(args.resume)
        engine = prior["engine_id"]
        if "--mirror" not in argv:
            args.mirror = prior["mirror"]
    job = manager.start(
        engine, args.mirror, args.proxy or os.getenv("GGYY_INSTALL_PROXY"), args.resume
    )
    last = None
    try:
        while True:
            if job["event_id"] != last:
                print(
                    job["job_id"],
                    job["stage"],
                    job["completed"],
                    job.get("error") or "",
                    flush=True,
                )
                last = job["event_id"]
            if job["state"] not in tts_installer.ACTIVE:
                return 0 if job["state"] == "succeeded" else 1
            await asyncio.sleep(0.4)
            job = manager.current(job["job_id"])
    finally:
        await manager.shutdown()


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main(sys.argv[1:])))
    except HTTPException as e:
        sys.exit(e.detail)
    except KeyboardInterrupt:
        sys.exit(130)
