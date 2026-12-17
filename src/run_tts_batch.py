import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch

SOVITS_ROOT = Path("/root/workspace/gpt-sovits-v5")
SOURCE_DIR = SOVITS_ROOT / "src"
DEVICE = torch.device("cuda:0")
MIB = 1024**2


def main():
    parser = argparse.ArgumentParser(description="Batch synthesize script lines with GPT-SoVITS V5 Turbo.")
    parser.add_argument("--script", type=Path, required=True, help="Path to test_script.json")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory for wav files and manifest")
    parser.add_argument("--only", nargs="*", help="Optional line IDs to synthesize")
    parser.add_argument("--ref-override", action="append", default=[], help="speaker=wav_path|prompt_text")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    script_data = json.loads(args.script.read_text(encoding="utf-8"))
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    characters = script_data["characters"]
    for item in args.ref_override:
        speaker_part, rest = item.split("=", 1)
        ref_path, ref_prompt = rest.split("|", 1)
        characters[speaker_part]["reference_audio"] = ref_path
        characters[speaker_part]["reference_prompt"] = ref_prompt

    lines = script_data["lines"]
    if args.only:
        only_set = set(args.only)
        lines = [line for line in lines if line["id"] in only_set]

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is required.")

    os.chdir(SOURCE_DIR)
    sys.path[:0] = [str(SOURCE_DIR), str(SOURCE_DIR / "GPT_SoVITS")]
    from TTS_infer_pack.TTS import TTS, TTS_Config

    t0 = time.perf_counter()
    config = dict(TTS_Config.default_configs["v5turbo"], device=str(DEVICE), is_half=True)
    pipeline = TTS({"custom": config})
    torch.cuda.synchronize(DEVICE)
    print(f"[GPT-SoVITS V5 Turbo] Loaded on {torch.cuda.get_device_name(DEVICE)} in {time.perf_counter() - t0:.2f}s")

    manifest_path = out_dir / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        manifest = {"title": script_data["title"], "pause_ms": script_data.get("pause_ms", 350), "items": {}}

    for idx, line in enumerate(lines):
        char = characters[line["speaker"]]
        ref_path = Path(char["reference_audio"]).resolve(strict=True)
        ref_dur = sf.info(ref_path).duration
        if not 3 <= ref_dur <= 10:
            raise ValueError(f"Reference audio {ref_path} duration {ref_dur:.2f}s not in [3, 10]s")

        request = {
            "text": line["text"],
            "text_lang": "all_zh",
            "ref_audio_path": str(ref_path),
            "prompt_text": char["reference_prompt"],
            "prompt_lang": "all_zh",
            "batch_size": 1,
            "sample_steps": 4,
            "cfg_rate": 0.0,
            "use_cuda_graph": False,
            "use_flash_attention": False,
            "seed": args.seed + idx,
        }

        t_start = time.perf_counter()
        [(sample_rate, waveform)] = list(pipeline.run(request))
        torch.cuda.synchronize(DEVICE)
        elapsed = time.perf_counter() - t_start

        if waveform.ndim != 1 or not waveform.size or not np.isfinite(waveform).all():
            raise RuntimeError(f"Invalid waveform generated for {line['id']}")

        wav_path = out_dir / f"{line['id']}_{line['speaker']}.wav"
        sf.write(wav_path, waveform, sample_rate, subtype="PCM_16")
        duration = waveform.size / sample_rate

        print(
            f"  -> {line['id']} ({char['name']}, emotion={line['emotion'] or 'default'}): "
            f"{duration:.2f}s audio in {elapsed:.2f}s (RTF={elapsed / duration:.2f}) -> {wav_path.name}"
        )

        manifest["items"][line["id"]] = {
            "id": line["id"],
            "speaker": line["speaker"],
            "speaker_name": char["name"],
            "emotion": line["emotion"],
            "emotion_label": line.get("emotion_label"),
            "text": line["text"],
            "wav_path": str(wav_path),
            "sample_rate": sample_rate,
            "duration_sec": round(duration, 3),
            "reference_audio": str(ref_path),
        }

    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Peak CUDA memory: {torch.cuda.max_memory_allocated(DEVICE) / MIB:.0f} MiB allocated / "
        f"{torch.cuda.max_memory_reserved(DEVICE) / MIB:.0f} MiB reserved"
    )


if __name__ == "__main__":
    main()
