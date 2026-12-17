import json
import os
from pathlib import Path
from threading import RLock
from typing import ClassVar

from fastapi import HTTPException
from filelock import FileLock
from pydantic import ValidationError

from .schemas import Character, Project, Settings, check_id, uid

ROOT = Path(__file__).resolve().parents[2]


def require(condition, message, status=400):
    if not condition:
        raise HTTPException(status, message)


def inside(base: Path, relative: str):
    require(
        "\\" not in relative
        and ":" not in relative
        and not relative.startswith("/")
        and ".." not in relative.split("/"),
        "路径越界",
    )
    path = base / relative
    require(path.resolve().is_relative_to(base.resolve()), "路径越界")
    return path


def atomic(path: Path, content: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name("." + uid() + ".tmp")
    try:
        with temp.open("xb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class Store:
    types: ClassVar = {
        "characters": Character,
        "projects": Project,
        "settings": Settings,
    }

    def __init__(self, base):
        self.base = Path(base).resolve()
        self.lock = RLock()
        for key in ["characters", "projects", "jobs", "exports", "tmp"]:
            (self.base / key).mkdir(parents=True, exist_ok=True)

    def path(self, kind, id=""):
        if kind == "settings":
            return self.base / "settings.json"
        try:
            check_id(id)
        except ValueError:
            raise HTTPException(400, "无效 ID")
        return inside(self.base, f"{kind}/{id}/{kind[:-1]}.json")

    def read(self, kind, id="", backup=False):
        path = self.path(kind, id)
        if backup:
            path = path.with_suffix(".bak")
        if not path.is_file() and kind == "settings" and not backup:
            return Settings()
        require(path.is_file(), "未找到数据", 404)
        try:
            raw = json.loads(path.read_bytes())
            require(isinstance(raw, dict), "数据损坏，请恢复上一版", 409)
            require(
                raw.get("schema_version", 1) == 1,
                "版本不兼容，禁止覆盖，请升级 Studio",
                409,
            )
            result = self.types[kind].model_validate(raw)
            require(kind == "settings" or result.id == id, "标识符不一致", 409)
            return result
        except (ValueError, ValidationError):
            raise HTTPException(409, "数据损坏，请恢复上一版")

    def catalog(self, kind):
        rows = []
        with self.lock:
            for path in sorted((self.base / kind).glob(f"*/{kind[:-1]}.json")):
                id = path.parent.name
                try:
                    rows.append(self.read(kind, id).model_dump())
                except HTTPException as e:
                    rows.append(
                        {
                            "id": id,
                            "error": e.detail,
                            "recoverable": path.with_suffix(".bak").exists()
                            and "损坏" in e.detail,
                        }
                    )
        return rows

    def update_settings(self, change):
        with self.lock, FileLock(self.base / "tmp/settings.lock", timeout=5):
            current = self.read("settings")
            change(current)
            return self.save("settings", current)

    def save(self, kind, obj, create=False):
        with self.lock:
            id = getattr(obj, "id", "")
            path = self.path(kind, id)
            if create:
                require(
                    not any(
                        x.name.casefold() == id.casefold() and x != path.parent
                        for x in path.parent.parent.iterdir()
                    ),
                    "名称冲突",
                    409,
                )
                require(not path.exists(), "ID 已存在", 409)
                obj = obj.model_copy(update={"revision": 1})
            else:
                current = self.read(kind, id)
                require(
                    current.revision == obj.revision,
                    "其他窗口已更新，请重新加载或另存为",
                    409,
                )
                obj = obj.model_copy(update={"revision": current.revision + 1})
            if kind == "projects":
                for slot in (obj.cast.left, obj.cast.right):
                    char = self.read("characters", slot.character_id)
                    for line in obj.lines:
                        if line.speaker != char.id:
                            continue
                        require(
                            not line.voice_preset or line.voice_preset in char.voices,
                            "音色不存在",
                            422,
                        )
                        if line.import_sha256:
                            require(
                                (
                                    path.parent
                                    / "imports"
                                    / f"{line.import_sha256}.wav"
                                ).is_file(),
                                "手动音频缺失",
                                422,
                            )
            if not create and path.exists():
                atomic(path.with_suffix(".bak"), path.read_bytes())
            atomic(path, obj.model_dump_json(indent=2).encode())
            return obj

    def restore(self, kind, id):
        with self.lock:
            path = self.path(kind, id)
            old = self.read(kind, id, True)
            try:
                rev = self.read(kind, id).revision
            except HTTPException as e:
                if "损坏" not in e.detail:
                    raise
                rev = old.revision + 1
            old.revision = rev + 1
            atomic(path, old.model_dump_json(indent=2).encode())
            return old

    def uses(self, id, voice=None):
        result = []
        for p in self.catalog("projects"):
            require("error" not in p, "请先恢复损坏的工程", 409)
            if not any(slot["character_id"] == id for slot in p["cast"].values()):
                continue
            if voice and not any(
                line["speaker"] == id and line["voice_preset"] == voice
                for line in p["lines"]
            ):
                continue
            result.append(p["title"])
        require(not result, "请先解除工程引用：" + "、".join(result), 409)
