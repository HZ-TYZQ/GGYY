"""Build clean, allowlisted Windows x64 and Linux x64 release packages for GGYY Live2D Studio V1."""

import argparse
import hashlib
import json
import re
import tarfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

COMMON_FILES = [
    ".env.example",
    "LICENSE",
    "data/.gitkeep",
    "docs/DELIVERY_GUIDE.md",
    "docs/THIRD_PARTY_NOTICES.md",
    "backend/pyproject.toml",
    "backend/backend.lock",
    "backend/bootstrap_manifest.json",
]

PLATFORM_FILES = {
    "windows-x64": [
        "start.bat",
        "scripts/bootstrap.ps1",
        "scripts/install_tts.bat",
    ],
    "linux-x64": [
        "start.sh",
        "scripts/bootstrap.sh",
        "scripts/install_tts.sh",
    ],
}

TARGETS = {"windows-x64": ("win32", "x86_64"), "linux-x64": ("linux", "x86_64")}
REQUIRED_MANIFESTS = {"gpt_sovits_v5", "indextts_25", "voxcpm2", "ffmpeg"}


def validate_targets(name, spec):
    variants = spec.get("variants", [])
    for target, pair in TARGETS.items():
        matches = [v for v in variants if (v["platform"], v["arch"]) == pair]
        if len(matches) != 1:
            raise RuntimeError(f"{name} 缺少唯一的 {target} 安装清单")
        variant = matches[0]
        if name == "ffmpeg":
            suffix = ".exe" if pair[0] == "win32" else ""
            files = {i["target"] for i in variant["files"]}
            if not {"ffmpeg" + suffix, "ffprobe" + suffix, "FFMPEG-LICENSE.txt"} <= files:
                raise RuntimeError(f"{name} 缺少 {target} 工具或许可文件")
        elif set(variant.get("locks", {})) != {"torch", "pypi"}:
            raise RuntimeError(f"{name} 缺少 {target} 依赖锁")
    if name != "ffmpeg":
        for channel in ("torch", "pypi"):
            if len({v["locks"][channel]["sha256"] for v in variants}) < len(TARGETS):
                raise RuntimeError(f"{name} 需要分别锁定各平台的 {channel} 依赖")


EXECUTABLE_PATHS = {
    "start.sh",
    "scripts/bootstrap.sh",
    "scripts/install_tts.sh",
}

FORBIDDEN_PATTERNS = [
    re.compile(r"(^|/)DEEPSEEK_API_KEY$", re.IGNORECASE),
    re.compile(r"API_KEY", re.IGNORECASE),
    re.compile(r"(^|/)\.env(\..+)?$", re.IGNORECASE),
    re.compile(r"(^|/)Legacy(/|$)", re.IGNORECASE),
    re.compile(r"(^|/)\.venv(/|$)"),
    re.compile(r"(^|/)node_modules(/|$)"),
    re.compile(r"(^|/)__pycache__(/|$)"),
    re.compile(r"\.(pyc|pyo|moc3|wav|mp3|flac|mp4|webm|mov|pth|pt|ckpt|safetensors|onnx)$", re.IGNORECASE),
]

FLOATING_URL_RE = re.compile(r"/resolve/(main|master|HEAD)/")


def sha256_file(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def validate_repo_for_release():
    # 1. Frontend three entries + Cubism Core
    dist = ROOT / "frontend/dist"
    for entry in ("index.html", "render-stage.html", "slot.html", "live2dcubismcore.min.js"):
        target = dist / entry
        if not target.is_file() or target.stat().st_size == 0:
            raise RuntimeError(f"缺少前端构建产物: frontend/dist/{entry}")

    # 2. Bootstrap manifest matches backend.lock
    boot = json.loads((ROOT / "backend/bootstrap_manifest.json").read_bytes())
    lock_path = ROOT / boot["backend_lock"]["path"]
    if sha256_file(lock_path) != boot["backend_lock"]["sha256"]:
        raise RuntimeError("backend/backend.lock 摘要与 bootstrap_manifest.json 不一致")

    # 3. Engine & tool manifests: zero floating revisions, every lockfile digest verified
    reg_dir = ROOT / "backend/engine_registry"
    missing = REQUIRED_MANIFESTS - {p.stem for p in reg_dir.glob("*.json")}
    if missing:
        raise RuntimeError(f"缺少发布清单 {sorted(missing)}")
    for manifest_path in sorted(reg_dir.glob("*.json")):
        raw_text = manifest_path.read_text(encoding="utf-8")
        if FLOATING_URL_RE.search(raw_text):
            raise RuntimeError(f"{manifest_path.name} 包含浮动分支 URL (main/master/HEAD)")
        spec = json.loads(raw_text)
        validate_targets(manifest_path.stem, spec)
        if spec.get("tool_id") == "ffmpeg":
            for v in spec["variants"]:
                for item in v["files"]:
                    if item["size"] <= 0 or not re.fullmatch("[a-f0-9]{64}", item["sha256"]):
                        raise RuntimeError("FFmpeg 文件摘要或大小无效")
            continue
        if not spec.get("variants") or not spec.get("artifacts"):
            raise RuntimeError(f"{manifest_path.name} 缺少已锁定的 variants 或 artifacts")
        for v in spec["variants"]:
            for lock in v["locks"].values():
                lp = reg_dir / lock["path"]
                if not lp.is_file() or lp.stat().st_size != lock["size"] or sha256_file(lp) != lock["sha256"]:
                    raise RuntimeError(f"{manifest_path.name} 依赖锁校验失败: {lock['path']}")


def collect_allowlist(target: str) -> list[str]:
    rel_paths = set(COMMON_FILES) | set(PLATFORM_FILES[target])
    for path in sorted((ROOT / "backend/app").rglob("*.py")):
        rel_paths.add(path.relative_to(ROOT).as_posix())
    for path in sorted((ROOT / "backend/engine_registry").iterdir()):
        if path.is_file() and path.suffix in {".json", ".lock"}:
            rel_paths.add(path.relative_to(ROOT).as_posix())
    for path in sorted((ROOT / "frontend/dist").rglob("*")):
        if path.is_file():
            rel_paths.add(path.relative_to(ROOT).as_posix())

    ordered = sorted(rel_paths)
    for rel in ordered:
        if rel != ".env.example":
            for pat in FORBIDDEN_PATTERNS:
                if pat.search(rel):
                    raise RuntimeError(f"发布白名单拦截到禁止打包的路径: {rel}")
        full = ROOT / rel
        if not full.is_file():
            raise RuntimeError(f"缺少发布文件: {rel}")
        if full.is_symlink():
            raise RuntimeError(f"拒绝打包符号链接文件: {rel}")
    return ordered


def build_zip(archive_path: Path, prefix: str, files: list[str]):
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in files:
            src = ROOT / rel
            info = zipfile.ZipInfo(f"{prefix}/{rel}")
            info.compress_type = zipfile.ZIP_DEFLATED
            mode = 0o755 if rel in EXECUTABLE_PATHS else 0o644
            info.external_attr = (mode & 0xFFFF) << 16
            data = src.read_bytes()
            if rel.endswith(".bat") or rel.endswith(".ps1"):
                text = data.decode("utf-8").replace("\r\n", "\n").replace("\n", "\r\n")
                data = text.encode("utf-8")
            zf.writestr(info, data)


def build_tar_gz(archive_path: Path, prefix: str, files: list[str]):
    with tarfile.open(archive_path, "w:gz") as tf:
        for rel in files:
            src = ROOT / rel
            ti = tf.gettarinfo(str(src), arcname=f"{prefix}/{rel}")
            ti.uid = 0
            ti.gid = 0
            ti.uname = "root"
            ti.gname = "root"
            ti.mode = 0o755 if rel in EXECUTABLE_PATHS else 0o644
            with src.open("rb") as f:
                tf.addfile(ti, f)


def build_all(output_dir: Path, version: str) -> dict:
    validate_repo_for_release()
    output_dir.mkdir(parents=True, exist_ok=True)
    packages = []

    for target, ext, builder in [
        ("windows-x64", ".zip", build_zip),
        ("linux-x64", ".tar.gz", build_tar_gz),
    ]:
        prefix = f"GGYY-Live2D-Studio-{version}-{target}"
        archive_path = output_dir / (prefix + ext)
        files = collect_allowlist(target)
        builder(archive_path, prefix, files)
        packages.append(
            {
                "target": target,
                "filename": archive_path.name,
                "size_bytes": archive_path.stat().st_size,
                "sha256": sha256_file(archive_path),
                "file_count": len(files),
            }
        )

    sums_lines = [f"{pkg['sha256']}  {pkg['filename']}" for pkg in packages]
    (output_dir / "SHA256SUMS.txt").write_text("\n".join(sums_lines) + "\n", encoding="utf-8")
    manifest = {
        "schema_version": 1,
        "version": version,
        "built_at": datetime.now(UTC).isoformat(),
        "packages": packages,
    }
    (output_dir / "release_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return manifest


def main():
    parser = argparse.ArgumentParser(description="构建 GGYY Live2D Studio V1 跨平台发行包")
    parser.add_argument("--output-dir", default=str(ROOT / "dist_release"))
    parser.add_argument("--version", default="v1.0.0")
    args = parser.parse_args()
    manifest = build_all(Path(args.output_dir).resolve(), args.version)
    print(json.dumps(manifest, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
