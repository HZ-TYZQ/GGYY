"""Run under the selected engine's own interpreter, keeping stdout protocol-only."""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path


def load(engine, root, work):
    import torch

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA 不可用")
    if engine == "gpt_sovits_v5":
        # Upstream regenerates dictionaries next to its sources. Keep those writes private.
        src = work / "src"
        shutil.copytree(
            root / "src",
            src,
            ignore=shutil.ignore_patterns(
                ".git", "__pycache__", "pretrained_models", "G2PWModel"
            ),
        )
        for folder in ["GPT_SoVITS/pretrained_models", "GPT_SoVITS/text/G2PWModel"]:
            if os.name == "nt":
                shutil.copytree(root / "src" / folder, src / folder)
            else:
                (src / folder).symlink_to(
                    root / "src" / folder, target_is_directory=True
                )
        os.chdir(src)
        sys.path[:0] = [str(src), str(src / "GPT_SoVITS")]
        if os.name == "nt":
            # The upstream text modules import jieba_fast unconditionally. Its
            # Windows build needs a C++ toolchain. Use the compatible Python API.
            import jieba.posseg

            sys.modules.setdefault("jieba_fast", jieba)
            sys.modules.setdefault("jieba_fast.posseg", jieba.posseg)
        from TTS_infer_pack.TTS import TTS, TTS_Config

        config = TTS_Config(
            {
                "custom": dict(
                    TTS_Config.default_configs["v5turbo"], device="cuda:0", is_half=True
                )
            }
        )
        config.configs_path = str(work / "tts_infer.yaml")
        pipeline = TTS(config)

        def gpt(a):
            [(rate, wave)] = list(
                pipeline.run(
                    {
                        "text": a["text"],
                        "text_lang": a["text_lang"],
                        "ref_audio_path": a["reference"],
                        "prompt_text": a["prompt_text"],
                        "prompt_lang": a["prompt_lang"],
                        "batch_size": 1,
                        "sample_steps": 4,
                        "cfg_rate": 0.0,
                        "use_cuda_graph": False,
                        "use_flash_attention": False,
                        "seed": a["seed"],
                    }
                )
            )
            return rate, wave

        return gpt
    if engine == "voxcpm2":
        from voxcpm import VoxCPM

        if not torch.cuda.is_bf16_supported(including_emulation=False):
            raise RuntimeError("BF16 不可用")
        prior = torch.get_default_dtype()
        try:
            torch.set_default_dtype(torch.bfloat16)
            model = VoxCPM.from_pretrained(
                str(root / "models/VoxCPM2"),
                device="cuda:0",
                load_denoiser=False,
                local_files_only=True,
                optimize=False,
            )
        finally:
            torch.set_default_dtype(prior)

        def vox(a):
            torch.manual_seed(a["seed"])
            return model.tts_model.sample_rate, model.generate(
                text=a["text"],
                reference_wav_path=a["reference"],
                cfg_value=2.0,
                inference_timesteps=10,
            )

        return vox
    if engine == "indextts_25":
        import random

        source = (
            root / "src/indextts"
            if (root / "src/indextts").is_dir()
            else root / "indextts"
        )
        shutil.copytree(
            source,
            work / "src/indextts",
            ignore=shutil.ignore_patterns("__pycache__", "tagger_cache"),
        )
        os.chdir(work)
        sys.path.insert(0, str(work / "src"))
        from indextts.infer_v2_5 import IndexTTS2

        checkpoints = root / "checkpoints"
        pipeline = IndexTTS2(
            cfg_path=str(checkpoints / "config.yaml"),
            model_dir=str(checkpoints),
            device="cuda:0",
            use_bf16=torch.cuda.is_bf16_supported(including_emulation=False),
            use_cuda_kernel=False,
        )

        def index(a):
            import soundfile as sf

            random.seed(a["seed"])
            torch.manual_seed(a["seed"])
            torch.cuda.manual_seed_all(a["seed"])
            path = work / "index.wav"
            pipeline.infer(
                spk_audio_prompt=a["reference"],
                text=a["text"],
                lang="ZH",
                output_path=str(path),
                verbose=False,
            )
            wave, rate = sf.read(path, dtype="float32")
            path.unlink(missing_ok=True)
            return rate, wave

        return index
    raise ValueError("引擎未配置")


def main(work):
    pipe = os.fdopen(os.dup(1), "w", encoding="utf8")
    os.dup2(2, 1)

    def send(**payload):
        print(json.dumps({"v": 1, **payload}), file=pipe, flush=True)

    import numpy as np
    import soundfile as sf

    try:
        import torch
        import torchaudio

        if torch.__version__.split("+")[0] != torchaudio.__version__.split("+")[0]:
            raise RuntimeError("PyTorch 与 torchaudio 版本不匹配")
        if os.name == "nt" and sys.argv[1] in ("gpt_sovits_v5", "voxcpm2"):
            # TorchAudio 2.9 delegates load to TorchCodec, which needs shared
            # FFmpeg DLLs. Studio references are normalized PCM WAVs.
            original_load = torchaudio.load

            def load_reference(path, *args, **kwargs):
                if args or kwargs or not str(path).lower().endswith(".wav"):
                    return original_load(path, *args, **kwargs)
                samples, rate = sf.read(path, dtype="float32", always_2d=True)
                return torch.from_numpy(samples.T.copy()), rate

            torchaudio.load = load_reference
        torch.ones(1, device="cuda:0").sum().item()
        synth = load(sys.argv[1], Path(sys.argv[2]), work)
    except Exception as exc:
        send(ok=False, error=type(exc).__name__)
        return
    send(
        ok=True,
        ready=True,
        engine=sys.argv[1],
        fingerprint=sys.argv[4],
        capabilities=["synthesize"],
    )
    for raw in sys.stdin:
        request = json.loads(raw)
        try:
            args = request["args"]
            rate, wave = synth(args)
            if (
                wave.ndim != 1
                or not wave.size
                or not np.isfinite(wave).all()
                or not np.any(wave)
            ):
                raise ValueError("无效音频")
            sf.write(args["output"], wave, rate, subtype="PCM_16")
            send(request_id=request["request_id"], ok=True)
        except Exception as exc:
            send(request_id=request["request_id"], ok=False, error=type(exc).__name__)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=sys.argv[3]) as folder:
        main(Path(folder))
