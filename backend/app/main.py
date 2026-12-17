import asyncio
import os
import secrets
import shutil
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from fastapi import Body, FastAPI, Form, HTTPException, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .instance import instance_id
from .schemas import Character, Project, Settings, Voice, check_id, uid
from .services import (
    cdp,
    character_scanner,
    ffmpeg_installer,
    models,
    render,
    script_parser,
    timeline_builder,
    tts,
)
from .services.audio import add_audio
from .services.demo import demo
from .store import ROOT, Store, inside, require


def create_app(data=None):
    store = Store(data or os.getenv("GGYY_DATA_DIR") or ROOT / "data")

    @asynccontextmanager
    async def lifespan(app):
        yield
        await installer.shutdown()
        await shutdown()
        await worker.unload()

    app = FastAPI(title="GGYY Studio", lifespan=lifespan)
    app.state.store = store
    token = secrets.token_urlsafe(32)
    port = os.getenv("GGYY_PORT", "8765")
    origins = {
        f"http://{host}:{p}"
        for host in ["localhost", "127.0.0.1"]
        for p in [port, "5173"]
    }
    hosts = {o.split("//")[1] for o in origins}
    if data is not None:
        hosts.add("testserver")

    @app.middleware("http")
    async def local(request, next_handler):
        headers = request.headers
        if headers.get("host") not in hosts or (
            headers.get("origin") and headers["origin"] not in origins
        ):
            return JSONResponse({"detail": "仅接受本机工作台请求"}, 403)
        if request.method not in ("GET", "HEAD") and not secrets.compare_digest(
            headers.get("x-studio-token", ""), token
        ):
            return JSONResponse({"detail": "会话失效，请刷新工作台"}, 403)
        response = await next_handler(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    def validation_errors(request, exc):
        # Pydantic includes the rejected input by default, potentially including credentials.
        return JSONResponse(
            {"detail": [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]}, 422
        )

    @app.exception_handler(ValueError)
    def bad_value(request, exc):
        return JSONResponse({"detail": "输入格式有误，请检查名称、路径或参数"}, 422)

    @app.get("/api/system/health")
    def health():
        return {
            "ready": True,
            "service": "ggyy-studio",
            "instance": instance_id(store.base),
        }

    @app.get("/api/session")
    def session():
        return {
            "token": token,
            "demo": (ROOT / "model/model.model3.json").exists()
            and (ROOT / "LLM_Live2D/public/live2D/yumi").exists(),
        }

    @app.get("/api/system/status")
    def status():
        ff = ffmpeg_installer.status(store)
        return {
            **ff,
            "browser": bool(cdp.browser_path()),
        }

    @app.get("/api/llm/status")
    def llm():
        return {"enabled": False, "status": "reserved_for_v2"}

    @app.post("/api/llm/suggest-emotions")
    def suggest():
        raise HTTPException(501, "V1 暂未启用")

    @app.get("/api/settings")
    def settings():
        return store.read("settings")

    @app.put("/api/settings")
    def save_settings(settings: Settings):
        def apply(current):
            require(settings.revision == current.revision, "设置已更新，请刷新", 409)
            require(
                settings.tts == current.tts
                and settings.default_engine == current.default_engine,
                "请通过模型中心修改引擎登记和默认项",
                422,
            )
            current.http_api = settings.http_api
            current.render, current.gpu_mode, current.mirror = (
                settings.render,
                settings.gpu_mode,
                settings.mirror,
            )

        return store.update_settings(apply)

    @app.post("/api/demo")
    def bootstrap():
        return demo(store)

    @app.get("/api/characters")
    def characters():
        return store.catalog("characters")

    @app.post("/api/characters")
    def add_character(
        name: str = Form(),
        directory: str = Form(""),
        entry: str = Form(""),
        archive: UploadFile | None = None,
    ):
        require(bool(directory) != bool(archive), "请选择模型目录或 ZIP 文件")
        require(not archive or archive.size <= 2 * 1024**3, "压缩包过大", 413)
        return character_scanner.import_model(
            store,
            name,
            Path(directory) if directory else None,
            archive.file if archive else None,
            entry,
        )

    @app.put("/api/characters/{id}")
    def edit(id: str, config: Character):
        with store.lock:
            c = store.read("characters", id)
            require(
                c.id == config.id and c.revision == config.revision,
                "角色配置已更新，请刷新",
                409,
            )
            for e in config.emotions.values():
                require(set(e.expression_files) <= set(c.expressions), "包含未知表情")
            for key in (
                "name",
                "mouth_param",
                "mouth_max",
                "emotions",
                "default_voice_id",
            ):
                setattr(c, key, getattr(config, key))
            require(
                not c.default_voice_id or c.default_voice_id in c.voices, "音色不存在"
            )
            return store.save("characters", c)

    @app.post("/api/characters/{id}/voices")
    def voice(
        id: str,
        file: UploadFile,
        name: str = Form(),
        prompt_text: str = Form(""),
        prompt_lang: str = Form("all_zh"),
        consent_confirmed: bool = Form(False),
    ):
        require(consent_confirmed, "请先确认参考声音使用权")
        require(file.size <= 32 * 1024**2, "参考音频过大", 413)
        with store.lock:
            c = store.read("characters", id)
            key = add_audio(
                store.path("characters", id).parent / "voices", file.file.read(), True
            )
            vid = uid()
            c.voices[vid] = Voice(
                name=name,
                prompt_text=prompt_text,
                prompt_lang=prompt_lang,
                reference_sha256=key,
                consent={
                    "confirmed": True,
                    "confirmed_at": datetime.now(UTC).isoformat(),
                },
            )
            if not c.default_voice_id:
                c.default_voice_id = vid
            return store.save("characters", c)

    @app.delete("/api/characters/{id}/voices/{vid}")
    def drop_voice(id: str, vid: str):
        with store.lock:
            c = store.read("characters", id)
            require(vid in c.voices, "音色不存在", 404)
            store.uses(id, vid)
            v = c.voices.pop(vid)
            if c.default_voice_id == vid:
                c.default_voice_id = next(iter(c.voices), None)
            saved = store.save("characters", c)
            if all(
                other.reference_sha256 != v.reference_sha256
                for other in c.voices.values()
            ):
                (
                    store.path("characters", id).parent
                    / "voices"
                    / f"{v.reference_sha256}.wav"
                ).unlink(missing_ok=True)
            return saved

    @app.delete("/api/characters/{id}")
    def drop(id: str):
        with store.lock:
            store.read("characters", id)
            store.uses(id)
            shutil.rmtree(store.path("characters", id).parent)
            return {"ok": True}

    @app.get("/api/characters/{id}/model/{asset:path}")
    def asset(id: str, asset: str):
        path = inside(store.path("characters", id).parent / "model", asset)
        require(
            path.is_file() and path.suffix.lower() in character_scanner.EXTENSIONS,
            "资源不存在",
            404,
        )
        return FileResponse(path)

    @app.get("/api/projects")
    def projects():
        return store.catalog("projects")

    @app.post("/api/projects")
    def create(project: Project, copy_from: str = ""):
        with store.lock:
            if copy_from:
                original = store.path("projects", copy_from).parent / "imports"
                if original.exists():
                    target = store.path("projects", project.id).parent / "imports"
                    require(not target.parent.exists(), "目标工程已存在", 409)
                    shutil.copytree(original, target)
            return store.save("projects", project, True)

    @app.get("/api/projects/{id}")
    def get(id: str):
        return store.read("projects", id)

    @app.post("/api/projects/{id}/restore")
    def restore(id: str):
        return store.restore("projects", id)

    @app.put("/api/projects/{id}")
    def update(id: str, project: Project):
        require(id == project.id, "工程 ID 不匹配")
        return store.save("projects", project)

    @app.post("/api/projects/{id}/parse")
    def parse(id: str, text: str = Body(embed=True)):
        p = store.read("projects", id)
        return script_parser.parse(
            text,
            [
                store.read("characters", s.character_id)
                for s in (p.cast.left, p.cast.right)
            ],
        )

    @app.get("/api/projects/{id}/text")
    def text(id: str):
        p = store.read("projects", id)
        return {
            "text": script_parser.serialize(
                p,
                {
                    s.character_id: store.read("characters", s.character_id)
                    for s in (p.cast.left, p.cast.right)
                },
            )
        }

    @app.post("/api/projects/{id}/audio")
    def upload(id: str, file: UploadFile):
        store.read("projects", id)
        require(file.size <= 64 * 1024**2, "文件过大", 413)
        return {
            "import_sha256": add_audio(
                store.path("projects", id).parent / "imports", file.file.read()
            )
        }

    @app.post("/api/projects/{id}/build")
    def prepare(id: str, revision: int):
        p = store.read("projects", id)
        require(p.revision == revision, "工程已修改，请刷新", 409)
        return timeline_builder.build(store, p, False)

    @app.get("/api/projects/{id}/builds/{build_id}/audio")
    def audio(id: str, build_id: str):
        path = inside(
            store.path("projects", id).parent,
            f"builds/{check_id(build_id)}/dialogue.wav",
        )
        require(path.is_file(), "音频不存在", 404)
        return FileResponse(path)

    lock = asyncio.Lock()
    worker = tts.register(app, store, lock)
    installer = models.register(app, store, lock, worker)
    shutdown = render.register(app, store, port, lock, worker.unload)
    dist = ROOT / "frontend/dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True))
    return app


app = create_app()
