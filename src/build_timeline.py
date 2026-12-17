import json
import math
from pathlib import Path

import numpy as np
import soundfile as sf

TTS_DIR = Path("/root/Projects/GGYY_LLMLive2D/src/tts_outputs")
OUT_TIMELINE = Path("/root/Projects/GGYY_LLMLive2D/src/render_verify/timeline.json")
OUT_AUDIO = TTS_DIR / "full_dialogue_synced.wav"

FPS = 30
SR = 48000
INTRO_SEC = 0.5
PAUSE_SEC = 0.40
OUTRO_SEC = 0.8

LINE_ORDER = ["line_01", "line_02", "line_03", "line_04", "line_05", "line_06"]

# Emotion -> Live2D expressions & direct parameter overlays
EMOTION_MAP = {
    "guanguan": {
        None: {"expressionFiles": [], "params": {}},
        "happy": {
            "expressionFiles": [
                "/live2D/test_custom_model/expressions/Param3.exp3.json",  # 星星眼
                "/live2D/test_custom_model/expressions/Param.exp3.json",   # 脸红
            ],
            "params": {"ParamMouthForm": 0.9, "ParamRb": 0.5, "ParamLb": 0.5},
        },
        "surprised": {
            "expressionFiles": [
                "/live2D/test_custom_model/expressions/Param10.exp3.json",
            ],
            "params": {
                "ParamRzj": 1.0,
                "ParamLzj": 1.0,
                "ParamRb": 0.95,
                "ParamLb": 0.95,
                "ParamMouthForm": -0.35,
            },
        },
        "sad": {
            "expressionFiles": [
                "/live2D/test_custom_model/expressions/Param6.exp3.json",  # 泪汪汪
                "/live2D/test_custom_model/expressions/Param.exp3.json",   # 微红委屈
            ],
            "params": {"ParamRb": -0.95, "ParamLb": -0.95, "ParamMouthForm": -0.75},
        },
    },
    "yingying": {
        None: {"expressionFiles": [], "params": {}},
        "angry": {
            "expressionFiles": [
                "/live2D/yumi/黑脸.exp3.json",
                "/live2D/yumi/歪嘴.exp3.json",
            ],
            "params": {
                "ParamBrowLY": -0.9,
                "ParamBrowRY": -0.9,
                "ParamBrowLAngle": -18.0,
                "ParamBrowRAngle": -18.0,
                "ParamMouthForm": -0.6,
            },
        },
        "happy": {
            "expressionFiles": [
                "/live2D/yumi/星星眼.exp3.json",
                "/live2D/yumi/猫猫嘴.exp3.json",
            ],
            "params": {"ParamMouthForm": 0.8},
        },
    },
}


def compute_mouth_curve(wav: np.ndarray, sr: int, n_frames: int) -> list[float]:
    """Compute smooth 0..1 lip-sync envelope aligned to exact frame centers."""
    hop = sr / FPS
    win = int(sr * 0.042)  # 42ms analysis window
    raw = np.zeros(n_frames, dtype=np.float64)
    for f in range(n_frames):
        center = int(round((f + 0.5) * hop))
        lo = max(0, center - win // 2)
        hi = min(len(wav), center + win // 2)
        if hi > lo:
            seg = wav[lo:hi]
            raw[f] = float(np.sqrt(np.mean(seg * seg)))

    # Normalize using robust 92nd percentile so speech opens mouth naturally
    active = raw[raw > 0.006]
    scale = float(np.percentile(active, 92)) if active.size > 0 else 0.1
    scale = max(scale, 0.02)

    norm = np.clip((raw - 0.007) / (scale - 0.007), 0.0, 1.0)
    # Apply slight gamma so mid-volume syllables read clearly
    norm = np.power(norm, 0.72)

    # Smooth attack/release
    out = []
    cur = 0.0
    for v in norm:
        alpha = 0.75 if v > cur else 0.45
        cur = cur + (float(v) - cur) * alpha
        if cur < 0.03:
            cur = 0.0
        out.append(round(min(1.0, cur), 4))
    return out


def blink_value(t: float, offset: float, period: float) -> float:
    phase = (t + offset) % period
    if phase < 0.07:
        return 1.0 - (phase / 0.07)
    if phase < 0.15:
        return (phase - 0.07) / 0.08
    return 1.0


def main():
    manifest = json.loads((TTS_DIR / "manifest.json").read_text(encoding="utf-8"))
    items = manifest["items"]

    audio_chunks = [np.zeros(int(round(INTRO_SEC * SR)), dtype=np.float32)]
    segments = []
    cur_sample = len(audio_chunks[0])

    for i, line_id in enumerate(LINE_ORDER):
        item = items[line_id]
        wav, sr = sf.read(item["wav_path"], dtype="float32")
        if wav.ndim > 1:
            wav = wav.mean(axis=1)
        if sr != SR:
            raise ValueError(f"Expected {SR}Hz, got {sr}Hz for {line_id}")

        start_sec = cur_sample / SR
        dur_sec = len(wav) / SR
        end_sec = start_sec + dur_sec

        n_seg_frames = max(1, int(math.ceil(dur_sec * FPS)))
        mouth_curve = compute_mouth_curve(wav, SR, n_seg_frames)

        segments.append({
            "id": line_id,
            "speaker": item["speaker"],
            "speaker_name": item["speaker_name"],
            "emotion": item["emotion"],
            "text": item["text"],
            "start_sec": round(start_sec, 4),
            "end_sec": round(end_sec, 4),
            "mid_frame": int(round((start_sec + dur_sec * 0.45) * FPS)),
            "mouth_curve": mouth_curve,
        })

        audio_chunks.append(wav)
        cur_sample += len(wav)

        if i < len(LINE_ORDER) - 1:
            pause = np.zeros(int(round(PAUSE_SEC * SR)), dtype=np.float32)
            audio_chunks.append(pause)
            cur_sample += len(pause)

    audio_chunks.append(np.zeros(int(round(OUTRO_SEC * SR)), dtype=np.float32))
    full_audio = np.concatenate(audio_chunks)
    sf.write(OUT_AUDIO, full_audio, SR, subtype="PCM_16")

    total_sec = len(full_audio) / SR
    total_frames = int(round(total_sec * FPS))

    frames = []
    for f in range(total_frames):
        t = f / FPS
        active_seg = None
        for seg in segments:
            if seg["start_sec"] <= t < seg["end_sec"]:
                active_seg = seg
                break

        # Default idle states (strictly neutral when no emotion specified!)
        left_exp = EMOTION_MAP["guanguan"][None]
        right_exp = EMOTION_MAP["yingying"][None]
        left_mouth = 0.0
        right_mouth = 0.0

        # Subtle idle breathing & natural blink
        left_breath = round(0.5 + 0.5 * math.sin(t * 1.7), 4)
        right_breath = round(0.5 + 0.5 * math.sin(t * 1.55 + 1.1), 4)
        left_blink = round(blink_value(t, 0.9, 3.8), 4)
        right_blink = round(blink_value(t, 2.3, 4.3), 4)

        # Gentle conversational head pose
        left_hx = round(3.0 + 1.5 * math.sin(t * 0.8), 3)   # slightly turned toward partner
        left_hy = round(1.0 * math.sin(t * 1.1), 3)
        left_hz = round(1.5 * math.sin(t * 0.7), 3)

        right_hx = round(-3.5 + 1.5 * math.sin(t * 0.75 + 0.8), 3)
        right_hy = round(1.0 * math.sin(t * 1.0 + 0.5), 3)
        right_hz = round(-1.5 * math.sin(t * 0.65 + 0.6), 3)

        if active_seg is not None:
            local_f = min(len(active_seg["mouth_curve"]) - 1, max(0, int((t - active_seg["start_sec"]) * FPS)))
            m_val = active_seg["mouth_curve"][local_f]
            emo = active_seg["emotion"]

            if active_seg["speaker"] == "guanguan":
                left_exp = EMOTION_MAP["guanguan"].get(emo, EMOTION_MAP["guanguan"][None])
                left_mouth = m_val
                # Expressive head accent while speaking
                if emo == "happy":
                    left_hz = round(6.5 * math.sin(t * 2.8) + 4.0, 3)
                    left_hy = round(3.0 + 4.0 * m_val, 3)
                elif emo == "surprised":
                    left_hy = round(6.0 + 3.0 * m_val, 3)
                    left_hz = round(-5.0, 3)
                    left_blink = 1.0  # wide eyes when surprised
                elif emo == "sad":
                    left_hy = round(-8.0 - 2.0 * m_val, 3)
                    left_hz = round(-7.5, 3)
                else:
                    left_hy = round(2.5 * m_val, 3)
                # Partner looks attentively toward speaker
                right_hx = round(-9.0 + 1.2 * math.sin(t * 0.9), 3)
            else:
                right_exp = EMOTION_MAP["yingying"].get(emo, EMOTION_MAP["yingying"][None])
                right_mouth = m_val
                if emo == "angry":
                    right_hx = round(-11.0, 3)
                    right_hy = round(-4.0 + 4.5 * m_val, 3)
                    right_hz = round(4.5 * math.sin(t * 4.5), 3)
                else:
                    right_hx = round(-6.0 + 2.0 * math.sin(t * 1.4), 3)
                    right_hy = round(2.5 * m_val, 3)
                    right_hz = round(-2.5 * math.sin(t * 1.6), 3)
                # Partner looks attentively toward speaker
                left_hx = round(8.5 + 1.2 * math.sin(t * 0.9), 3)

        frames.append({
            "f": f,
            "line": active_seg["id"] if active_seg else None,
            "left": {
                "expressionFiles": left_exp["expressionFiles"],
                "params": left_exp["params"],
                "mouthOpen": left_mouth,
                "blink": left_blink,
                "breath": left_breath,
                "headX": left_hx,
                "headY": left_hy,
                "headZ": left_hz,
            },
            "right": {
                "expressionFiles": right_exp["expressionFiles"],
                "params": right_exp["params"],
                "mouthOpen": right_mouth,
                "blink": right_blink,
                "breath": right_breath,
                "headX": right_hx,
                "headY": right_hy,
                "headZ": right_hz,
            },
        })

    OUT_TIMELINE.parent.mkdir(parents=True, exist_ok=True)
    OUT_TIMELINE.write_text(
        json.dumps(
            {
                "fps": FPS,
                "total_frames": total_frames,
                "total_sec": round(total_sec, 3),
                "audio_path": str(OUT_AUDIO),
                "segments": [{k: v for k, v in s.items() if k != "mouth_curve"} for s in segments],
                "frames": frames,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"Built synced audio ({total_sec:.2f}s) and timeline ({total_frames} frames @ {FPS}fps):")
    for s in segments:
        print(f"  {s['id']} [{s['start_sec']:5.2f}s - {s['end_sec']:5.2f}s] mid_f={s['mid_frame']:3d} | {s['speaker_name']}({s['emotion'] or 'default'}): {s['text']}")


if __name__ == "__main__":
    main()
