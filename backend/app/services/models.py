import asyncio
import json
from typing import Literal

from fastapi import HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import SecretStr

from ..schemas import Id, Model
from ..store import require
from . import engine_registry as reg
from . import ffmpeg_installer
from . import model_download as net
from . import tts, tts_installer


class Options(Model):
    mirror: Literal["auto", "global", "cn"] = "auto"
    proxy: SecretStr | None = None

    def address(self):
        return self.proxy.get_secret_value() if self.proxy else None


class Sample(Model):
    character_id: Id
    voice_id: Id


def register(app, store, lock, worker):
    manager = tts_installer.Installer(store)

    @app.get("/api/models/catalog")
    def catalog():
        return reg.catalog(store, worker)

    @app.post("/api/models/network/probe")
    async def probe(engine_id: str, options: Options):
        try:
            return await net.probe(
                reg.manifest(engine_id), options.mirror, options.address()
            )
        except (ValueError, ImportError):
            raise HTTPException(422, "代理配置无效")

    @app.get("/api/models/jobs")
    def jobs():
        return manager.jobs()

    @app.get("/api/models/jobs/{key}")
    def current(key: str):
        return manager.current(key)

    @app.get("/api/models/jobs/{key}/events")
    async def events(key: str):
        manager.current(key)

        async def stream():
            previous = None
            while True:
                job = manager.current(key)
                event = job["event_id"]
                if event != previous:
                    yield f"id: {event}\ndata: {json.dumps(job)}\n\n"
                    previous = event
                if job["state"] not in tts_installer.ACTIVE:
                    return
                await asyncio.sleep(0.4)

        return StreamingResponse(stream(), media_type="text/event-stream")

    @app.delete("/api/models/jobs/{key}")
    async def cancel(key: str):
        return manager.cancel(key)

    @app.post("/api/models/jobs/{key}/resume", status_code=202)
    async def resume(key: str, options: Options | None = None):
        j = manager.current(key)
        opts = options or Options(mirror=j["mirror"])
        return manager.start(j["engine_id"], opts.mirror, opts.address(), key)

    @app.post("/api/models/ffmpeg/install")
    async def install_ffmpeg(options: Options = Options()):
        return await ffmpeg_installer.install(store, options.mirror, options.address())

    @app.post("/api/models/{engine}/install", status_code=202)
    async def install(engine: str, options: Options = Options()):
        return manager.start(engine, options.mirror, options.address())

    @app.post("/api/models/{engine}/adopt")
    async def adopt(engine: str):
        with reg.exclusive(store, engine):
            return reg.stage(store, engine, reg.EXTERNAL[engine].resolve(), "external")

    @app.post("/api/models/{engine}/test")
    async def test(engine: str, sample: Sample):
        async with lock:
            with reg.exclusive(store, engine):
                try:
                    await tts.verify(
                        store, worker, engine, sample.character_id, sample.voice_id
                    )
                except BaseException:
                    await worker.unload()
                    raise
        return {"sample": f"/api/models/{engine}/sample"}

    @app.get("/api/models/{engine}/sample")
    def sample(engine: str):
        reg.manifest(engine)
        path = store.base / "tmp" / f"{engine}-sample.wav"
        require(path.is_file(), "请先完成试音", 404)
        return FileResponse(path, media_type="audio/wav")

    @app.post("/api/models/{engine}/activate")
    async def activate(engine: str):
        def change(settings):
            if engine != "manual":
                reg.verified(store, engine)
            settings.default_engine = engine
            settings.tts.default_selected = True

        if engine == "manual":
            return store.update_settings(change)
        with reg.exclusive(store, engine):
            return store.update_settings(change)

    @app.post("/api/models/{engine}/unload")
    async def unload(engine: str):
        require(not lock.locked(), "正在使用，请稍后重试", 409)
        async with lock:
            with reg.exclusive(store, engine):
                if worker.name == engine:
                    await worker.unload()
        return {"ok": True}

    @app.delete("/api/models/{engine}")
    async def remove(engine: str, pending: bool = False):
        with reg.exclusive(store, engine):
            if worker.name == engine:
                require(not lock.locked(), "正在使用，请稍后重试", 409)
                async with lock:
                    await worker.unload()
            await asyncio.to_thread(tts_installer.remove, store, engine, pending)
        return {"ok": True}

    return manager
