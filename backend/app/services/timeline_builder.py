import math
import shutil
import tempfile
import time
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi import HTTPException

from ..store import require, uid
from . import tts
from .audio import SR


def envelope(samples, start, hop):
    # Align every analysis window to the global frame clock.
    first = math.ceil(start / hop)
    stop = math.ceil((start + len(samples)) / hop)
    raw = []
    half = round(SR * 0.021)
    for frame in range(first, stop):
        center = frame * hop + hop // 2 - start
        seg = samples[max(0, center - half) : center + half]
        raw.append(float(np.sqrt(np.mean(seg**2))) if len(seg) else 0.0)
    raw = np.array(raw)
    voiced = raw[raw > 0.006]
    scale = max(0.02, float(np.percentile(voiced, 92)) if voiced.size else 0.1)
    cur = 0
    result = []
    for value in np.clip((raw - 0.007) / (scale - 0.007), 0, 1) ** 0.72:
        alpha = 0.75 if value > cur else 0.45
        cur += (float(value) - cur) * (1 - (1 - alpha) ** (30 * hop / SR))
        if cur < 0.03:
            cur = 0
        result.append(round(cur, 4))
    return result


def build(store, project, strict=True):
    base = store.path("projects", project.id).parent
    fps = project.stage.fps
    hop = SR // fps
    start = project.intro_ms * 48
    segments = []
    fp = None
    if project.engine_id in tts.registry.ENGINES and any(
        line.audio_source == "tts" for line in project.lines
    ):
        try:
            _, fp = tts.registry.verified(store, project.engine_id)
        except HTTPException:
            if strict:
                raise
    if project.engine_id == "http_api" and any(
        line.audio_source == "tts" for line in project.lines
    ):
        config = store.read("settings").http_api
        if config or strict:
            fp = tts.http_api.fingerprint(config)
    build_id = uid()
    destination = base / "builds" / build_id
    with tempfile.TemporaryDirectory(dir=store.base / "tmp") as tmp:
        with sf.SoundFile(
            Path(tmp) / "dialogue.wav", "w", samplerate=SR, channels=1, subtype="PCM_16"
        ) as out:

            def silence(count):
                while count:
                    n = min(SR, count)
                    out.write(np.zeros(n, dtype="float32"))
                    count -= n

            silence(start)
            for index, line in enumerate(project.lines):
                file = base / "imports" / f"{line.import_sha256}.wav"
                ok = (
                    line.audio_source == "manual"
                    and line.import_sha256
                    and file.exists()
                )
                if fp and line.audio_source == "tts":
                    try:
                        dest, _ = tts.resolve(store, project, line, fp)
                        file = dest / "audio.wav"
                        ok = tts.valid(dest)
                    except HTTPException:
                        if strict:
                            raise
                if ok:
                    audio, sr = sf.read(file, dtype="float32")
                    require(sr == SR and audio.ndim == 1, "无效的台词音频")
                else:
                    require(
                        not strict, f"第 {index + 1} 行缺少音频，请先上传或合成", 422
                    )
                    audio = np.zeros(SR, dtype="float32")
                end = start + len(audio)
                require(end < SR * 3600, "工程超过一小时", 413)
                segments.append(
                    {
                        "line_id": line.id,
                        "speaker": line.speaker,
                        "start_sample": start,
                        "end_sample": end,
                        "emotion": line.emotion,
                        "mouth_curve": envelope(audio, start, hop),
                        "ready": bool(ok),
                    }
                )
                out.write(audio)
                silence(line.pause_after_ms * 48)
                start = end + line.pause_after_ms * 48
            silence(project.outro_ms * 48)
            total = out.tell()
        require(total > 0 and segments, "请先添加台词", 422)
        result = {
            "schema_version": 1,
            "build_id": build_id,
            "sample_rate": SR,
            "fps": fps,
            "total_samples": total,
            "total_frames": math.ceil(total / hop),
            "segments": segments,
        }
        import json

        (Path(tmp) / "timeline.json").write_text(json.dumps(result), encoding="utf8")
        destination.parent.mkdir(exist_ok=True)
        Path(tmp).rename(destination)
    if not strict:
        # Bound preview storage. Exports have independent snapshot files.
        previews = sorted(
            destination.parent.glob("*/preview"), key=lambda p: p.parent.name
        )
        for marker in previews:
            if marker.exists() and time.time() - marker.stat().st_mtime > 3600:
                shutil.rmtree(marker.parent, ignore_errors=True)
        (destination / "preview").touch()
    return result
