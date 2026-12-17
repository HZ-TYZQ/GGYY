import hashlib
import io
from math import gcd

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from ..store import atomic, require

SR = 48000


def sha(data):
    return hashlib.sha256(data).hexdigest()


def normalize(data: bytes, reference=False):
    try:
        with sf.SoundFile(io.BytesIO(data)) as f:
            require(
                f.format in ("WAV", "WAVEX", "FLAC", "MP3"), "只支持 WAV、MP3 或 FLAC"
            )
            require(
                f.channels <= 8 and 8000 <= f.samplerate <= 192000, "不支持的音频参数"
            )
            if reference:
                require(
                    3 * f.samplerate <= len(f) <= 10 * f.samplerate,
                    "参考音频须为 3–10 秒",
                )
            require(
                0 < len(f) <= 300 * f.samplerate and len(f) * f.channels <= 60000000,
                "单句音频过长或为空",
            )
            samples = f.read(dtype="float32", always_2d=True).mean(axis=1)
            rate = f.samplerate
    except (sf.LibsndfileError, ValueError):
        require(False, "无法解码音频")
    require(
        samples.size
        and np.isfinite(samples).all()
        and np.max(np.abs(samples)) > 1 / 32768,
        "音频为空、静音或无效",
    )
    if rate != SR:
        g = gcd(rate, SR)
        samples = resample_poly(samples, SR // g, rate // g)
    stream = io.BytesIO()
    sf.write(stream, np.clip(samples, -1, 1), SR, format="WAV", subtype="PCM_16")
    return stream.getvalue()


def add_audio(folder, data, reference=False):
    audio = normalize(data, reference)
    key = sha(audio)
    atomic(folder / (key + ".wav"), audio)
    return key
