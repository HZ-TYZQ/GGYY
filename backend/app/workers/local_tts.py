"""Run under the selected engine's own interpreter, keeping stdout protocol-only."""

import json
import os
import sys
from pathlib import Path


def load(engine, root, work):
    import torch

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA 不可用")
    if engine == "gpt_sovits_v5":
        src = root / "src"
        os.chdir(src)
        sys.path[:0] = [str(src), str(src / "GPT_SoVITS")]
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

        if not torch.cuda.is_bf16_supported():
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
    raise ValueError("引擎未配置")


def main():
    pipe = os.fdopen(os.dup(1), "w", encoding="utf8")
    os.dup2(2, 1)

    def send(**payload):
        print(json.dumps({"v": 1, **payload}), file=pipe, flush=True)

    import numpy as np
    import soundfile as sf

    try:
        synth = load(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
    except Exception as exc:
        send(ok=False, error=type(exc).__name__)
        return
    send(ok=True, ready=True)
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
    main()
