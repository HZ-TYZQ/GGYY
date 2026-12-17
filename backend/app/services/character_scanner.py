import json
import os
import re
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path

from fastapi import HTTPException

from ..schemas import Character
from ..store import inside, require

MAX_FILES = 10000
MAX_BYTES = 8 * 1024**3
EXTENSIONS = {
    ".json",
    ".moc3",
    ".png",
    ".webp",
    ".jpeg",
    ".jpg",
    ".wav",
    ".mp3",
    ".ogg",
}


def validate_name(name):
    parts = name.replace("\\", "/").rstrip("/").split("/")
    for part in parts:
        require(
            part
            and part not in {".", ".."}
            and not part.endswith((" ", "."))
            and not re.search(r'[<>:"|?*#%\x00-\x1f]', part)
            and not re.match(
                r"^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", part, re.IGNORECASE
            ),
            "非法模型路径：" + name,
        )
    return "/".join(parts)


def unpack(archive, dest):
    seen = set()
    total = 0
    try:
        with zipfile.ZipFile(archive) as z:
            require(len(z.infolist()) <= MAX_FILES, "文件数量超限", 413)
            for item in z.infolist():
                name = validate_name(item.filename)
                require(name.casefold() not in seen, "压缩包内文件重名")
                seen.add(name.casefold())
                mode = stat.S_IFMT(item.external_attr >> 16)
                require(mode in (0, stat.S_IFREG, stat.S_IFDIR), "压缩包中不允许链接")
                require(not item.flag_bits & 1, "不支持加密文件")
                if item.is_dir():
                    continue
                require(total + item.file_size <= MAX_BYTES, "解压大小超限", 413)
                target = inside(dest, name)
                if target.suffix.lower() not in EXTENSIONS:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(item) as src, target.open("xb") as out:
                    while chunk := src.read(1024**2):
                        total += len(chunk)
                        require(total <= MAX_BYTES, "解压大小超限", 413)
                        out.write(chunk)
    except (
        zipfile.BadZipFile,
        FileExistsError,
        NotADirectoryError,
        IsADirectoryError,
        NotImplementedError,
    ):
        raise HTTPException(400, "压缩包损坏或路径冲突")


def read_json(path):
    try:
        require(path.stat().st_size <= 16 * 1024**2, "模型配置文件过大")
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
        require(isinstance(obj, dict), "无效配置：" + path.name)
        return obj
    except (ValueError, OSError):
        raise HTTPException(400, "无法解析 " + path.name)


def scan(folder, name, entry=None):
    files = {}
    folded = set()
    total = 0
    for file in folder.rglob("*"):
        require(not file.is_symlink() and not file.is_junction(), "模型中不允许链接")
        if not file.is_file() or file.suffix.lower() not in EXTENSIONS:
            continue
        rel = validate_name(file.relative_to(folder).as_posix())
        require(rel.casefold() not in folded, "模型文件重名")
        folded.add(rel.casefold())
        files[rel] = file
        total += file.stat().st_size
        require(len(files) <= MAX_FILES and total <= MAX_BYTES, "模型目录过大", 413)
    entries = sorted(n for n in files if n.endswith(".model3.json"))
    require(entries, "没有找到 .model3.json")
    if len(entries) > 1 and not entry:
        raise HTTPException(409, {"entries": entries})
    entry = entry or entries[0]
    require(entry in entries, "指定的模型入口不存在")
    model = read_json(files[entry])
    refs = model.get("FileReferences")
    require(
        isinstance(refs, dict)
        and refs.get("Moc")
        and isinstance(refs.get("Textures"), list)
        and refs["Textures"],
        "缺少 Moc 或 Textures",
    )

    def resource(value):
        require(isinstance(value, str), "资源引用格式错误")
        target = (Path(entry).parent / validate_name(value)).as_posix()
        require(target in files, "缺少资源：" + target)
        return files[target]

    moc = resource(refs["Moc"])
    with moc.open("rb") as f:
        require(f.read(4) == b"MOC3", "MOC3 文件无效")
    for texture in refs["Textures"]:
        resource(texture)
    for key in ["Physics", "Pose", "UserData", "DisplayInfo"]:
        if refs.get(key):
            resource(refs[key])
    for exp in refs.get("Expressions", []):
        resource(exp["File"])
    for motions in refs.get("Motions", {}).values():
        for motion in motions:
            resource(motion["File"])
            if motion.get("Sound"):
                resource(motion["Sound"])
    prefix = entry.removesuffix(".model3.json")
    char = Character(name=name, model_file="model/" + entry)
    for key in ("expressions", "motions"):
        suffix = ".exp3.json" if key == "expressions" else ".motion3.json"
        setattr(char, key, sorted("model/" + n for n in files if n.endswith(suffix)))
    vtube = files.get(prefix + ".vtube.json")
    if vtube:
        v = read_json(vtube)
        char.hotkeys = {
            h["File"]: h["Name"]
            for h in v.get("Hotkeys", [])
            if h.get("File") and h.get("Name")
        }
        for x in v.get("ParameterSettings", []):
            if x.get("OutputLive2D") == char.mouth_param:
                char.mouth_max = float(x["OutputRangeUpper"])
    cdi = (
        resource(refs["DisplayInfo"])
        if refs.get("DisplayInfo")
        else files.get(prefix + ".cdi3.json")
    )
    if cdi:
        char.parameters = {
            p["Id"]: p.get("Name", p["Id"])
            for p in read_json(cdi).get("Parameters", [])
        }
    for exp in char.expressions:
        for item in read_json(files[exp[6:]]).get("Parameters", []):
            if char.parameters and item["Id"] not in char.parameters:
                char.warnings.append(f"{exp} 未知参数 {item['Id']}")
    return Character.model_validate(char.model_dump()), files


def import_model(store, name, source=None, archive=None, entry=None):
    with tempfile.TemporaryDirectory(dir=store.base / "tmp") as tmp:
        stage = Path(tmp) / "character"
        dest = stage / "model"
        dest.mkdir(parents=True)
        if archive:
            unpack(archive, dest)
            children = list(dest.iterdir())
            if len(children) == 1 and children[0].is_dir():
                outer = Path(tmp) / "outer"
                dest.rename(outer)
                (outer / children[0].name).rename(dest)
            source = dest
        else:
            require(source and source.is_dir(), "本地目录不存在")
            source = source.resolve()
            require(not store.base.is_relative_to(source), "请选择具体的模型目录")
        try:
            char, files = scan(source, name, entry)
        except (ValueError, KeyError, AttributeError, TypeError):
            raise HTTPException(400, "模型配置结构有误")
        if not archive:
            for rel, src in files.items():
                target = dest / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, target)
        (stage / "character.json").write_text(
            char.model_dump_json(indent=2), encoding="utf8"
        )
        with store.lock:
            os.rename(stage, store.path("characters", char.id).parent)
        return char
