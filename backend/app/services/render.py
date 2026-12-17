import asyncio
import base64
import hashlib
import json
import os
import shutil
import time
from datetime import UTC, datetime

from fastapi import Body
from fastapi.responses import FileResponse, StreamingResponse

from ..schemas import RESOLUTIONS, check_id, uid
from ..store import atomic, inside, require
from . import cdp, ffmpeg_installer, timeline_builder
from .character_scanner import EXTENSIONS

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
TERMINAL = {"failed", "succeeded", "cancelled"}


def register(app, store, port, resource_lock, release):
    running = {}
    records = {}
    for path in (store.base / "jobs").glob("*/status.json"):
        try:
            record = json.loads(path.read_text(encoding="utf8"))
            if (
                record.get("id") != path.parent.name
                or record.get("format") not in OUTPUT
            ):
                continue
        except (OSError, ValueError, AttributeError):
            continue
        manifest = store.base / "exports" / path.parent.name / "manifest.json"
        if record.get("state") not in TERMINAL and manifest.is_file():
            record = json.loads(manifest.read_text(encoding="utf8"))
        if record.get("state") not in TERMINAL:
            shutil.rmtree(path.parent / "inputs", ignore_errors=True)
            (path.parent / ("partial." + record["format"])).unlink(missing_ok=True)
            record.update(state="failed", error="服务中断")
            atomic(path, json.dumps(record).encode())
        records[path.parent.name] = record

    def lookup(id):
        require(id in records, "任务不存在", 404)
        return records[id]

    def write(job, **values):
        job.update(**values)
        atomic(
            store.base / "jobs" / job["id"] / "status.json", json.dumps(job).encode()
        )

    def snapshot(project_id, revision):
        with store.lock:
            p = store.read("projects", project_id)
            require(p.revision == revision, "工程已更新", 409)
            people = {
                s.character_id: store.read("characters", s.character_id).model_dump(
                    exclude={"voices"}
                )
                for s in [p.cast.left, p.cast.right]
            }
            t = timeline_builder.build(store, p)
            id = uid()
            path = store.base / "jobs" / id
            inputs = path / "inputs"
            try:
                inputs.mkdir(parents=True)
                for key in people:
                    shutil.copytree(
                        store.path("characters", key).parent / "model",
                        inputs / key / "model",
                    )
                source = store.path("projects", p.id).parent / "builds" / t["build_id"]
                shutil.move(source / "dialogue.wav", inputs / "audio.wav")
                shutil.rmtree(source)
                scene = {
                    "project": p.model_dump(),
                    "people": people,
                    "timeline": t,
                    "base": f"/api/render/jobs/{id}/assets/",
                }
                atomic(inputs / "scene.json", json.dumps(scene).encode())
                spec = f"{p.stage.resolution} · {p.stage.fps} fps · {p.stage.format.upper()}"
                job = {
                    "id": id,
                    "title": p.title,
                    "spec": spec,
                    "format": p.stage.format,
                    "total": t["total_frames"],
                    "done": 0,
                    "created": datetime.now(UTC).isoformat(),
                    "revision": revision,
                    "project_id": p.id,
                    "duration": t["total_samples"] / 48000,
                    "gpu_mode": store.read("settings").gpu_mode,
                }
                write(job, state="queued")
                return job, p.stage
            except BaseException:
                shutil.rmtree(path, ignore_errors=True)
                raise

    async def encode(job, stage):
        id = job["id"]
        folder = store.base / "jobs" / id
        temp = folder / ("partial." + stage.format)
        async with cdp.browser(job["gpu_mode"]) as client:
            await client.call(
                "Page.navigate",
                url=f"http://127.0.0.1:{port}/render-stage.html?job={id}",
            )
            async with asyncio.timeout(90):
                while True:
                    result = await client.eval("window.stageError || !!window.capture")
                    if result is True:
                        break
                    if result:
                        raise RuntimeError(result)
                    await asyncio.sleep(0.2)
            codec = "mjpeg" if stage.format == "mp4" else "png"
            ffmpeg_exe = ffmpeg_installer.tool_path("ffmpeg", store)
            ffprobe_exe = ffmpeg_installer.tool_path("ffprobe", store)
            require(ffmpeg_exe and ffprobe_exe, "请先在模型中心安装 FFmpeg 与 FFprobe", 409)
            with (folder / "encode.log").open("wb") as log:
                proc = await asyncio.create_subprocess_exec(
                    ffmpeg_exe,
                    "-v",
                    "error",
                    "-f",
                    "image2pipe",
                    "-vcodec",
                    codec,
                    "-framerate",
                    str(stage.fps),
                    "-i",
                    "pipe:0",
                    "-i",
                    str(folder / "inputs/audio.wav"),
                    *OUTPUT[stage.format],
                    str(temp),
                    stdin=asyncio.subprocess.PIPE,
                    stderr=log,
                    start_new_session=os.name != "nt",
                )
                try:
                    started = time.monotonic()
                    for i in range(job["total"]):
                        raw = await client.eval(f"window.capture({i})")
                        proc.stdin.write(
                            base64.b64decode(raw.split(",", 1)[1], validate=True)
                        )
                        await asyncio.wait_for(proc.stdin.drain(), 60)
                        fps = (i + 1) / max(time.monotonic() - started, 0.001)
                        job.update(
                            done=i + 1,
                            fps=round(fps, 2),
                            eta=round((job["total"] - i - 1) / fps),
                        )
                    proc.stdin.close()
                    if await asyncio.wait_for(proc.wait(), 300):
                        raise RuntimeError("编码失败，请检查编码器和磁盘空间")
                finally:
                    await cdp.stop(proc)
        write(job, state="verifying")
        probe = await asyncio.create_subprocess_exec(
            ffprobe_exe,
            "-v",
            "error",
            "-show_streams",
            "-of",
            "json",
            str(temp),
            stdout=asyncio.subprocess.PIPE,
        )
        try:
            out, _ = await asyncio.wait_for(probe.communicate(), 60)
        finally:
            if probe.returncode is None:
                probe.kill()
                await probe.wait()
        streams = json.loads(out)["streams"]
        video = next(s for s in streams if s["codec_type"] == "video")
        if (video["width"], video["height"]) != RESOLUTIONS[
            stage.resolution
        ] or not any(s["codec_type"] == "audio" for s in streams):
            raise RuntimeError("视频规格验证失败")
        target = store.base / "exports" / id

        def digest():
            with temp.open("rb") as file:
                return hashlib.file_digest(file, "sha256").hexdigest()

        hashed = await asyncio.to_thread(digest)
        output = folder / "output"
        output.mkdir()
        manifest = {
            **job,
            "state": "succeeded",
            "sha256": hashed,
            "size": temp.stat().st_size,
        }
        temp.replace(output / ("video." + stage.format))
        atomic(output / "manifest.json", json.dumps(manifest).encode())
        output.rename(target)
        write(job, **manifest)

    async def run(job, stage):
        try:
            async with resource_lock:
                await release()
                write(job, state="running")
                await encode(job, stage)
        except asyncio.CancelledError:
            write(job, state="cancelled")
        except Exception as e:
            write(job, state="failed", error=(str(e) or type(e).__name__)[:300])
        finally:
            path = store.base / "jobs" / job["id"]
            shutil.rmtree(path / "inputs", ignore_errors=True)
            (path / ("partial." + stage.format)).unlink(missing_ok=True)
            running.pop(job["id"], None)

    @app.post("/api/render/jobs", status_code=202)
    async def start(project_id: str = Body(), revision: int = Body()):
        ff = ffmpeg_installer.status(store)
        require(
            ff["ffmpeg"] and ff["ffprobe"] and cdp.browser_path(),
            "请先安装 FFmpeg、FFprobe 和 Chrome / Edge 浏览器",
            409,
        )
        job, stage = await asyncio.to_thread(snapshot, project_id, revision)
        records[job["id"]] = job
        running[job["id"]] = asyncio.create_task(run(job, stage))
        return job

    @app.get("/api/render/jobs/{id}")
    async def get(id: str):
        return lookup(id)

    @app.get("/api/render/jobs/{id}/scene")
    def scene(id: str):
        require(lookup(id)["state"] == "running", "任务未运行", 409)
        return FileResponse(store.base / "jobs" / id / "inputs/scene.json")

    @app.get("/api/render/jobs/{id}/assets/{cid}/model/{asset:path}")
    def asset(id: str, cid: str, asset: str):
        require(lookup(id)["state"] == "running", "任务未运行", 409)
        path = inside(
            store.base / "jobs" / id / "inputs" / check_id(cid) / "model", asset
        )
        require(path.is_file() and path.suffix.lower() in EXTENSIONS, "资源缺失", 404)
        return FileResponse(path)

    @app.delete("/api/render/jobs/{id}")
    async def cancel(id: str):
        job = lookup(id)
        if id in running and job["state"] not in TERMINAL | {"cancelling"}:
            task = running[id]
            job["state"] = "cancelling"
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if id in running:
                running.pop(id)
                shutil.rmtree(store.base / "jobs" / id / "inputs", ignore_errors=True)
                write(job, state="cancelled")
        return job

    @app.get("/api/render/jobs/{id}/events")
    async def events(id: str):
        job = lookup(id)

        async def updates():
            while True:
                state = job.copy()
                yield f"data: {json.dumps(state)}\n\n"
                if state["state"] in TERMINAL:
                    break
                await asyncio.sleep(0.5)

        return StreamingResponse(updates(), media_type="text/event-stream")

    @app.get("/api/exports")
    async def exports():
        return sorted(records.values(), key=lambda j: j["created"], reverse=True)

    proxy_lock = asyncio.Lock()

    @app.get("/api/exports/{id}/preview")
    async def preview(id: str):
        async with proxy_lock:
            job = lookup(id)
            require(job["state"] == "succeeded", "成片尚未生成", 409)
            folder = store.base / "exports" / id
            if job["format"] == "mp4":
                return FileResponse(folder / "video.mp4")
            proxy = folder / "preview.mp4"
            if not proxy.is_file():
                temp = folder / "preview.part.mp4"
                decoder = ["-c:v", "libvpx-vp9"] if job["format"] == "webm" else []
                filters = (
                    "[0:v]scale='min(1280,iw)':-2,format=rgba,split[fg][bg];"
                    "[bg]format=gray,geq=lum='90+30*mod(floor(X/20)+floor(Y/20),2)',format=rgb24[grid];"
                    "[grid][fg]overlay=format=auto,format=yuv420p[v]"
                )
                ffmpeg_exe = ffmpeg_installer.tool_path("ffmpeg", store)
                require(ffmpeg_exe, "无法生成预览，请先安装 FFmpeg 或直接下载原片", 409)
                proc = await asyncio.create_subprocess_exec(
                    ffmpeg_exe,
                    "-nostdin",
                    "-y",
                    "-v",
                    "error",
                    *decoder,
                    "-i",
                    str(folder / ("video." + job["format"])),
                    "-filter_complex",
                    filters,
                    "-map",
                    "[v]",
                    "-map",
                    "0:a",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-c:a",
                    "aac",
                    str(temp),
                    start_new_session=os.name != "nt",
                )
                try:
                    require(await proc.wait() == 0, "无法生成预览，请下载原片", 500)
                    temp.replace(proxy)
                finally:
                    await cdp.stop(proc)
                    temp.unlink(missing_ok=True)
            return FileResponse(proxy)

    @app.get("/api/exports/{id}")
    def result(id: str):
        j = lookup(id)
        require(j["state"] == "succeeded", "成片尚未生成", 409)
        return FileResponse(store.base / "exports" / id / ("video." + j["format"]))

    @app.delete("/api/exports/{id}")
    async def delete(id: str):
        require(lookup(id)["state"] in TERMINAL, "请先取消任务", 409)
        async with proxy_lock:
            shutil.rmtree(store.base / "exports" / id, ignore_errors=True)
        shutil.rmtree(store.base / "jobs" / id)
        del records[id]
        return {"ok": True}

    async def shutdown():
        tasks = list(running.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    return shutdown
