import json

from ..schemas import Cast, Emotion, Line, Project, Slot
from ..store import ROOT, require
from .audio import add_audio
from .character_scanner import import_model


def demo(store):
    script = json.loads((ROOT / "docs/test_script.json").read_text())
    sources = [ROOT / "model", ROOT / "LLM_Live2D/public/live2D/yumi"]
    require(all(p.is_dir() for p in sources), "本机没有开发演示素材", 404)
    people = {}
    for (key, meta), source in zip(script["characters"].items(), sources):
        c = import_model(store, meta["name"], source)
        people[key] = c
    left, right = people.values()

    def exp(label, *files, **params):
        return Emotion(
            label=label,
            expression_files=["model/" + x + ".exp3.json" for x in files],
            params=params,
        )

    left.mouth_max = 1.55
    left.emotions = {
        "happy": exp(
            "开心",
            "expressions/Param3",
            "expressions/Param",
            ParamMouthForm=0.9,
            ParamRb=0.5,
            ParamLb=0.5,
        ),
        "surprised": exp(
            "惊讶",
            "expressions/Param10",
            ParamRzj=1,
            ParamLzj=1,
            ParamRb=0.95,
            ParamLb=0.95,
        ),
        "sad": exp(
            "悲伤",
            "expressions/Param6",
            "expressions/Param",
            ParamRb=-0.95,
            ParamLb=-0.95,
            ParamMouthForm=-0.75,
        ),
    }
    right.emotions = {
        "angry": exp(
            "生气",
            "黑脸",
            "歪嘴",
            ParamBrowLY=-0.9,
            ParamBrowRY=-0.9,
            ParamMouthForm=-0.6,
        ),
        "happy": exp("开心", "星星眼", "猫猫嘴", ParamMouthForm=0.8),
    }
    for c in people.values():
        store.save("characters", c)
    project = Project(
        title="关关与婴婴 · 开播第一天",
        cast=Cast(
            left=Slot(character_id=left.id, x=0.26, scale=1.82),
            right=Slot(character_id=right.id, x=0.74, scale=1.98, z_index=1),
        ),
    )
    for row in script["lines"]:
        wav = ROOT / "src/tts_outputs" / f"{row['id']}_{row['speaker']}.wav"
        line = Line(
            id=row["id"],
            text=row["text"],
            speaker=people[row["speaker"]].id,
            emotion=row["emotion"],
            pause_after_ms=script["pause_ms"],
        )
        if wav.exists():
            line.audio_source = "manual"
            line.import_sha256 = add_audio(
                store.path("projects", project.id).parent / "imports", wav.read_bytes()
            )
        project.lines.append(line)
    project.lines[-1].pause_after_ms = 0
    return store.save("projects", project, True)
