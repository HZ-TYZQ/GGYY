"""Studio JSON-to-audio adapter. No local voice or file information is transmitted."""

import asyncio
import json

import httpx
from fastapi import HTTPException

from ..store import require
from .audio import normalize, sha

MAX_BYTES = 32 * 1024**2


def fingerprint(config):
    require(config is not None, "请在系统设置中配置 HTTP 配音服务", 409)
    return sha(config.model_dump_json().encode())


def resolve(store, p, line, fp):
    config = store.read("settings").http_api
    require(fingerprint(config) == fp, "配音服务配置已更改，请重新确认", 409)
    require(
        line.text and not line.inference and not line.voice_emotion,
        "请填写台词并使用支持的推理参数",
        422,
    )
    payload = dict(
        model=config.model,
        text=line.text,
        language=line.text_lang,
        seed=line.seed,
        voice=config.left_voice
        if line.speaker == p.cast.left.character_id
        else config.right_voice,
    )
    key = sha(
        json.dumps(
            ["http-v1", fp, payload], sort_keys=True, ensure_ascii=False
        ).encode()
    )
    return store.path("projects", p.id).parent / "audio_cache" / key, payload


async def synthesize(endpoint, payload):
    try:
        async with (
            asyncio.timeout(120),
            httpx.AsyncClient(
                trust_env=False, follow_redirects=False, timeout=60
            ) as client,
        ):
            async with client.stream(
                "POST",
                endpoint,
                json=payload,
                headers={"Accept": "audio/*", "Accept-Encoding": "identity"},
            ) as response:
                require(
                    response.is_success,
                    f"配音服务返回 HTTP {response.status_code}，请检查接口和模型",
                    502,
                )
                mime = response.headers.get("content-type", "").split(";")[0].lower()
                require(
                    mime.startswith("audio/") or mime == "application/octet-stream",
                    "配音服务未返回音频",
                    502,
                )
                require(
                    response.headers.get("content-encoding", "identity") == "identity",
                    "配音服务返回了不支持的压缩格式",
                    502,
                )
                size = response.headers.get("content-length")
                require(
                    not size or (size.isdigit() and int(size) <= MAX_BYTES),
                    "配音服务返回的文件超过 32 MiB",
                    502,
                )
                raw = bytearray()
                async for part in response.aiter_bytes(65536):
                    require(
                        len(raw) + len(part) <= MAX_BYTES,
                        "配音服务返回的文件超过 32 MiB",
                        502,
                    )
                    raw.extend(part)
        return await asyncio.to_thread(normalize, bytes(raw))
    except (TimeoutError, httpx.TimeoutException):
        raise HTTPException(504, "配音服务请求超时")
    except (httpx.HTTPError, httpx.InvalidURL):
        raise HTTPException(502, "无法连接配音服务，请检查服务地址和网络")
