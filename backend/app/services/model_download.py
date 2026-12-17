"""Pinned artifact retrieval. Remote responses never supply the trusted digest."""

import asyncio
import hashlib
import json
import os
import shutil
import time
from pathlib import Path

import httpx

from ..store import atomic, require

INDEXES = {
    "torch": {
        "global": "https://download.pytorch.org/whl/cu128",
        "cn": "https://mirrors.nju.edu.cn/pytorch/whl/cu128",
    },
    "pypi": {
        "global": "https://pypi.org/simple",
        "cn": [
            "https://pypi.tuna.tsinghua.edu.cn/simple",
            "https://mirrors.aliyun.com/pypi/simple",
        ],
    },
}
PYTHON_MIRRORS = {
    "global": None,
    "cn": "https://registry.npmmirror.com/-/binary/python-build-standalone",
}
PROBES = {
    "torch": ("/torch/", b"torch-2.9.1+cu128-cp312-cp312"),
    "pypi": ("/soundfile/", b"soundfile-0.14.0"),
}


def probe_marker(spec, channel):
    suffix, marker = PROBES[channel]
    if channel == "torch" and spec.get("variants"):
        v = spec["variants"][0]
        cp = "cp" + "".join(v["python"].split(".")[:2])
        marker = f"torch-{v['torch']}-{cp}-{cp}".encode()
    return suffix, marker


class Paused(Exception):
    pass


def url_list(entry):
    return [entry] if isinstance(entry, str) else list(entry)


def sources(urls, mode, preferred=None):
    return sorted(
        (k for k in urls if mode in ("auto", k)), key=lambda k: k != preferred
    )


def client(proxy=None):
    if proxy:
        try:
            address = httpx.URL(proxy)
            require(
                address.scheme in ("http", "https") and address.host, "代理地址无效"
            )
        except httpx.InvalidURL:
            require(False, "代理地址无效")
    return httpx.AsyncClient(
        proxy=proxy,
        trust_env=False,
        follow_redirects=True,
        timeout=30,
        headers={"Accept-Encoding": "identity"},
    )


async def probe(spec, mirror="auto", proxy=None):
    async def check(http, channel, group, url, marker):
        start = time.monotonic()
        reason = "目标版本不可用"
        try:
            async with asyncio.timeout(3):
                headers = {} if marker else {"Range": "bytes=0-511"}
                async with http.stream("GET", url, headers=headers) as response:
                    response.raise_for_status()
                    buf = bytearray()
                    async for chunk in response.aiter_bytes(2048):
                        buf.extend(chunk)
                        if (
                            not marker
                            or len(buf) > 2**20
                            or marker in buf.replace(b"%2B", b"+").replace(b"%2b", b"+")
                        ):
                            break
                    if marker:
                        ok = marker in buf.replace(b"%2B", b"+").replace(b"%2b", b"+")
                    else:
                        ok = (
                            bool(buf)
                            and "html"
                            not in response.headers.get("content-type", "").lower()
                            and not buf.lstrip().startswith(b"<")
                        )
                    if ok:
                        reason = None
        except TimeoutError:
            reason = "探测超时"
        except httpx.HTTPError:
            reason = "连接失败或文件不可用"
        return dict(
            channel=channel,
            source=group,
            latency_ms=round(1000 * (time.monotonic() - start)),
            error=reason,
        )

    async with client(proxy) as http:
        pending = []
        for channel, urls in INDEXES.items():
            suffix, marker = probe_marker(spec, channel)
            pending.extend(
                check(http, channel, k, url_list(urls[k])[0] + suffix, marker)
                for k in sources(urls, mirror)
            )
        for item in [
            spec.get("source_archive"),
            next((a for a in spec["artifacts"] if len(a["urls"]) > 1), None),
        ]:
            if item:
                pending.extend(
                    check(http, item["channel"], k, url_list(item["urls"][k])[0], None)
                    for k in sources(item["urls"], mirror)
                )
        results = await asyncio.gather(*pending)
        preferred = {}
        for result in sorted(results, key=lambda x: x["latency_ms"]):
            if not result["error"]:
                preferred.setdefault(result["channel"], result["source"])
        return dict(results=results, preferred=preferred)


def matches(path: Path, item):
    if not path.is_file() or path.stat().st_size != item["size"]:
        return False
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == item["sha256"]


def space(path, n):
    if shutil.disk_usage(path).free < n:
        raise Paused("磁盘空间不足，请释放空间后恢复")


async def download(http, item, folder, mirror, preferred, progress):
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / item["sha256"]
    if await asyncio.to_thread(matches, dest, item):
        return dest
    part = dest.with_suffix(".part")
    side = dest.with_suffix(".json")
    require(
        not any(file.is_symlink() for file in (dest, part, side)),
        "下载路径存在重定向",
        409,
    )
    size = item["size"]
    choices = sources(item["urls"], mirror, preferred)
    if not choices:
        raise Paused("所选来源没有该资源，请切换来源后恢复")
    reason = "网络中断，请检查连接后恢复"
    candidates = [
        (group, url)
        for group in choices
        for url in url_list(item["urls"][group])
    ]
    for group, url in candidates * 2:
        offset = part.stat().st_size if part.is_file() else 0
        try:
            meta = json.loads(side.read_bytes())
        except (OSError, ValueError):
            meta = {}
        if not (
            0 < offset < size
            and meta.get("source") == group
            and meta.get("url", url) == url
            and meta.get("etag")
        ):
            offset = 0
        headers = (
            {"Range": f"bytes={offset}-", "If-Range": meta["etag"]} if offset else {}
        )
        try:
            async with http.stream("GET", url, headers=headers) as response:
                if response.status_code == 416:
                    side.unlink(missing_ok=True)
                    continue
                response.raise_for_status()
                etag = response.headers.get("etag", "")
                if "html" in response.headers.get("content-type", "").lower():
                    reason = "来源返回错误页面，请切换来源"
                    continue
                if response.status_code == 206:
                    if response.headers.get(
                        "content-range"
                    ) != f"bytes {offset}-{size - 1}/{size}" or (
                        offset and meta["etag"] != etag
                    ):
                        side.unlink(missing_ok=True)
                        continue
                elif response.status_code == 200:
                    offset = 0
                else:
                    continue
                space(folder, size - offset)
                with part.open("ab" if offset else "wb") as out:
                    atomic(
                        side,
                        json.dumps(
                            dict(
                                source=group,
                                url=url,
                                etag=etag if not etag.startswith("W/") else "",
                            )
                        ).encode(),
                    )
                    async for chunk in response.aiter_bytes(256 * 1024):
                        if out.tell() + len(chunk) > size:
                            break
                        out.write(chunk)
                        progress(out.tell(), size)
                    else:
                        out.flush()
                        if out.tell() != size:
                            continue
                        if await asyncio.to_thread(matches, part, item):
                            out.close()
                            os.replace(part, dest)
                            side.unlink(missing_ok=True)
                            return dest
                reason = "资源长度或 SHA-256 不符，已隔离，请更换来源"
                os.replace(part, dest.with_suffix(".bad"))
                side.unlink(missing_ok=True)
        except httpx.HTTPError:
            continue
    raise Paused(reason)
